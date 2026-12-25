"""Client-only output choices for read-only observations."""

import base64
from pathlib import Path

from ..protocol.messages import ProtocolError
from ..protocol.models import LAYER_VIEW
from ..protocol.validation import check


def study(call, params):
    """Never present an unmodified canvas as a requested temporary preview."""
    result = call("canvas.study", params)
    views = params.get("views", ())
    if any("overrides" in view for view in views):
        panels = result.get("panels")
        if not isinstance(panels, list) or len(panels) != len(views):
            raise ProtocolError("Krita did not confirm the requested study overrides")
        for panel, view in zip(panels, views):
            if not isinstance(panel, dict) or panel.get("overrides") != view.get("overrides"):
                raise ProtocolError("Krita did not confirm the requested study overrides")
            if "overrides" in view:
                if "layers" in panel or panel.get("source", "current") != "current":
                    raise ProtocolError("Conflicting study override source")
                # JSON booleans compare equal to 0 and 1 in Python.
                try:
                    check(LAYER_VIEW["overrides"], panel["overrides"])
                except ValueError as exc:
                    raise ProtocolError("Invalid study override metadata") from exc
    return result


def visual_feedback(result):
    """Panel rect / source area gives exact scale, including rounded previews."""
    for key in ("canvas", "preview"):
        if isinstance(result.get(key), dict):
            return result | {key: visual_feedback(result[key])}
    if not result.get("panels"):
        return result
    panels = []
    for panel in result["panels"]:
        view = panel.copy()
        if "rect" in view and ("area" in view or "area" in result):
            view.pop("scale_x", None)
            view.pop("scale_y", None)
            if view.get("area") == result.get("area"):
                view.pop("area", None)
        panels.append(view)
    return result | {"panels": panels}


def summary(result):
    omitted = {"mimeType", "base64", "url", "panels", "width", "height"}
    return {k: v for k, v in result.items() if k not in omitted} | {"summary_only": True}


def output_path(options):
    if "out_image" not in options:
        return None
    if options.get("summary_only"):
        raise ValueError("Choose summary_only or out_image")
    path = Path(options["out_image"]).absolute()
    if path.suffix.lower() != ".png" or not path.parent.is_dir():
        raise ValueError("Choose a new .png path in an existing directory")
    if path.exists() or path.is_symlink():
        raise ValueError("out_image already exists")
    return path


def write_preview(path, data):
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ProtocolError("Invalid canvas PNG signature")
    # An output chosen by the agent must never replace a work or a reference.
    with path.open("xb") as stream:
        stream.write(data)


def observe(sessions, method, options):
    path = output_path(options)
    params = {k: v for k, v in options.items() if k not in ("out_image", "summary_only")}
    if options.get("summary_only"):
        # Native change bounds and reference frames are computed before scaling.
        params["max_side"] = 32
    result = study(sessions.execute, params) if method == "canvas.study" else sessions.execute(method, params)
    if options.get("summary_only"):
        return summary(result)
    if path is None:
        return result
    write_preview(path, base64.b64decode(result["base64"], validate=True))
    return {k: v for k, v in result.items() if k not in ("mimeType", "url", "base64")} | {"path": str(path)}
