"""Compare native trial strokes on independent duplicates of the same live painting."""

import base64
from io import BytesIO

from ..protocol.messages import ProtocolError
from ..protocol.validation import validate_params


def compare_proofs(sessions, arguments):
    from PIL import Image

    common = arguments.copy()
    variants = common.pop("variants")
    if "points" not in common or "output_path" in common:
        raise ValueError("Compare variants only for canvas proofs without output_path")
    requests = [validate_params("brush.preview", common | change) for change in [{}, *variants]]
    area = common["crop_rect"]
    w, h = area["width"], area["height"]
    cols = 2 if len(requests) == 4 else len(requests)
    rows = (len(requests) + cols - 1) // cols
    size = (cols * (w + 4) - 4, rows * (h + 4) - 4)
    if size[0] * size[1] > 16 * 1024 * 1024:
        raise ValueError("Choose a smaller proof area")
    board = Image.new("RGBA", size)
    identity = None
    panels = []
    for i, params in enumerate(requests):
        result = sessions.execute("brush.preview", params)
        keys = ("document_generation", "frame_revision", "source_sha256", "target_uuid", "canvas_width", "canvas_height")
        if any(result.get(key) is None for key in keys) or result.get("area") != area:
            raise ProtocolError("Missing canvas proof identity or misaligned proof")
        if identity is None:
            identity = {k: result[k] for k in keys}
        elif any(result[k] != identity[k] for k in keys):
            raise ProtocolError("The artwork changed between proof variants")
        x, y = (i % cols)*(w+4), (i // cols)*(h+4)
        with Image.open(BytesIO(base64.b64decode(result["base64"], validate=True)), formats=("PNG",)) as image:
            if image.size != (w, h):
                raise ProtocolError("Unexpected proof dimensions")
            board.paste(image.convert("RGBA"), (x, y))
        panels.append(dict(variant=i, area=area, scale_x=1, scale_y=1, rect=dict(x=x, y=y, width=w, height=h)))
    buffer = BytesIO()
    board.save(buffer, format="PNG")
    return identity | dict(panels=panels, width=size[0], height=size[1], mimeType="image/png",
                           base64=base64.b64encode(buffer.getvalue()).decode("ascii"))
