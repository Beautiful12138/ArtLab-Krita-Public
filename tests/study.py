"""Verify native study views, reference lifetimes and stroke batches with -m tests.study."""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
import time
from uuid import uuid4

from PIL import Image, ImageChops

from artlab.adapters.cli import run as run_cli
from artlab.protocol.messages import RpcError
from artlab.protocol.models import RPC_BY_TOOL
from artlab.recording.bundle import RecordingBundle
from artlab.session.foreground import execute
from tests.foreground import ROOT, window
from tests.selection_edges import refuse
from tests.tile_history import DEV, session


SIZE = dict(width=192, height=128)
FULL = dict(x=0, y=0, **SIZE)
CROP = dict(x=10, y=20, width=80, height=40)
STROKES = [dict(preset_name="b) Basic-5 Size", size=16, color=color, opacity=opacity,
                points=[dict(x=x, y=y), dict(x=x + 40, y=y)])
           for x, y, color, opacity in [(24, 40, "#E05030", 1), (112, 84, "#0078FF", 0.5)]]
IMAGES = {"study_canvas", "observe_canvas", "stroke_batch"}


def decode(png):
    with Image.open(io.BytesIO(png)) as image:
        assert image.format == "PNG"
        pixels = image.convert("RGBA")
        # Krita and a freshly allocated study board can carry different DPI metadata.
        pixels.info.clear()
        return pixels


def box(rect):
    x, y = rect["x"], rect["y"]
    return x, y, x + rect["width"], y + rect["height"]


def panels(reply, png):
    board = decode(png)
    assert board.size == (reply["width"], reply["height"])
    images = []
    for panel in reply["panels"]:
        x, y, right, bottom = box(panel["rect"])
        assert 0 <= x < right <= board.width and 0 <= y < bottom <= board.height
        if "scale_x" in panel or "scale_y" in panel:
            assert abs(panel["scale_x"] * panel["area"]["width"] - (right - x)) < 1e-5
            assert abs(panel["scale_y"] * panel["area"]["height"] - (bottom - y)) < 1e-5
        else:
            area = panel.get("area") or reply["area"]
            assert area["width"] > 0 and area["height"] > 0
        images.append(board.crop((x, y, right, bottom)))
    return images


