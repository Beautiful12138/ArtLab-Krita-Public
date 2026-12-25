"""Bounded, ordered painting actions with explicit visual breakpoints."""

import base64
from dataclasses import dataclass

from ..protocol.messages import ProtocolError, RpcError
from ..protocol.models import LAYER_UUID
from ..protocol.validation import check, validate_params
from .curves import expand_stroke
from .observation import output_path, study, summary, write_preview


_TARGET = {"target_layer", "target_uuid", "created"}
_PROPERTIES = {"visible", "opacity", "blend_mode"}
_SELECT = {"mode", "feather"}
# KisAgentObservation.cpp comparisonNodes() and document.info both count layersOf(root).
_MAX_PREVIEW_NODES = 512
_FIELDS = {
    "create": {"name"} | _PROPERTIES,
    "update": _TARGET | _PROPERTIES,
    "paint": _TARGET | {"strokes", "part"},
    "fill": _TARGET | {"points", "antialias", "curve", "snap_radius", "color", "opacity", "feather", "part"},
    "alpha": _TARGET | _SELECT,
    "rectangle": {"rect"} | _SELECT,
    "polygon": {"points", "antialias", "curve", "snap_radius"} | _SELECT,
    "clear": set(),
    "review": {"study"},
}
_METHODS = {"create": "layer.create", "update": "layer.update", "paint": "input.stroke", "fill": "layer.fill",
            "alpha": "selection.alpha", "rectangle": "selection.rectangle",
            "polygon": "selection.polygon", "clear": "selection.clear", "review": "canvas.study"}


def edit_methods(operations):
    """Expected native history prefix, without any authored parameters."""
    for item in operations:
        method = _METHODS[item["op"]]
        if method == "canvas.study":
            break
        for _ in range(len(item["strokes"]) if method == "input.stroke" else 1):
            yield method


@dataclass
class Command:
    index: int
    method: str
    params: dict
    created: str | None = None
    stroke: int | None = None


def prepare_sequence(operations, route):
    """Validate the entire list, including the unsent tail, before any edit."""
    commands = []
    aliases = set()
    foreground = "binding" in route
    edits = 0
    for index, item in enumerate(operations):
        op = item["op"]
        method = _METHODS[op]
        fields = item.keys() - {"op"}
        if fields - _FIELDS[op]:
            raise ValueError(f"operations[{index}] invalid fields for {op}: {sorted(fields - _FIELDS[op])}")
        params = {k: item[k] for k in fields - _TARGET}
        alias = item.get("created")
        if op in ("paint", "fill", "alpha", "update"):
            key = "target_uuid" if foreground else "target_layer"
            if (fields & _TARGET) not in ({key}, {"created"}):
                raise ValueError(f"operations[{index}] requires {key} or created")
            if alias and alias not in aliases:
                raise ValueError(f"operations[{index}] must reference an earlier create")
            if not foreground and item.get(key) in aliases:
                raise ValueError("Use created for a new layer in this sequence")
            address = key if foreground or op == "paint" else "name"
            # Placeholder only for validation. A new layer is always resolved
            # from the native create acknowledgment before sending a command.
            params[address] = item.get(key, "{00000000-0000-0000-0000-000000000000}" if foreground else alias)
        if op == "create":
            if not item.get("name", "").strip() or item["name"] in aliases:
                raise ValueError("Create requires a new, distinct name")
            aliases.add(item["name"])
            params["placement"] = "top"
        if op == "update" and not fields & _PROPERTIES:
            raise ValueError("Update requires visible, opacity or blend_mode")
        if op == "rectangle":
            params.update(params.pop("rect", {}))
        if op == "review":
            params = item.get("study", {})
        strokes = params.pop("strokes", [])
        if op == "paint" and not strokes:
            raise ValueError("Paint requires strokes")
        edits += len(strokes) or int(op != "review")
        if edits > 128:
            raise ValueError("A sequence accepts at most 128 edits including individual strokes")
        if strokes:
            for j, stroke in enumerate(strokes):
                request = params | expand_stroke(stroke) | route | {"dispatch_mode": "engine_stroke"}
                commands.append(Command(index, method, validate_params(method, request), alias, j))
        else:
            commands.append(Command(index, method, validate_params(method, params | route), alias))
    return commands


