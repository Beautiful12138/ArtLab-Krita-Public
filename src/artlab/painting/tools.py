"""Shared painting tool dispatch, independent of CLI and MCP framing."""

from pathlib import Path

from ..protocol.models import (CALL_LOG, HISTORY_BRANCH, HISTORY_INSPECT, LAUNCH, LAYER_EDITS, PAINT_SEQUENCE,
                               REPLAY, REVIEW, RPC_BY_TOOL, STROKE_BATCH, TOOLS, VIDEO, VIEW_TOOLS)
from ..recording.call_log import CallLogs
from ..protocol.validation import check
from ..session.manager import SessionManager
from .observation import observe, visual_feedback
from .review import ReferenceCache, review


def _layer_feedback(result, name, args):
    """Keep the edited layer without repeating an entire stack on every edit."""
    if result.get("ok") is not True or not isinstance(result.get("layers"), list):
        return result
    brief = result.copy()
    layers = brief.pop("layers")
    brief["layer_count"] = len(layers)
    if name in ("krita_layer_update", "krita_layer_reorder") and "layer" not in brief:
        if "target_uuid" in args:
            matches = [layer for layer in layers if layer.get("uuid", "").lower() == args["target_uuid"].lower()]
        else:
            target = args.get("new_name", args.get("name"))
            matches = [layer for layer in layers if layer.get("name") == target]
        if len(matches) == 1:
            brief["layer"] = matches[0]
    return brief


class PaintingTools:
    def __init__(self, config, caller_cwd=None, *, compact=False):
        self.compact = compact
        self.sessions = SessionManager(config, caller_cwd)
        self._references = ReferenceCache()
        self._logs = CallLogs()

    def close(self):
        self._logs.close()
        self._references.clear()
        self.sessions.close()

    def call(self, name, arguments):
        if name not in TOOLS:
            raise ValueError(f"Unknown tool {name!r}")
        check(TOOLS[name].schema, arguments)
        if name == CALL_LOG.tool:
            return self._logs.control(self.sessions, **arguments)
        if name in VIEW_TOOLS:
            if arguments.get("summary_only"):
                if arguments.get("response_mode", "summary") != "summary":
                    raise ValueError("summary_only conflicts with response_mode")
            elif self.compact and "response_mode" not in arguments:
                arguments = arguments | {"response_mode": "visual"}
        result = self._logs.invoke(self.sessions, self._dispatch, name, arguments)
        if arguments.get("response_mode") == "visual":
            return visual_feedback(result)
        if name in LAYER_EDITS and not arguments.get("include_layers", not self.compact):
            return _layer_feedback(result, name, arguments)
        return result

    def _dispatch(self, name, arguments):
        mode = arguments.get("response_mode")
        if mode:
            arguments = arguments.copy()
            arguments.pop("response_mode")
            if mode == "summary":
                arguments["summary_only"] = True
        if name in LAYER_EDITS and "include_layers" in arguments:
            arguments = arguments.copy()
            arguments.pop("include_layers")
        if name == VIDEO.tool:
            from ..recording.video import video_export
            return video_export(**arguments)
        if name == REPLAY.tool:
            from ..recording.replay import session_replay
            return session_replay(**arguments)
        if name == HISTORY_BRANCH.tool:
            from ..recording.branches import history_branch
            return history_branch(**arguments)
        if name == "krita_brush_preview":
            from .curves import expand_stroke
            if arguments.get("bezier") and "points" not in arguments:
                raise ValueError("Canvas bezier proofs require points")
            arguments = expand_stroke(arguments)
            if "variants" in arguments:
                from .proof import compare_proofs
                return compare_proofs(self.sessions, arguments)
        if name == HISTORY_INSPECT.tool:
            from ..recording.history_inspect import history_inspect
            return history_inspect(**arguments)
        if name == LAUNCH.tool:
            return self._preview_status(self.sessions.launch(arguments))
        if name == STROKE_BATCH.tool:
            from .batch import stroke_batch
            return stroke_batch(self.sessions, arguments)
        if name == PAINT_SEQUENCE.tool:
            from .sequence import paint_sequence
            return paint_sequence(self.sessions, arguments)
        if name == REVIEW.tool:
            return review(self.sessions, self._references, arguments, visual_only=mode == "visual")

        method = RPC_BY_TOOL[name]
        if method in ("canvas.study", "canvas.observe"):
            return observe(self.sessions, method, arguments)
        if method == "recording.start":
            arguments = arguments | {"output_dir": str(Path(arguments["output_dir"]).resolve())}
        result = self.sessions.execute(method, arguments)
        return self._preview_status(result) if method == "window.set_preview_visible" else result

    @staticmethod
    def _preview_status(result):
        if result.get("preview_enabled", result.get("preview_visible")) and result.get("interactive_desktop") is False:
            desktop = result.get("desktop_name") or "unknown"
            return result | {"preview_notice": f'The preview is on the isolated desktop "{desktop}". '
                                               'Use krita_observe_canvas to inspect the painting.'}
        return result
