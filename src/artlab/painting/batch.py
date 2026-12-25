"""Group brush commands at the client boundary, never across a native stop check."""

from ..protocol.messages import ProtocolError, RpcError
from ..protocol.validation import validate_params
from .curves import expand_stroke
from .observation import study, summary


def prepare_batch(arguments):
    """Resolve one route and prevalidate every nested call before the first mark."""
    choices = int(arguments.get("auto_review", False)) + ("study" in arguments) + ("focus_id" in arguments)
    if choices > 1:
        raise ValueError("Choose auto_review, study or focus_id")
    if arguments.get("summary_only") and not choices:
        raise ValueError("summary_only requires auto_review, study or focus_id")
    route = {k: arguments[k] for k in ("session_id", "binding") if k in arguments}
    foreground = "binding" in route
    if ("target_uuid" in arguments) != foreground or ("target_layer" in arguments) == foreground:
        raise ValueError("Use binding and target_uuid in the foreground or target_layer offscreen")
    key = "target_uuid" if foreground else "target_layer"
    target = route | {key: arguments[key], "dispatch_mode": "engine_stroke"}
    defaults = {"part": arguments["part"]} if "part" in arguments else {}
    strokes = [validate_params("input.stroke", defaults | expand_stroke(item) | target) for item in arguments["strokes"]]
    feedback = None
    if "study" in arguments:
        feedback = validate_params("canvas.study", arguments["study"] | route)
    return strokes, feedback


def _pin_target(call, first, route, status, overrides, named):
    pin = {}
    if "binding" in route:
        if named and status.get("paused"):
            raise RpcError(-32004, "Foreground paused")
        document = status
    else:
        # A separate client can switch documents or replace a layer even while
        # our own launcher is locked. Pin every mark to this preflight target.
        ping = status if status is not None else call("agent.ping", route)
        caps = ping.get("artlab_capabilities", {})
        if overrides:
            required = ("study_overrides", "guarded_operations", "guarded_strokes")
            if not all(caps.get(key) is True for key in required):
                raise RpcError(-32004, "This Krita version cannot guard a layer override preview")
        elif caps.get("guarded_strokes") is not True:
            raise RpcError(-32004, "This batch requires guarded offscreen strokes")
        document = call("document.info", route)
        layers = [layer for layer in document.get("layers", ()) if layer["name"] == first["target_layer"]]
        if len(layers) != 1:
            raise RpcError(-32003, "Missing or ambiguous target layer")
        pin = dict(expected_run_id=ping.get("run_id"),
                   expected_document_generation=ping.get("document_generation"),
                   expected_layer_uuid=layers[0].get("uuid"))
        validate_params("input.stroke", first | pin)
    if named and not document.get("history", {}).get("enabled"):
        raise RpcError(-32004, "Named parts require an active history")
    return pin


def _review_before(call, route, pin, focus_id=None, *, override_study=None):
    """Verify any existing focus before making a mark."""
    if override_study is not None:
        request = override_study | {k: v for k, v in pin.items() if k != "expected_layer_uuid"}
        before = study(call, request | dict(remember=False, max_side=32))
    elif focus_id:
        request = validate_params("canvas.focus", route | dict(action="look", focus_id=focus_id))
        before = call("canvas.focus", request | {"summary_only": True})
        if not isinstance(before, dict) or before.get("focus_id") != focus_id:
            raise RpcError(-32004, "Focus identity changed during preflight")
    else:
        before = call("canvas.study", route | {"remember": True, "max_side": 32})
    if pin and before.get("document_generation") != pin["expected_document_generation"]:
        raise RpcError(-32004, "The target document changed during preflight")
    if focus_id or override_study is not None:
        return pin, request
    # Validate the returned ID and the entire follow-up request before writing.
    views = [{"source": "current"}] + [
        dict(source=source, focus_changes=True, view_scale=2)
        for source in ("before", "current", "difference")
    ]
    feedback = validate_params("canvas.study", route | dict(
        compare_to=before.get("reference_id"), max_side=384, columns=2, views=views))
    return pin, feedback