def _probe_study(call, params, caps, originals, created, node_count):
    views = params.get("views", [])
    if any("layers" in view for view in views) and not caps.get("study_layers"):
        raise RpcError(-32004, "This Krita version cannot compare layer subsets")
    if any("overrides" in view for view in views) and not caps.get("study_overrides"):
        raise RpcError(-32004, "This Krita version cannot preview layer overrides")
    names = [params["layer_name"]] if "layer_name" in params else []
    names.extend(name for view in views for name in view.get("layers", ()))
    targets = {item["layer_name"] for view in views for item in view.get("overrides", ())}
    if targets and node_count > _MAX_PREVIEW_NODES:
        raise ValueError(f"Layer overrides require at most {_MAX_PREVIEW_NODES} nodes including planned layers")
    for name in targets.union(names) - created:
        layer = originals.get(name)
        if layer is None:
            raise ValueError("Missing or ambiguous study layer")
        if name in targets and layer["type"] not in ("KisPaintLayer", "KisGroupLayer"):
            raise ValueError("Layer overrides require a paint layer or group")

    # A future layer cannot be rendered yet. Keep its panel in the native
    # copy and crop budgets with a no-op on a uniquely named existing layer
    # when one is available. Use its actual visibility, before planned edits.
    fallback = None
    if targets & created:
        fallback = next((dict(layer_name=name, visible=layer["visible"]) for name, layer in originals.items()
                         if name and layer and layer["type"] in ("KisPaintLayer", "KisGroupLayer")
                         and type(layer.get("visible")) is bool), None)
    probes = []
    planned_modes = set()
    for view in views:
        probe = {k: v for k, v in view.items() if k not in ("layers", "overrides")}
        for item in view.get("overrides", ()):
            if item["layer_name"] not in created:
                probe.setdefault("overrides", []).append(item)
            elif "blend_mode" in item:
                planned_modes.add(item["blend_mode"])
        if "overrides" in view and "overrides" not in probe and fallback:
            probe["overrides"] = [fallback]
        probes.append(probe)
    if ("compare_to" in params or "crop_rect" in params
            or any("crop_rect" in v or "overrides" in v for v in probes)):
        request = params | dict(remember=False, max_side=32)
        if probes:
            request["views"] = probes
        if "compare_to" not in params:
            request.pop("layer_name", None)
        study(call, request)
    return planned_modes


def _preflight(call, route, commands, allow_selection_change):
    foreground = "binding" in route
    status = call("foreground.control", route | {"action": "status"}) if foreground else call("agent.ping", route)
    caps = status.get("artlab_capabilities", {})
    pin = {}
    if foreground:
        if status.get("paused") or not status.get("connected"):
            raise RpcError(-32004, "Foreground unavailable or paused")
    else:
        if not caps.get("guarded_operations"):
            raise RpcError(-32004, "This Krita version cannot guard a sequence")
        pin = dict(expected_run_id=status.get("run_id"), expected_document_generation=status.get("document_generation"))
        validate_params("selection.clear", route | pin)
    document = call("document.info", route)
    if any("part" in cmd.params for cmd in commands):
        if not caps.get("history_marks") or not document.get("history", {}).get("enabled"):
            raise RpcError(-32004, "Named parts require history_marks and active history")
    if document.get("mode") != "paint":
        raise RpcError(-32003, "A paint document is required")
    w, h = document["width"], document["height"]
    layers = [layer.copy() for layer in document["layers"]]
    originals = {}
    for layer in document["layers"]:
        name = layer["name"]
        originals[name] = layer if name not in originals else None
    created = set()
    modes = None
    active = None
    for cmd in commands:
        p, method = cmd.params, cmd.method
        if method == "input.stroke" and p.get("feedback") and not caps.get("stroke_feedback"):
            raise RpcError(-32004, "Stroke feedback unavailable")
        p.update(pin)
        requested_modes = (p["blend_mode"],) if "blend_mode" in p else ()
        if method == "canvas.study":
            requested_modes = _probe_study(call, p, caps, originals, created, len(layers))
        if requested_modes:
            if modes is None:
                modes = {mode["id"] for mode in call("layer.blend_modes", route)["modes"]}
            if not modes.issuperset(requested_modes):
                raise ValueError(f"operations[{cmd.index}] unknown blend mode")
        if (method.startswith("selection.") or method == "layer.fill") and active is None:
            active = call("selection.info", route)["active"]
            if active and not allow_selection_change and any(c.method.startswith("selection.") for c in commands):
                raise RpcError(-32003, "Existing selection protected. Inspect it before allowing changes")
        if method.startswith("selection."):
            if not active and p.get("mode") in ("intersect", "subtract"):
                raise ValueError(f"operations[{cmd.index}] needs a prior selection")
            active = method != "selection.clear"
        if method == "selection.alpha" and not caps.get("selection_alpha"):
            raise RpcError(-32004, "This Krita version cannot select layer alpha")
        if method == "layer.fill" and "points" not in p and not active:
            raise ValueError("Fill requires lasso points or a prior selection")
        if (method == "layer.fill" or (method == "selection.polygon" and "curve" in p)) and not caps.get("lasso"):
            raise RpcError(-32004, "This Krita version cannot draw curved lassos")
        if method == "selection.rectangle":
            if p["x"] < 0 or p["y"] < 0 or p["x"] + p["width"] > w or p["y"] + p["height"] > h:
                raise ValueError("Selection rectangle exceeds canvas")
        if method in ("selection.polygon", "layer.fill") and any(
                xy["x"] > w or xy["y"] > h for xy in p.get("points", ())):
            raise ValueError("Selection polygon exceeds canvas")
        if method == "layer.create":
            if any(layer["name"] == p["name"] for layer in layers):
                raise ValueError("A layer with this name already exists")
            created.add(p["name"])
            layers.append(dict(name=p["name"], visible=p.get("visible", True), type="KisPaintLayer"))
        elif method in ("input.stroke", "layer.fill", "selection.alpha", "layer.update"):
            if foreground and not cmd.created:
                targets = [layer for layer in layers if layer.get("uuid", "").lower() == p["target_uuid"].lower()]
            else:
                name = cmd.created or p.get("name") or p.get("target_layer")
                targets = [layer for layer in layers if layer["name"] == name]
            if len(targets) != 1 or targets[0]["type"] != "KisPaintLayer":
                raise ValueError(f"operations[{cmd.index}] requires one unambiguous paint layer")
            layer = targets[0]
            if method != "selection.alpha" and layer.get("locked"):
                raise ValueError("Cannot modify a locked layer")
            if method == "layer.fill" and layer.get("alpha_locked"):
                raise ValueError("Unlock alpha before filling")
            if method in ("input.stroke", "layer.fill") and not layer["visible"]:
                raise ValueError("Cannot paint on a hidden layer")
            if method == "layer.update" and "visible" in p:
                layer["visible"] = p["visible"]
            if not foreground and not cmd.created:
                check(LAYER_UUID, layer.get("uuid"))
                p["expected_layer_uuid"] = layer["uuid"]


