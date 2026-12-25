"""Execute a data-only paint file on one explicitly selected canvas."""

from itertools import batched
import json
from pathlib import Path

from ..protocol.messages import ProtocolError, RpcError
from ..protocol.models import BINDING, SESSION, STROKE_BATCH
from ..protocol.validation import check, validate_params
from .curves import expand_stroke


_FIELDS = STROKE_BATCH.schema["properties"]
_BATCH_SIZE = _FIELDS["strokes"]["maxItems"]


def _unique_keys(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError(f"Duplicate JSON field: {key}")
        result[key] = value
    return result


def _load(path, route, key, state):
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"), object_pairs_hook=_unique_keys)
    if not isinstance(data, dict) or data.keys() != {"version", "operations"}:
        raise ValueError("Paint files require exactly version and operations")
    if type(data["version"]) is not int or data["version"] != 1:
        raise ValueError("Expected paint file version 1")
    operations = data["operations"]
    if not isinstance(operations, list) or not operations:
        raise ValueError("Expected a nonempty operations array")
    for i, op in enumerate(operations):
        state["operation_index"] = i
        if not isinstance(op, dict) or op.keys() != {key, "strokes"}:
            raise ValueError(f"operations[{i}] requires exactly {key} and strokes")
        if not isinstance(op["strokes"], list) or not op["strokes"]:
            raise ValueError(f"operations[{i}].strokes must be a nonempty array")
    state["requested"] = sum(len(op["strokes"]) for op in operations)
    # Validate the last stroke before submitting the first. Do not keep a
    # second, pressure-expanded copy of every path in a long file.
    for i, op in enumerate(operations):
        state.update(operation_index=i, stroke_index=None)
        check(_FIELDS[key], op[key], f"operations[{i}].{key}")
        target = route | {key: op[key], "dispatch_mode": "engine_stroke"}
        for j, stroke in enumerate(op["strokes"]):
            state["stroke_index"] = j
            check(_FIELDS["strokes"]["items"], stroke, f"operations[{i}].strokes[{j}]")
            validate_params("input.stroke", expand_stroke(stroke) | target)
    state.update(operation_index=None, stroke_index=None)
    return operations


def _check_targets(document, operations, key, state):
    if document.get("mode") != "paint":
        raise RpcError(-32003, "Paint files require a paint document")
    targets, ids = {}, {}
    for layer in document["layers"]:
        address = layer["uuid"].lower() if key == "target_uuid" else layer["name"]
        targets.setdefault(address, []).append(layer)
    for i, op in enumerate(operations):
        state["operation_index"] = i
        address = op[key].lower() if key == "target_uuid" else op[key]
        candidates = targets.get(address, [])
        if len(candidates) != 1:
            raise RpcError(-32003, f"Missing or ambiguous target: {op[key]}")
        layer = candidates[0]
        if layer["type"] != "KisPaintLayer" or not layer["editable"] or not layer["visible"]:
            raise RpcError(-32003, f"Expected a visible, editable paint layer: {op[key]}")
        check(_FIELDS["target_uuid"], layer.get("uuid"), f"operations[{i}].target_uuid")
        ids[op[key]] = layer["uuid"]
    return ids


def paint_file(tools, path, *, binding=None, session_id=None, progress=None):
    """Run on one foreground binding or pin one offscreen document for the whole file."""
    state = dict(phase="preflight", requested=0, completed=0, batches=0,
                 operation_index=None, stroke_index=None)
    impacts = []
    try:
        if (binding is None) == (session_id is None):
            raise ValueError("Specify exactly one of --session-id or --binding")
        if binding is not None:
            check(BINDING, binding, "binding")
            route, key = {"binding": binding}, "target_uuid"
        else:
            check(SESSION["session_id"], session_id, "session_id")
            route, key = {"session_id": session_id}, "target_layer"
        operations = _load(path, route, key, state)
        measure = any(stroke.get("feedback") for op in operations for stroke in op["strokes"])
        named = any("part" in stroke for op in operations for stroke in op["strokes"])
        with tools.sessions.stroke_sequence(route) as call:
            pinned = {}
            if binding is None:
                ping = call("agent.ping", route)
                if ping.get("artlab_capabilities", {}).get("guarded_strokes") is not True:
                    raise RpcError(-32004, "This Krita version does not support guarded strokes")
                if not ping.get("run_id") or ping.get("document_generation") is None:
                    raise RpcError(-32004, "Krita did not identify the document")
                pinned = dict(expected_run_id=ping["run_id"], expected_document_generation=ping["document_generation"])
            if measure or named:
                status = ping if binding is None else call("foreground.control", route | {"action": "status"})
                if measure and not status.get("artlab_capabilities", {}).get("stroke_feedback"):
                    raise RpcError(-32004, "Stroke feedback unavailable")
            document = call("document.info", route)
            if named and (not status.get("artlab_capabilities", {}).get("history_marks") or
                          not document.get("history", {}).get("enabled")):
                raise RpcError(-32004, "Named parts require history_marks and active history")
            ids = _check_targets(document, operations, key, state)
            for i, op in enumerate(operations):
                target = route | pinned | {key: op[key], "dispatch_mode": "engine_stroke"}
                if binding is None:
                    target["expected_layer_uuid"] = ids[op[key]]
                offset = 0
                for batch in batched(op["strokes"], _BATCH_SIZE):
                    for stroke in batch:
                        state.update(phase="stroke", operation_index=i, stroke_index=offset)
                        reply = call("input.stroke", expand_stroke(stroke) | target)
                        if reply.get("ok") is not True:
                            raise ProtocolError("No positive stroke acknowledgment")
                        state["completed"] += 1
                        if stroke.get("feedback"):
                            impacts.append(dict(operation_index=i, stroke_index=offset,
                                                impact=reply.get("impact", {"available": False})))
                        offset += 1
                    state["batches"] += 1
                    if progress is not None:
                        state["phase"] = "progress"
                        progress(state.copy())
        result = dict(ok=True, operations=len(operations), batches=state["batches"],
                      completed=state["completed"], requested=state["requested"])
        if impacts:
            result["impacts"] = impacts
        return result
    except (RpcError, OSError, ProtocolError, ValueError, RecursionError, OverflowError) as exc:
        if impacts:
            state["impacts"] = impacts
        if isinstance(exc, RpcError):
            code = exc.code
            if exc.data is not None:
                state["cause"] = exc.data
        else:
            code = -32602 if isinstance(exc, (ValueError, RecursionError, OverflowError)) else -32004
        message = f"Paint stopped during {state['phase']} after {state['completed']} confirmed strokes: {exc}"
        raise RpcError(code, message, state) from exc