def exercise(call, folder, foreground):
    def observe(**options):
        return decode(call("observe_canvas", **options)[1])

    def study(label=None, **options):
        reply, png = call("study_canvas", **options)
        if label:
            (folder / (label + ".png")).write_bytes(png)
        return reply, panels(reply, png)

    layer = call("layer_create", name="Ink", placement="top")["layer"]
    target = dict(target_uuid=layer["uuid"]) if foreground else dict(target_layer="Ink")
    if not foreground:
        call("record_start", output_dir=str(folder / "recording"), substrokes=False)
    blank = observe()
    before = call("doc_info")
    ref, (base,) = study(remember=True)
    assert base == blank and ref["panels"][0].get("area", ref["area"]) == FULL
    key = ref["reference_id"]
    local, (empty,) = study(layer_name="Ink", crop_rect=CROP, remember=True)
    assert empty.getbbox() is None
    ink = local["reference_id"]
    refuse(call, "study_canvas", compare_to=ink)
    refuse(call, "study_canvas", compare_to=key, layer_name="Ink")
    missing = uuid4().hex
    refuse(call, "study_canvas", compare_to=missing)
    refuse(call, "stroke_batch", **target, strokes=STROKES, study=dict(compare_to=missing))
    assert call("doc_info") == before and observe() == blank

    # Submit just two strokes, then ask for feedback in the very same MCP or CLI call.
    comparison = dict(compare_to=key, columns=3, views=[dict(source=s) for s in ("before", "current", "difference")])
    batch, png = call("stroke_batch", **target, strokes=STROKES, study=comparison)
    assert batch["completed"] == 2
    feedback = batch["canvas"]
    assert feedback["document_generation"] == ref["document_generation"]
    assert feedback["reference_revision"] == ref["frame_revision"] < feedback["frame_revision"]
    (folder / "batch.png").write_bytes(png)
    old, current, difference = panels(feedback, png)
    painted = observe()
    assert old == blank and current == painted
    rgb_diff = ImageChops.difference(blank, painted).convert("RGB")
    assert difference == rgb_diff.convert("RGBA")
    red, green, blue = rgb_diff.split()
    count = blank.width * blank.height - ImageChops.lighter(ImageChops.lighter(red, green), blue).histogram()[0]
    assert feedback["changed_pixels"] == count > 0
    assert box(feedback["changed_bounds"]) == rgb_diff.getbbox()

    # The cropped reference has its own origin. Report changes in absolute paint coordinates.
    info = call("doc_info")
    isolated = observe(layer_name="Ink")
    change, (zoom, alpha, coverage) = study(
        "focus", compare_to=ink, layer_name="Ink", padding=3,
        views=[dict(focus_changes=True, view_scale=2, mirror=True), dict(mode="alpha"), dict(source="difference")])
    a, b, c, d = ImageChops.difference(empty, isolated.crop(box(CROP))).getbbox(alpha_only=False)
    bounds = (a + CROP["x"], b + CROP["y"], c + CROP["x"], d + CROP["y"])
    assert box(change["changed_bounds"]) == bounds
    x, y, right, bottom = bounds
    focused = (x - 3, y - 3, right + 3, bottom + 3)
    first = change["panels"][0]
    assert first["mirror"] and first["source"] == "current" and box(first["area"]) == focused
    expected = isolated.crop(focused).transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    assert zoom.size == (2 * expected.width, 2 * expected.height)
    expected = expected.resize(zoom.size, Image.Resampling.NEAREST)
    assert zoom.tobytes() == expected.tobytes(), first
    assert alpha == isolated.crop(box(CROP)).getchannel("A").convert("RGBA")
    assert coverage.getpixel((30, 20)) == (255, 255, 255, 255)
    assert coverage.getpixel((0, 0)) == (0, 0, 0, 255)
    refuse(call, "study_canvas", compare_to=ink, layer_name="Ink", crop_rect=FULL)
    part = dict(x=30, y=37, width=10, height=6)
    subset, (swatch,) = study(compare_to=ink, layer_name="Ink", crop_rect=part)
    assert subset["changed_pixels"] == 60 and subset["changed_bounds"] == part
    assert swatch == isolated.crop(box(part))

    modes = ["grayscale", "values", "saturation", "red", "green", "blue"]
    report, colors = study("channels", views=[dict(mode=m) for m in modes])
    assert [v["mode"] for v in report["panels"]] == modes
    r, g, b, a = painted.getpixel((40, 40))
    assert (r, g, b, a) == (224, 80, 48, 255)
    luma = round(.2126 * r + .7152 * g + .0722 * b)
    for image, level in zip(colors, [luma, 128, round(255 * (r - b) / r), r, g, b], strict=True):
        assert image.getpixel((40, 40)) == (level, level, level, 255)
    _, (edge, blurred, detail) = study("form", views=[dict(mode="edges"), dict(mode="blur"), dict(crop_rect=CROP)])
    assert detail == painted.crop(box(CROP))
    assert edge.getpixel((8, 8))[:3] == (0, 0, 0) and edge.getchannel("R").getextrema()[1] > 0
    assert blurred != painted and blurred.getpixel((40, 32)) != painted.getpixel((40, 32))
    _, (small,) = study(max_side=96)
    assert small.size == (96, 64)
    assert call("doc_info") == info and observe() == painted

    # A study is read-only even between undo and redo. Its pixels must never enter the recording.
    assert call("undo")["undone"] == 1
    one = observe()
    assert one != blank and one != painted
    assert call("undo")["undone"] == 1 and observe() == blank
    same, (fallback,) = study(compare_to=key, views=[dict(focus_changes=True)])
    assert same["changed_pixels"] == 0 and same["changed_bounds"] is None and fallback == blank
    assert call("redo")["redone"] == 1 and observe() == one
    assert call("redo")["redone"] == 1 and observe() == painted
    if not foreground:
        call("record_stop")
        frames = [im.convert("RGBA").tobytes() for _, _, im, _ in RecordingBundle(folder / "recording").projections()]
        assert frames == [im.tobytes() for im in (blank, one, painted, one, blank, one, painted)]
    call("selection_rectangle", **CROP)
    selection = call("selection_info")
    assert study(views=[dict(mirror=True), dict(mode="edges")])[0]["area"] == FULL
    assert call("selection_info") == selection
    call("selection_clear")
    path = folder / "study.kra"
    call("doc_save", path=str(path), copy_only=foreground)
    if foreground:
        # The new client-only comparison must stay on the same foreground view.
        sample = folder / "target.png"
        sample.write_bytes(call("observe_canvas")[1])
        trial, png = call("stroke_batch", **target, strokes=[STROKES[1]], auto_review=True)
        review = trial["canvas"]
        assert review["changed_pixels"] > 0 and len(panels(review, png)) == 4
        report = call("review_canvas", reference_path=str(sample), compare_to=review["compare_to"])
        assert report["current"]["rgb_mae"] > 0 == report["previous"]["rgb_mae"]
        assert call("undo")["undone"] == 1 and observe() == painted
        # Watch from a second client and request a stop only after seeing real paint.
        start = study(remember=True)[0]["reference_id"]
        marks = [dict(preset_name="b) Basic-5 Size", size=3, color="#222222",
                      points=[dict(x=16 + i, y=114)]) for i in range(128)]
        with ThreadPoolExecutor(max_workers=1) as worker:
            pending = worker.submit(call, "stroke_batch", **target, strokes=marks, auto_review=True)
            deadline = time.monotonic() + 20
            while not study(compare_to=start, max_side=64)[0]["changed_pixels"]:
                assert not pending.done() and time.monotonic() < deadline
                time.sleep(.01)
            assert call("foreground", action="pause")["paused"]
            try:
                pending.result(timeout=30)
            except RpcError as error:
                assert error.code == -32004 and error.data["phase"] == "stroke", error.as_dict()
                completed = error.data["completed"]
                assert 0 < completed < len(marks), error.as_dict()
            else:
                raise AssertionError("The batch finished before it could be interrupted")
        stopped, (frozen,) = study(compare_to=start)
        _, top, right, _ = box(stopped["changed_bounds"])
        assert top > 100 and abs(right - (16 + completed)) <= 3, (stopped, completed)
        print("Paused after", completed, "of", len(marks), "strokes", flush=True)
        # Each automatic review consumes one reference. Compare against the
        # latest checkpoint, so eviction cannot hide a missing pause guard.
        comparison = comparison | dict(compare_to=start)
        # A fresh request from the test client must be rejected while paused.
        try:
            call("stroke_batch", **target, strokes=STROKES, study=comparison)
        except RpcError as error:
            assert error.code == -32004 and error.data["completed"] == 0, error.as_dict()
        else:
            raise AssertionError("A paused batch was accepted")
        _, (_, final, _) = study(**comparison)
        assert final == frozen and final.crop((0, 0, 192, 100)) == painted.crop((0, 0, 192, 100))
    else:
        call("doc_close", force=False)
        call("doc_open", path=str(path))
        assert observe() == painted
        refuse(call, "study_canvas", compare_to=key)
        # A rendering failure must not evict one of the four retained references.
        refs = [study(remember=True)[0]["reference_id"] for _ in range(4)]
        refuse(call, "study_canvas", -32602, remember=True, max_side=4096, views=[dict(view_scale=16)] * 3)
        assert study(compare_to=refs[0])[0]["changed_pixels"] == 0
        study(remember=True)
        refuse(call, "study_canvas", compare_to=refs[0])
        refuse(call, "stroke_batch", **target, strokes=STROKES, study=dict(compare_to=refs[0]))
        assert observe() == painted
        assert study(compare_to=refs[1])[0]["changed_pixels"] == 0
        # Names can be reused. A reference follows the layer's UUID.
        layer_ref = study(layer_name="Ink", remember=True)[0]["reference_id"]
        call("layer_update", name="Ink", new_name="Original")
        call("layer_create", name="Ink", placement="top")
        assert study(layer_name="Original", compare_to=layer_ref)[0]["changed_pixels"] == 0
        refuse(call, "study_canvas", layer_name="Ink", compare_to=layer_ref)
    print(folder.name, count, feedback["changed_bounds"], flush=True)
    return painted, feedback["changed_bounds"], count


