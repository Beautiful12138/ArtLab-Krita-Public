"""Compare native histograms to the exact pixels returned by canvas.observe."""
import io

from PIL import Image

from tests.selection_edges import refuse


def _expected(image, bins):
    counts = {key: [0] * bins for key in ("red", "green", "blue", "luma")}
    pixels = 0
    data = image.load()
    for y in range(image.height):
        for x in range(image.width):
            r, g, b, alpha = data[x, y]
            if not alpha:
                continue
            pixels += 1
            luma = (2126 * r + 7152 * g + 722 * b + 5000) // 10000
            for key, value in zip(counts, (r, g, b, luma), strict=True):
                counts[key][value * bins // 256] += 1
    return dict(counts, bins=bins, pixels=pixels, transparent=image.width * image.height - pixels)


def check_histogram(call, foreground=False):
    """Use a clean paint document at least 64 × 64, then undo all test marks."""
    def observe(**options):
        return Image.open(io.BytesIO(call("observe_canvas", **options))).convert("RGBA")

    original = observe()
    full = dict(x=0, y=0, width=original.width, height=original.height)
    previous = call("layer_list")["layers"]
    layer = call("layer_create", name="Histogram", placement="top")["layer"]
    target = dict(target_uuid=layer["uuid"]) if foreground else dict(target_layer=layer["name"])
    single = dict(layer_name=layer["name"])
    empty = call("canvas_histogram", **single)
    assert empty == dict(_expected(observe(**single), 16), bounds=full)
    assert empty["pixels"] == 0

    for color, y, opacity in (("#2060F0", 16, 1), ("#FC6010", 44, 0.5)):
        call("stroke", **target, preset_name="b) Basic-5 Size", dispatch_mode="engine_stroke",
             color=color, size=16, opacity=opacity, points=[dict(x=x, y=y) for x in (10, 54)])
    painted = observe()
    isolated = observe(**single)
    assert isolated.getpixel((32, 16)) == (32, 96, 240, 255)
    assert 0 < isolated.getpixel((32, 44))[3] < 255
    assert call("canvas_histogram") == dict(_expected(painted, 16), bounds=full)
    assert call("canvas_histogram", **single, bins=256) == dict(_expected(isolated, 256), bounds=full)

    # Intersect a partly off-canvas crop. Include partially transparent pixels
    # at full weight, leave fully transparent pixels out of all four channels.
    crop = dict(x=-4, y=31, width=44, height=26)
    bounds = dict(x=0, y=31, width=40, height=26)
    histogram = call("canvas_histogram", **single, crop_rect=crop, bins=64)
    assert histogram == dict(_expected(isolated.crop((0, 31, 40, 57)), 64), bounds=bounds)
    assert histogram["pixels"] and histogram["transparent"]
    refuse(call, "canvas_histogram", layer_name="Absent")
    refuse(call, "canvas_histogram", -32602, crop_rect=dict(x=original.width, y=0, width=2, height=2))
    assert observe() == painted and observe(**single) == isolated
    for _ in range(3):
        assert call("undo")["undone"] == 1
    assert observe() == original
    assert [n["uuid"] for n in call("layer_list")["layers"]] == [n["uuid"] for n in previous]