def paint_sequence(sessions, arguments):
    route = {k: arguments[k] for k in ("session_id", "binding") if k in arguments}
    if len(route) != 1:
        raise ValueError("Specify exactly one binding or session_id")
    operations = arguments["operations"]
    commands = prepare_sequence(operations, route)
    path = output_path(arguments)
    summary_only = arguments.get("summary_only", False)
    if (path or summary_only) and not any(cmd.method == "canvas.study" for cmd in commands):
        raise ValueError("out_image or a summary requires a review operation")
    created = {}
    state = dict(phase="preflight", requested=sum(cmd.method != "canvas.study" for cmd in commands),
                 completed=0, strokes_completed=0, created=created)
    try:
        with sessions.stroke_sequence(route) as call:
            _preflight(call, route, commands, arguments.get("allow_selection_change", False))
            for cmd in commands:
                method, p = cmd.method, cmd.params
                state.update(phase=method, operation_index=cmd.index, stroke_index=cmd.stroke)
                if cmd.created:
                    p["target_uuid" if "binding" in route else "expected_layer_uuid"] = created[cmd.created]
                if method == "canvas.study" and summary_only:
                    p = p | {"max_side": 32}
                reply = study(call, p) if method == "canvas.study" else call(method, p)
                if reply.get("pending_notes"):
                    state["pending_notes"] = reply["pending_notes"]
                if method == "canvas.study":
                    if reply.get("mimeType") != "image/png" or not isinstance(reply.get("base64"), str):
                        raise ProtocolError("Missing review image")
                    if summary_only:
                        state["canvas"] = summary(reply)
                    elif path:
                        state["phase"] = "output"
                        write_preview(path, base64.b64decode(reply["base64"], validate=True))
                        state["preview"] = {k: v for k, v in reply.items() if k not in ("base64", "mimeType", "url")}
                        state["preview"]["path"] = str(path)
                    else:
                        state["canvas"] = reply
                    state.update(reviewed=True, next_index=cmd.index + 1)
                    break
                if method.startswith("selection."):
                    if reply.get("active") is not (method != "selection.clear"):
                        raise ProtocolError("Unexpected selection state")
                    state["selection_active"] = reply["active"]
                elif reply.get("ok") is not True:
                    raise ProtocolError("Missing edit acknowledgment")
                state["completed"] += 1
                if "mark_id" in reply and "part" in p:
                    state.setdefault("marks", []).append(dict(operation_index=cmd.index, stroke_index=cmd.stroke,
                                                              mark_id=reply["mark_id"]))
                state["strokes_completed"] += int(method == "input.stroke")
                if method == "input.stroke" and p.get("feedback"):
                    state.setdefault("impacts", []).append(dict(operation_index=cmd.index, stroke_index=cmd.stroke,
                                                               impact=reply.get("impact", {"available": False})))
                if method == "layer.create":
                    layer = reply.get("layer", {})
                    if layer.get("name") != p["name"]:
                        raise ProtocolError("Unexpected layer created")
                    check(LAYER_UUID, layer.get("uuid"))
                    created[p["name"]] = layer["uuid"]
            else:
                state.update(reviewed=False, next_index=len(operations))
        state["remaining"] = len(operations) - state["next_index"]
        return {"ok": True, **{k: v for k, v in state.items() if k not in ("phase", "stroke_index", "operation_index")}}
    except (RpcError, ProtocolError, OSError, ValueError) as exc:
        # A lost reply is not evidence of rollback. Never retry or clear a
        # selection after the artist takes over or the document changes.
        state.pop("canvas", None)
        code = exc.code if isinstance(exc, RpcError) else -32004
        if isinstance(exc, RpcError) and exc.data is not None:
            state["cause"] = exc.data
        raise RpcError(code, f"Sequence stopped during {state['phase']} after {state['completed']} confirmed edits: {exc}",
                       state) from exc
