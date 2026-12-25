"""Compare read-only reference files with an aligned artwork or one native frame."""

import base64
from io import BytesIO
from pathlib import Path
from threading import Lock

from ..protocol.messages import ProtocolError
from ..protocol.models import LAYER_VIEW
from ..protocol.validation import validate_layer_view
from .observation import output_path, study, write_preview


def _load(path):
    from PIL import Image, ImageOps

    with Image.open(path, formats=("PNG", "JPEG")) as source:
        if source.width * source.height > 32 * 1024 * 1024 or getattr(source, "is_animated", False):
            raise ValueError("Use a static reference or export up to 32 Mi pixels")
        if source.mode not in ("RGB", "RGBA", "L", "LA", "P"):
            raise ValueError("Export an 8-bit RGB PNG or JPEG for comparison")
        image = ImageOps.exif_transpose(source).convert("RGBA")
        profile = source.info.get("icc_profile")
        if profile:
            from PIL import ImageCms
            try:
                icc = ImageCms.ImageCmsProfile(BytesIO(profile))
                image = ImageCms.profileToProfile(image, icc, ImageCms.createProfile("sRGB"), outputMode="RGBA")
            except (ImageCms.PyCMSError, OSError, ValueError) as exc:
                raise ValueError("Cannot interpret the embedded color profile. Export in sRGB") from exc
        return image


class ReferenceCache:
    """Keep one decoded reference per client. Never cache active canvas pixels."""

    def __init__(self):
        self._lock = Lock()
        self.clear()

    def clear(self):
        with self._lock:
            self._key = self._image = None

    def read(self, filename):
        path = Path(filename).resolve(strict=True)
        with self._lock:
            stat = path.stat()
            key = path, stat.st_ino, stat.st_size, stat.st_mtime_ns
            if key != self._key:
                self._image = _load(path)
                self._key = key
            return self._image


def _box(area):
    x, y = area["x"], area["y"]
    return x, y, x+area["width"], y+area["height"]


def _snapshot(sessions, options, area, size):
    """Ask for before and current together to avoid comparing across revisions."""
    from PIL import Image

    route = {k: options[k] for k in ("binding", "session_id", "compare_to") if k in options}
    sources = ["current", "before"] if "compare_to" in options else ["current"]
    extras = options.get("layer_views", [])
    views = [{"source": source} for source in sources]
    views.extend({"source": "current", **{k: v[k] for k in LAYER_VIEW if k in v}} for v in extras)
    response = study(sessions.execute, route | dict(
        crop_rect=area, max_side=max(32, area["width"], area["height"]),
        views=views))
    if (response["canvas_width"], response["canvas_height"]) != size:
        raise ValueError("Reference and canvas must have the same dimensions")
    images = []
    with Image.open(BytesIO(base64.b64decode(response["base64"], validate=True)), formats=("PNG",)) as board:
        for view, panel in zip(views, response["panels"], strict=True):
            if panel.get("layers") != view.get("layers"):
                raise ProtocolError("Unexpected study layer combination")
            source = view["source"]
            rect = panel["rect"]
            box = _box(rect)
            if (panel["source"] != source or panel["area"] != area or panel["mode"] != "color"
                    or panel["mirror"] or rect["width"] != area["width"] or rect["height"] != area["height"]
                    or min(box[:2]) < 0 or box[2] > board.width or box[3] > board.height):
                raise ProtocolError("Expected unscaled, aligned native panels")
            images.append(board.crop(box).convert("RGBA"))
    meta = {k: response[k] for k in ("document_generation", "frame_revision", "reference_revision",
                                    "changed_bounds", "changed_pixels") if k in response}
    return images[0], images[1] if len(sources) > 1 else None, meta, images[len(sources):]


def _file_crop(path, size, area):
    image = _load(path)
    if image.size != size:
        raise ValueError("All review images must have the same dimensions")
    return image.crop(_box(area))


def review(sessions, references, options, *, visual_only=False):
    from .review_analysis import analyze

    output = output_path(options)
    panels = options.get("panels")
    extra = options.get("layer_views", [])
    extra_images = []
    if visual_only and panels is None:
        # Keep all requested layer views when a third base panel would overflow.
        prior = "compare_to" in options or "previous_path" in options
        panels = ["reference", "previous", "current"] if prior and len(extra) <= 3 else ["reference", "current"]
    if extra:
        if "current_path" in options or options.get("summary_only"):
            raise ValueError("layer_views requires a live canvas and visible panels")
        panels = panels or ["reference", "current"]
        if len(panels) + len(extra) > 6:
            raise ValueError("Expected up to six panels including layer_views")
        for view in extra:
            validate_layer_view(view)
    if options.get("summary_only"):
        if panels:
            raise ValueError("Choose summary_only or panels")
        panels = []
    if "session_id" in options and "binding" in options:
        raise ValueError("Choose binding or session_id")
    if "current_path" in options and {"session_id", "binding", "compare_to"} & options.keys():
        raise ValueError("Choose current_path or a live canvas")
    if "previous_path" in options and "compare_to" in options:
        raise ValueError("Choose previous_path or compare_to")
    if (panels and {"previous", "previous_squint"}.intersection(panels)
            and not {"previous_path", "compare_to"} & options.keys()):
        raise ValueError("A previous panel requires previous_path or compare_to")
    ref = references.read(options["reference_path"])
    area = options.get("crop_rect", dict(x=0, y=0, width=ref.width, height=ref.height))
    x, y, right, bottom = _box(area)
    if x < 0 or y < 0 or right > ref.width or bottom > ref.height:
        raise ValueError("crop_rect outside the reference")
    width, height = area["width"], area["height"]
    count = 1 + int("compare_to" in options) + len(extra)
    if max(width, height) > 4096 or count * width * height > 16 * 1024 * 1024:
        raise ValueError("Choose a smaller crop_rect for full-resolution comparison")
    meta = dict(canvas_width=ref.width, canvas_height=ref.height)
    if "current_path" in options:
        current = _file_crop(options["current_path"], ref.size, area)
        previous = None
    else:
        current, previous, native, extra_images = _snapshot(sessions, options, area, ref.size)
        meta.update(native)
    if "previous_path" in options:
        previous = _file_crop(options["previous_path"], ref.size, area)
    reference = ref.crop(_box(area))
    if "sections" in options:
        from .sections import measure_sections
        images = {"reference": reference, "current": current}
        if previous is not None:
            images["before"] = previous
        meta["sections"] = measure_sections(images, area, options["sections"])
    stats, board = analyze(reference, current, previous, x=x, y=y,
                           panels=panels, max_side=options.get("max_side", 512),
                           layer_views=list(zip(extra, extra_images, strict=True)), visual_only=visual_only)
    meta.update(stats)
    if board is None:
        return meta | {"summary_only": True}
    buffer = BytesIO()
    board.save(buffer, format="PNG")
    if output:
        write_preview(output, buffer.getvalue())
        return meta | {"path": str(output)}
    return meta | {"mimeType": "image/png", "base64": base64.b64encode(buffer.getvalue()).decode("ascii")}