def run(exe, mode):
    output = ROOT / "build/tests" / ("study-" + uuid4().hex[:10])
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
                return (result, k.images[0]) if tool in IMAGES else result

            results.append(exercise(offscreen, folder, False))
    if mode != "offscreen":
        folder = output / "foreground"
        folder.mkdir()
        with window(exe, folder) as (run_id, proc):
            bound = execute("foreground.control", dict(action="new", run_id=run_id, **SIZE), 60)
            assert bound["pid"] == proc.pid and bound["run_id"] == run_id
            # Release a test binding normally, then attach to the identical view
            # from another client. A remembered frame cannot cross this boundary.
            old = bound["binding"]
            ref = execute("canvas.study", dict(binding=old, remember=True), 60)["reference_id"]
            execute("foreground.control", dict(action="detach", binding=old), 60)
            # Give the just-created view a turn to process its initial projection.
            time.sleep(.4)
            bound = execute("foreground.control", dict(action="attach", run_id=run_id, view_id=bound["view_id"]), 60)
            assert bound["pid"] == proc.pid and bound["binding"] != old

            def foreground(tool, **kwargs):
                if tool == "review_canvas":
                    return run_cli(["review", "--binding", bound["binding"], "--summary-only",
                                    "--reference-path", kwargs["reference_path"], "--compare-to", kwargs["compare_to"]])
                if tool == "stroke_batch":
                    path = folder / "cli-batch.png"
                    options = ["--auto-review"] if kwargs.get("auto_review") else ["--study", json.dumps(kwargs["study"])]
                    result = run_cli(["stroke-batch", "--binding", bound["binding"], "--target-uuid", kwargs["target_uuid"],
                                      "--strokes", json.dumps(kwargs["strokes"]), *options,
                                      "--out-image", str(path)])
                    return result, path.read_bytes()
                result = execute(RPC_BY_TOOL["krita_" + tool], dict(binding=bound["binding"], **kwargs), 60)
                return (result, base64.b64decode(result.pop("base64"))) if tool in IMAGES else result

            refuse(foreground, "study_canvas", compare_to=ref)
            results.append(exercise(foreground, folder, True))
    assert results[0] == results[-1]
    print("Study views, references and batch feedback OK", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, default=DEV)
    parser.add_argument("--mode", choices=["offscreen", "foreground", "both"], default="both")
    args = parser.parse_args()
    run(args.exe.resolve(), args.mode)
