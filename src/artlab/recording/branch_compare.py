"""Compare aligned, native PNG exports before resizing them for review."""
import base64
from io import BytesIO
from math import ceil, sqrt

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps


_PIXELS = 32 * 1024**2
_SHEET_PIXELS = 16 * 1024**2
_LABELS = {"start", "A", "B", "C", "D", "E", "F"}
_GAP, _HEADER = 10, 32


def _open(data):
    if not isinstance(data, bytes) or not 25 <= len(data) <= 136 * 1024**2:
        raise ValueError("Expected a bounded PNG byte string")
    if not data.endswith(b"\x00\x00\x00\x00IEND\xaeB\x60\x82"):
        raise ValueError("Incomplete PNG")
    try:
        image = Image.open(BytesIO(data), formats=("PNG",))
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError("Invalid PNG") from exc
    if (image.width * image.height > _PIXELS or max(image.size) > 65536
            or image.n_frames != 1 or data[24] > 8):
        image.close()
        raise ValueError("Expected a single PNG frame up to 32 Mi pixels and 8 bits per channel")
    return image


def _load(data, size, box):
    try:
        with _open(data) as image:
            if image.size != size:
                raise ValueError("Cannot compare different canvas dimensions")
            if image.mode == "RGBA":
                return image.crop(box)
            if box == (0, 0, *size):
                return image.convert("RGBA")
            return image.crop(box).convert("RGBA")
    except (OSError, SyntaxError) as exc:
        raise ValueError("Cannot decode PNG") from exc


def _region(crop, width, height):
    if crop is None:
        return 0, 0, width, height
    if (not isinstance(crop, dict) or crop.keys() != {"x", "y", "width", "height"}
            or any(type(v) is not int for v in crop.values())):
        raise ValueError("Expected integer crop_rect with x, y, width and height")
    x, y, w, h = (crop[k] for k in ("x", "y", "width", "height"))
    if not (0 <= x < x + w <= width and 0 <= y < y + h <= height):
        raise ValueError("crop_rect outside canvas")
    return x, y, x + w, y + h


