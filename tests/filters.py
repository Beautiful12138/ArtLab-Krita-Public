"""Run native filter and histogram checks with -m tests.filters."""
import argparse
import base64
import io
import json
from pathlib import Path
from uuid import uuid4

from PIL import Image

from artlab.protocol.models import RPC_BY_TOOL
from artlab.recording.bundle import RecordingBundle
from artlab.session.foreground import execute
from tests.foreground import ROOT, cli, window
from tests.histogram import check_histogram
from tests.selection_edges import refuse
from tests.tile_history import DEV, session


SIZE = dict(width=192, height=128)
PNG_TOOLS = {"observe_canvas", "layer_filter_preview"}
HUE = dict(effect="hsv", hue=120)
GRAY = (88, 64)


def decode(png):
    image = Image.open(io.BytesIO(png)).convert("RGBA")
    assert image.size == (192, 128)
    return image


def near(pixel, expected):
    assert max(abs(a - b) for a, b in zip(pixel, expected, strict=True)) <= 2, (pixel, expected)


def exercise(call, folder, foreground):
    check_histogram(call, foreground)

    def observe(**options):
        return decode(call("observe_canvas", **options))

    def paint(layer, color, x, width, y=24, height=80):
        target = dict(target_uuid=layer["uuid"]) if foreground else dict(target_layer=layer["name"])
        call("selection_rectangle", x=x, y=y, width=width, height=height)
        call("stroke", **target, color=color, size=height + 10, preset_name="b) Basic-5 Size",
             dispatch_mode="engine_stroke", points=[dict(x=i, y=y + height // 2) for i in (4, 184)])
        call("selection_clear")

    layer = call("layer_create", name="Bands", placement="top")["layer"]
    target = dict(target_uuid=layer["uuid"]) if foreground else dict(name="Bands")
    refuse(call, "layer_filter", **target, scope="layer", **HUE)
    for x, color in ((16, "#FF0000"), (64, "#808080"), (112, "#C0C0C0")):
        paint(layer, color, x, 48)
    # Preview must include both the opaque background and the active layer above the target.
    paint(call("layer_create", name="Cover", placement="top")["layer"], "#0000FF", 24, 32, 32, 12)
    base = call("observe_canvas")
    original = decode(base)
    assert original.getpixel(GRAY) == (128, 128, 128, 255)
    assert original.getpixel((36, 64)) == (255, 0, 0, 255)
    (folder / "base.png").write_bytes(base)
    report = {}

    def trial(label, *, scope="layer", keep=False, **options):
        args = dict(**target, scope=scope, **options)
        before = call("doc_info")
        preview = call("layer_filter_preview", **args)
        expected = decode(preview)
        assert expected.getpixel((8, 112)) == (255, 255, 255, 255)
        assert expected.getpixel((36, 38)) == (0, 0, 255, 255)
        assert call("doc_info") == before and observe() == original, label
        reply = call("layer_filter", **args)
        assert reply["ok"] and reply["layer_uuid"] == layer["uuid"] and reply["bounds"], reply
        assert reply["effect"] == options["effect"]
        result = observe()
        assert result != original and result.tobytes() == expected.tobytes(), label
        (folder / (label + ".png")).write_bytes(preview)
        report[label] = [result.getpixel(point) for point in ((36, 64), GRAY, (111, 64), (112, 64))]
        assert call("undo")["undone"] == 1 and observe() == original, label
        if keep:
            # A preview must leave the redo branch usable.
            assert decode(call("layer_filter_preview", **args)).tobytes() == result.tobytes()
            assert call("redo")["redone"] == 1 and observe() == result
        return result

    absent = dict(target_uuid="{" + str(uuid4()) + "}") if foreground else dict(name="Missing")
    for tool in ("layer_filter_preview", "layer_filter"):
        refuse(call, tool, **absent, scope="layer", **HUE)
        refuse(call, tool, **target, scope="selection", **HUE)
    for field, value in (("locked", True), ("alpha_locked", True), ("visible", False)):
        call("layer_update", **target, **{field: value})
        for tool in ("layer_filter_preview", "layer_filter"):
            refuse(call, tool, **target, scope="layer", **HUE)
        call("layer_update", **target, **{field: not value})
    call("selection_rectangle", x=164, y=8, width=16, height=16)
    refuse(call, "layer_filter", **target, scope="selection", **HUE)
    call("selection_clear")
    assert observe() == original

    curve = [dict(x=0, y=0), dict(x=128 / 255, y=0.75), dict(x=1, y=1)]
    for index, channel in enumerate(("red", "green", "blue", "rgb")):
        for effect, settings, level in (("curves", dict(points=curve), 191), ("levels", dict(input_black=0.25), 86)):
            adjusted = trial(effect + "-" + channel, effect=effect, channel=channel, **settings)
            expected = [level if channel == "rgb" or i == index else 128 for i in range(3)]
            near(adjusted.getpixel(GRAY), (*expected, 255))
    warm = trial("balance", effect="color_balance", tone="midtones", cyan_red=40,
                 yellow_blue=-40, preserve_luminosity=False)
    red, green, blue, alpha = warm.getpixel(GRAY)
    assert red > green > blue and alpha == 255
    light = trial("dodge", effect="dodge", tone="midtones", exposure=0.5)
    dark = trial("burn", effect="burn", tone="midtones", exposure=0.5)
    assert light.getpixel(GRAY)[0] > 128 > dark.getpixel(GRAY)[0]
    blurred = trial("blur", effect="gaussian_blur", radius=6)
    sharp = trial("unsharp", effect="unsharp", radius=5, strength=0.8)
    assert 0 < blurred.getpixel((15, 64))[1] < 255
    assert 128 < blurred.getpixel((111, 64))[0] < blurred.getpixel((112, 64))[0] < 192
    assert sharp.getpixel((111, 64))[0] < 128 and sharp.getpixel((112, 64))[0] > 192

    # Keep a permanent transparency mask on the target while applying soft selections.
    call("selection_rectangle", x=8, y=8, width=128, height=112)
    mask = call("layer_mask", **target, action="create", mask_name="Window")
    call("selection_rectangle", x=36, y=48, width=24, height=32, feather=5)
    original = observe()
    assert original.getpixel((144, 64)) == (255, 255, 255, 255)
    probes = [dict(x=x, y=64) for x in range(32, 41)]
    selected = call("selection_info", samples=probes)
    assert len(set(selected["values"])) > 3
    # Whole-layer scope ignores an active selection. Partial strength applies only once.
    hue = trial("hue", **HUE)
    near(hue.getpixel((21, 64)), (0, 255, 0, 255))
    near(trial("mix", mix=0.5, **HUE).getpixel((36, 64)), (128, 128, 0, 255))
    soft = trial("soft-mix", scope="selection", mix=0.5, **HUE)
    for sample, weight in zip(probes, selected["values"], strict=True):
        near(soft.getpixel((sample["x"], sample["y"])), (255 - weight / 2, weight / 2, 0, 255))
    if not foreground:
        call("record_start", output_dir=str(folder / "recording"), substrokes=False)
    final = trial("feather", scope="selection", keep=True, **HUE)
    for sample, weight in zip(probes, selected["values"], strict=True):
        near(final.getpixel((sample["x"], sample["y"])), (255 - weight, weight, 0, 255))
    assert final.getpixel((21, 64)) == (255, 0, 0, 255)
    assert call("selection_info", samples=probes) == selected
    if not foreground:
        call("record_stop")
        frames = [image.convert("RGBA") for _, _, image, _ in RecordingBundle(folder / "recording").projections()]
        assert frames == [original, final, original, final]

    path = folder / "filters.kra"
    call("doc_save", path=str(path), copy_only=foreground)
    if foreground:
        assert call("foreground", action="pause")["paused"]
        for tool in ("layer_filter_preview", "layer_filter"):
            refuse(call, tool, -32004, **target, scope="layer", **HUE)
        assert call("canvas_histogram", bins=16)
    else:
        call("doc_close", force=False)
        call("doc_open", path=str(path))
    assert observe() == final and call("selection_info", samples=probes)["values"] == selected["values"]
    assert any(n["uuid"] == mask["mask_uuid"] and n["parent_uuid"] == layer["uuid"]
               for n in call("layer_list")["layers"])
    if not foreground:
        call("doc_close", force=True)
        call("doc_create", mode="true_pixel", grid_width=8, grid_height=8, pixel_scale=4)
        for tool in ("layer_filter_preview", "layer_filter"):
            refuse(call, tool, name=call("layer_list")["layers"][0]["name"], scope="layer", **HUE)
    (folder / "checks.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    print(folder.name, "feather", selected["values"], "balance", (red, green, blue), flush=True)
    return final, report


def run(exe, mode):
    output = ROOT / "build/tests" / ("filters-" + uuid4().hex[:10])
    output.mkdir(parents=True)
    print(exe, output, flush=True)
    results = []
    if mode != "foreground":
        folder = output / "offscreen"
        folder.mkdir()
        with session(exe) as k:
            k.call("doc_create", **SIZE)

            def offscreen(tool, **kwargs):
                result = k.call(tool, **kwargs)
                return k.images[0] if tool in PNG_TOOLS else result

            results.append(exercise(offscreen, folder, False))
    if mode != "offscreen":
        folder = output / "foreground"
        folder.mkdir()
        with window(exe, folder) as (run_id, proc):
            bound = execute("foreground.control", dict(action="new", run_id=run_id, **SIZE), 60)
            assert bound["pid"] == proc.pid and bound["run_id"] == run_id

            def foreground(tool, **kwargs):
                result = execute(RPC_BY_TOOL["krita_" + tool], dict(binding=bound["binding"], **kwargs), 60)
                if tool == "layer_filter_preview" and kwargs.get("effect") == "levels" and kwargs.get("channel") == "rgb":
                    path = folder / "cli-preview.png"
                    cli("layer-filter-preview", "--binding", bound["binding"], "--target-uuid", kwargs["target_uuid"],
                        "--scope", "layer", "--effect", "levels", "--input-black", "0.25", "--out-image", str(path))
                    assert decode(path.read_bytes()) == decode(base64.b64decode(result["base64"]))
                return base64.b64decode(result["base64"]) if tool in PNG_TOOLS else result

            results.append(exercise(foreground, folder, True))
    assert results[0] == results[-1]
    print("Histogram, filter preview and application OK", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, default=DEV)
    parser.add_argument("--mode", choices=["offscreen", "foreground", "both"], default="both")
    args = parser.parse_args()
    run(args.exe.resolve(), args.mode)
