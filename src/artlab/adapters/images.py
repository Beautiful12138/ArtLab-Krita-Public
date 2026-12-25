"""Render the same native PNG result as a CLI file or MCP image."""

import base64
import json
import os
from pathlib import Path
import tempfile

from ..protocol.messages import ProtocolError


def separate_images(result):
    """Separate observations, previews, and recording images from JSON metadata."""
    images = []
    attached = "canvas" in result
    canvas = result.get("canvas") if attached else result
    if (attached and isinstance(canvas, dict) and canvas.get("summary_only") is True
            and not {"base64", "url", "mimeType"}.intersection(canvas)):
        return result, []
    if canvas is not None and (attached or "mimeType" in result):
        if not isinstance(canvas, dict) or canvas.get("mimeType") != "image/png" or not isinstance(canvas.get("base64"), str):
            raise ProtocolError("Invalid PNG in canvas observation")
        canvas_meta = {k: v for k, v in canvas.items() if k not in ("base64", "url")}
        metadata = (result | {"canvas": canvas_meta}) if attached else canvas_meta
        images.append({"type": "image", "mimeType": "image/png", "data": canvas["base64"]})
    else:
        metadata = result

    return metadata, images


def mcp_content(result):
    metadata, images = separate_images(result)
    text = json.dumps(metadata, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return [{"type": "text", "text": text}, *images]


def save_canvas(result, path: Path, *, exclusive=False):
    metadata, images = separate_images(result)
    if not images:
        raise ValueError("The response contains no canvas image")
    data = base64.b64decode(images[0]["data"], validate=True)
    if exclusive:
        from ..painting.observation import write_preview
        write_preview(path, data)
        metadata.get("canvas", metadata)["path"] = str(path)
        return metadata
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ProtocolError("Invalid canvas PNG signature")
    fd, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
    metadata.get("canvas", metadata)["path"] = str(path)
    return metadata