def stroke_batch(sessions, arguments):
    strokes, feedback = prepare_batch(arguments)
    auto_review = arguments.get("auto_review", False)
    focus_id = arguments.get("focus_id")
    summary_only = arguments.get("summary_only", False)
    impacts = []
    marks = []
    completed = 0
    phase = "preflight"
    try:
        with sessions.stroke_sequence(strokes[0]) as call:
            pin = {}
            status = None
            route = {k: strokes[0][k] for k in ("session_id", "binding") if k in strokes[0]}
            named = any("part" in stroke for stroke in strokes)
            needs_feedback = any(stroke.get("feedback") for stroke in strokes)
            if named or needs_feedback:
                status = (call("foreground.control", route | {"action": "status"}) if "binding" in route
                          else call("agent.ping", route))
                caps = status.get("artlab_capabilities", {})
                if named and not caps.get("history_marks"):
                    raise RpcError(-32004, "Named parts require history_marks")
                if needs_feedback and not caps.get("stroke_feedback"):
                    raise RpcError(-32004, "Stroke feedback unavailable")
            overrides = feedback and any("overrides" in v for v in feedback.get("views", ()))
            if named or auto_review or focus_id or overrides:
                pin = _pin_target(call, strokes[0], route, status, overrides, named)
            if auto_review or focus_id:
                pin, feedback = _review_before(call, route, pin, focus_id)
            elif overrides:
                pin, feedback = _review_before(call, route, pin, override_study=feedback)
            elif feedback and (any(k in feedback for k in ("compare_to", "crop_rect", "layer_name"))
                               or any("crop_rect" in v or "layers" in v for v in feedback.get("views", ()))):
                # Test an explicit view without evicting its reference.
                call("canvas.study", feedback | {"remember": False, "max_side": 32})
            phase = "stroke"
            for stroke in strokes:
                reply = call("input.stroke", stroke | pin if pin else stroke)
                if reply.get("ok") is not True:
                    raise ProtocolError("No positive stroke acknowledgment")
                completed += 1
                if "mark_id" in reply and "part" in stroke:
                    marks.append(dict(stroke_index=completed-1, mark_id=reply["mark_id"]))
                if stroke.get("feedback"):
                    impacts.append(dict(stroke_index=completed-1, impact=reply.get("impact", {"available": False})))
            result = {"ok": True, "completed": completed}
            if reply.get("pending_notes"):
                result["pending_notes"] = reply["pending_notes"]
            if marks:
                result["marks"] = marks
            if impacts:
                result["impacts"] = impacts
            if focus_id:
                phase = "focus"
                result["canvas"] = call("canvas.focus", feedback | {"summary_only": summary_only})
                if not isinstance(result["canvas"], dict) or result["canvas"].get("focus_id") != focus_id:
                    raise ProtocolError("Focus identity changed after drawing")
            elif feedback is not None:
                phase = "study"
                if summary_only:
                    feedback = feedback | {"max_side": 32}
                canvas = study(call, feedback)
                if auto_review:
                    if "changed_pixels" not in canvas or "changed_bounds" not in canvas:
                        raise ProtocolError("No comparison data in the automatic review")
                    canvas["compare_to"] = feedback["compare_to"]
                result["canvas"] = summary(canvas) if summary_only else canvas
            return result
    except (RpcError, OSError, ProtocolError, ValueError) as exc:
        # A transport failure can leave the last command's outcome unknown.
        # Report acknowledgments only. Never undo, retry, or change the route.
        data = {"completed": completed, "requested": len(strokes), "phase": phase}
        if marks:
            data["marks"] = marks
        if impacts:
            data["impacts"] = impacts
        if isinstance(exc, RpcError) and exc.data is not None:
            data["cause"] = exc.data
        code = exc.code if isinstance(exc, RpcError) else -32004
        raise RpcError(code, f"Batch stopped during {phase} after {completed} confirmed strokes: {exc}", data) from exc
