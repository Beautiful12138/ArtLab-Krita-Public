"""Compare aligned crops in canvas coordinates, independently of the display scale."""

from PIL import Image, ImageChops, ImageFilter, ImageOps, ImageStat

from ..protocol.models import REVIEW_PANELS


def _luma(image):
    return image.convert("L", (0.2126, 0.7152, 0.0722, 0))


def _visible(image):
    if image.mode == "RGB":
        return image
    if image.mode != "RGBA":
        raise ValueError("Expected RGB or RGBA review pixels")
    # Composite once so hidden RGB affects neither the comparison nor its previews.
    rgb = Image.new("RGB", image.size, "white")
    rgb.paste(image, mask=image.getchannel("A"))
    return rgb


def _describe(image):
    luma = _luma(image)
    stats = dict(median_rgb="#%02X%02X%02X" % tuple(ImageStat.Stat(image).median),
                 mean_luma=ImageStat.Stat(luma).mean[0])
    return stats, _edges(luma)


def _edges(luma):
    # Match the right/down gradient used in canvas.study. Remove offset wraparound.
    w, h = luma.size
    right = ImageChops.difference(luma, ImageChops.offset(luma, -1, 0))
    below = ImageChops.difference(luma, ImageChops.offset(luma, 0, -1))
    right.paste(0, (w-1, 0, w, h))
    below.paste(0, (0, h-1, w, h))
    return ImageChops.lighter(right, below)


def _mae(difference):
    return sum(ImageStat.Stat(difference).sum) / (3 * difference.width * difference.height)


def _regions(difference, prior, x, y):
    """Rank blocks separately so a large improvement cannot mask a small regression."""
    w, h = difference.size
    cols, rows = min(12, w), min(12, h)
    blocks = []
    for row in range(rows):
        for col in range(cols):
            left, top = col*w//cols, row*h//rows
            right, bottom = (col+1)*w//cols, (row+1)*h//rows
            box = left, top, right, bottom
            area = dict(x=x+left, y=y+top, width=right-left, height=bottom-top)
            block = dict(area=area, rgb_mae=_mae(difference.crop(box)))
            if prior is not None:
                block["previous_rgb_mae"] = _mae(prior.crop(box))
            blocks.append(block)

    def largest(score):
        ordered = sorted(blocks, key=score, reverse=True)
        return [block for block in ordered[:3] if score(block) > 0]

    regions = dict(hotspots=largest(lambda b: b["rgb_mae"]))
    if prior is not None:
        regions.update(improved=largest(lambda b: b["previous_rgb_mae"] - b["rgb_mae"]),
                       regressed=largest(lambda b: b["rgb_mae"] - b["previous_rgb_mae"]))
    return regions


def _measure(meta, images):
    """Keep full-resolution statistics out of image-only reviews."""
    ref = images["reference"]
    meta["reference"], ref_edges = _describe(ref)

    def compare(name):
        image = images[name]
        stats, edges = _describe(image)
        difference = ImageChops.difference(ref, image)
        edge_error = ImageChops.difference(ref_edges, edges)
        meta[name] = stats | dict(rgb_mae=_mae(difference), edge_mae=ImageStat.Stat(edge_error).mean[0],
                                  luma_delta=stats["mean_luma"] - meta["reference"]["mean_luma"])
        return difference, edges

    images["difference"], current_edges = compare("current")
    prior = None
    if "previous" in images:
        prior, _ = compare("previous")
    meta.update(_regions(images["difference"], prior, meta["area"]["x"], meta["area"]["y"]))
    return ref_edges, current_edges