def _compare(before, after, x, y, display):
    # Full-resolution RGBA. Pillow RGBA.getbbox() alone can miss RGB-only
    # edits. Bound the temporary split channels to a strip at a time.
    mask = Image.new("L", before.size)
    rows = max(1, 1024**2 // before.width)
    for top in range(0, before.height, rows):
        box = 0, top, before.width, min(top + rows, before.height)
        r, g, b, a = ImageChops.difference(before.crop(box), after.crop(box)).split()
        mask.paste(ImageChops.lighter(ImageChops.lighter(r, g), ImageChops.lighter(b, a)), (0, top))
    bounds = None
    if box := mask.getbbox():
        left, top, right, bottom = box
        bounds = dict(x=x + left, y=y + top, width=right-left, height=bottom-top)
    changes = dict(changed_pixels=mask.width * mask.height - mask.histogram()[0], changed_bounds=bounds)
    if display is None:
        return changes, None
    # Keep a single 1-level change visible even inside a large reduction
    # cell. Brighter areas indicate larger mean absolute channel differences.
    mean = mask.convert("F").resize(display, Image.Resampling.BOX)
    touched = mean.point(lambda value: value * (_PIXELS * 64)).convert("L")
    heat = ImageChops.lighter(touched.point(lambda value: min(value, 64)), mean.convert("L"))
    return changes, ImageOps.colorize(heat, "#171d26", "#fff4a7", mid="#fc8450", midpoint=64)


def compare_images(images, *, crop_rect=None, max_side=512, columns=None, differences=False):
    """Return a numbered PNG sheet and exact changes relative to the first input.

    Panel rects address the sheet. Crop and change bounds address the canvas.
    """
    if not isinstance(images, dict) or not 2 <= len(images) <= 7 or not images.keys() <= _LABELS:
        raise ValueError("Expected 2 to 7 images named start or A through F")
    if type(max_side) is not int or not 32 <= max_side <= 1024:
        raise ValueError("Expected max_side between 32 and 1024")
    if type(differences) is not bool:
        raise ValueError("Expected boolean differences")
    labels = list(images)
    count = len(labels) * 2 - 1 if differences else len(labels)
    if columns is None:
        columns = count if count <= 3 else ceil(sqrt(count))
        if differences and len(labels) in (3, 4):
            columns = len(labels)
    if type(columns) is not int or not 1 <= columns <= 7:
        raise ValueError("Expected columns between 1 and 7")
    columns = min(columns, count)
    with _open(images[labels[0]]) as first:
        size = first.size
    box = _region(crop_rect, *size)
    x, y, right, bottom = box
    width, height = right-x, bottom-y
    scale = min(1, max_side / max(width, height))
    w, h = max(1, round(width * scale)), max(1, round(height * scale))
    cell = max(132, w)
    layout = columns * (cell + _GAP) + _GAP, ceil(count / columns) * (h + _HEADER + _GAP) + _GAP
    if layout[0] * layout[1] > _SHEET_PIXELS:
        raise ValueError("Comparison sheet exceeds 16 Mi pixels. Reduce max_side or adjust columns")
    sheet = Image.new("RGBA", layout, "#11151c")
    draw = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.load_default(size=14)
    except (TypeError, ImportError):
        font = ImageFont.load_default()  # Pillow 10.0 or a build without FreeType
    panels, changes = [], {}
    # When the image rows are full, place each heatmap directly under
    # its source. Reserve the baseline slot for the change counts.
    offset = int(differences and len(labels) % columns == 0 and columns > 1)

    def draw_panel(index, label, picture, diff=False):
        left = _GAP + index % columns * (cell + _GAP)
        top = _GAP + index // columns * (h + _HEADER + _GAP)
        accent = "#fb965d" if diff else "#64ddc7" if index == 0 else "#a7caff"
        draw.rounded_rectangle((left, top, left + cell - 1, top + _HEADER + h - 1), 5, fill="#232c39")
        draw.rounded_rectangle((left+5, top+5, left+31, top+26), 4, fill=accent)
        number = index + 1 - (offset if diff else 0)
        draw.text((left+10, top+7), f"{number:02}", fill="#11151c", font=font)
        title = f"{label} vs {labels[0]}" if diff else label + ("  /  BASE" if index == 0 else "")
        draw.text((left+40, top+7), title, fill=accent, font=font)
        rect = dict(x=left+(cell-w)//2, y=top+_HEADER, width=w, height=h)
        sheet.paste(picture, (rect["x"], rect["y"]))
        panels.append(dict(label=label, source="difference" if diff else "image", rect=rect))

    base = _load(images[labels[0]], size, box)
    for i, label in enumerate(labels):
        image = _load(images[label], size, box) if i else base
        draw_panel(i, label, image.resize((w, h), Image.Resampling.LANCZOS) if image.size != (w, h) else image)
        if i:
            changes[label], heat = _compare(base, image, x, y, (w, h) if differences else None)
            if heat is not None:
                draw_panel(len(labels) + i - 1 + offset, label, heat, True)
            image.close()
    if offset and h >= 24 * len(changes):
        top = _GAP + len(labels) // columns * (h + _HEADER + _GAP)
        draw.text((_GAP + 6, top + 7), "CHANGED PIXELS", fill="#9babbf", font=font)
        for i, (label, stats) in enumerate(changes.items()):
            y0 = top + _HEADER + i * 24
            draw.text((_GAP + 6, y0), label, fill="#fb965d", font=font)
            draw.text((_GAP + 47, y0), f"{stats['changed_pixels']:,}", fill="#f0f4f9", font=font)
    panels.sort(key=lambda panel: (panel["rect"]["y"], panel["rect"]["x"]))
    output = BytesIO()
    sheet.save(output, format="PNG")
    return dict(mimeType="image/png", base64=base64.b64encode(output.getbuffer()).decode("ascii"),
                width=sheet.width, height=sheet.height, canvas_width=size[0], canvas_height=size[1],
                crop_rect=dict(x=x, y=y, width=width, height=height), panels=panels, changes=changes)