def _layout(area, panels, max_side):
    w, h = area["width"], area["height"]
    scale = min(1, max_side / max(w, h))
    pw, ph = max(1, round(w * scale)), max(1, round(h * scale))
    cols = 2 if len(panels) == 4 else min(3, len(panels))
    rows = (len(panels) + cols - 1) // cols
    width, height = cols * (pw + 4) - 4, rows * (ph + 4) - 4
    if width * height > 16 * 1024 * 1024:
        raise ValueError("Review board too large. Reduce max_side")
    layout = []
    for i, name in enumerate(panels):
        rect = dict(x=(i % cols)*(pw+4), y=(i // cols)*(ph+4), width=pw, height=ph)
        panel = dict(source=name, rect=rect, area=area, scale_x=pw/w, scale_y=ph/h)
        if name.endswith("_squint"):
            # Apply before display scaling so every source is seen at the same detail level.
            panel["blur_radius"] = max(w, h) / 180
        layout.append(panel)
    return dict(panels=layout, width=width, height=height)


def _render(meta, images, reference_edges, current_edges):
    board = Image.new("RGBA", (meta["width"], meta["height"]))
    for panel in meta["panels"]:
        name, rect = panel["source"], panel["rect"]
        if name == "edges":
            # Cyan reference and red current gradients add up to gray where aligned.
            frame = Image.merge("RGB", (current_edges, reference_edges, reference_edges))
            frame = frame.point(lambda v: min(255, v * 4))
        elif name == "heatmap":
            error = images["difference"].convert("L", (1/3, 1/3, 1/3, 0))
            frame = ImageOps.colorize(error, "black", "white", "#ff4800", midpoint=32, whitepoint=128)
        elif name.endswith("_squint"):
            source = images[name.removesuffix("_squint")]
            frame = _luma(source).filter(ImageFilter.GaussianBlur(panel["blur_radius"]))
        else:
            frame = images[name]
        size = rect["width"], rect["height"]
        if size != frame.size:
            frame = frame.resize(size, Image.Resampling.BOX)
        board.paste(frame, (rect["x"], rect["y"]))
    return board


def analyze(reference, current, previous=None, *, x=0, y=0, panels=None, max_side=512, layer_views=(),
            visual_only=False):
    """Return aligned views and measurements. Empty panels skip rendering, visual_only skips measurements."""
    if panels is None:
        panels = ["reference", "current", "difference"]
    if len(panels) + len(layer_views) > 6 or any(name not in REVIEW_PANELS for name in panels):
        raise ValueError("Expected up to six review panels")
    show_previous = "previous" in panels or "previous_squint" in panels
    if show_previous and previous is None:
        raise ValueError("A previous image is required for the previous panel")
    if layer_views and not panels:
        raise ValueError("Layer views require visible panels")
    w, h = reference.size
    if not w or not h or any(im is not None and im.size != reference.size for im in (current, previous)):
        raise ValueError("Review crops must have identical nonempty dimensions")
    if not 1 <= max_side <= 4096:
        raise ValueError("Invalid review max_side")
    area = dict(x=x, y=y, width=w, height=h)
    meta = dict(area=area, matte="#FFFFFF", panels=[])
    if panels:
        names = [f"layers_{i}" for i in range(len(layer_views))]
        meta.update(_layout(area, [*panels, *names], max_side))

    images = {"reference": _visible(reference), "current": _visible(current)}
    if previous is not None and (not visual_only or show_previous):
        images["previous"] = _visible(previous)
    for i, (view, crop) in enumerate(layer_views):
        if crop.size != (w, h):
            raise ValueError("Misaligned layer view")
        mode = view.get("mode", "color")
        if mode == "alpha":
            frame = crop.getchannel("A").convert("RGB")
        else:
            frame = _visible(crop)
            if mode == "impact":
                frame = ImageChops.difference(frame, images["current"])
        images[names[i]] = frame
        meta["panels"][len(panels) + i].update(view, mode=mode)

    if visual_only:
        ref_edges = current_edges = None
        if "edges" in panels:
            ref_edges = _edges(_luma(images["reference"]))
            current_edges = _edges(_luma(images["current"]))
        if "difference" in panels or "heatmap" in panels:
            images["difference"] = ImageChops.difference(images["reference"], images["current"])
    else:
        ref_edges, current_edges = _measure(meta, images)
    board = _render(meta, images, ref_edges, current_edges) if panels else None
    return meta, board
