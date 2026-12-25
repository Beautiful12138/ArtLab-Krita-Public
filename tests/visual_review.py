"""Exercise live visual review in a private offscreen session with -m tests.visual_review."""

import base64
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from PIL import Image, ImageChops

from artlab.painting.tools import PaintingTools
from artlab.recording.tile_history import read_history
from artlab.session.config import Config, project_executable
from tests.study import box, decode, panels
from tests.tile_history import ROOT, session


SIZE = dict(width=192, height=128)
CROP = dict(x=32, y=24, width=120, height=72)
STROKES = [dict(preset_name="b) Basic-5 Size", size=16, color=color,
                points=[dict(x=x, y=56), dict(x=x + 16, y=56)])
           for x, color in [(56, "#E05030"), (116, "#0078FF")]]


def check_feedback(canvas, before, current, folder):
    png = base64.b64decode(canvas["base64"], validate=True)
    (folder / "batch.png").write_bytes(png)
    assert [p["source"] for p in canvas["panels"]] == ["current", "before", "current", "difference"]
    overview, old, new, change = panels(canvas, png)
    assert overview == current
    delta = ImageChops.difference(before, current).convert("RGB")
    bounds = delta.getbbox()
    assert bounds and box(canvas["changed_bounds"]) == bounds
    red, green, blue = delta.split()
    unchanged = ImageChops.lighter(red, ImageChops.lighter(green, blue)).histogram()[0]
    assert canvas["changed_pixels"] == delta.width * delta.height - unchanged
    focused = [box(p["area"]) for p in canvas["panels"][1:]]
    x, y, right, bottom = bounds
    assert focused == [(x - 24, y - 24, right + 24, bottom + 24)] * 3
    for view, source in ((old, before), (new, current), (change, delta.convert("RGBA"))):
        crop = source.crop(focused[0])
        assert view.size == (2 * crop.width, 2 * crop.height)
        assert view.tobytes() == crop.resize(view.size, Image.Resampling.NEAREST).tobytes()


def exercise(tools, session_id, folder):
    def call(tool, **options):
        return tools.call("krita_" + tool, dict(session_id=session_id, **options))

    def projection():
        return decode(base64.b64decode(call("observe_canvas")["base64"], validate=True))

    doc = call("doc_create", **SIZE, fill_color="#FFFFFF")["document"]
    assert doc["history"]["enabled"]
    archive = Path(doc["history"]["path"])
    assert archive.parent.resolve() == folder.resolve()
    call("layer_create", name="Ink", placement="top")

    # Save the desired mark, then undo it. Redrawing it while adding a stray
    # mark elsewhere must expose both a local improvement and a regression.
    call("stroke_batch", target_layer="Ink", strokes=STROKES[:1])
    reference = folder / "reference.png"
    saved = call("observe_canvas", out_image=str(reference))
    assert Path(saved["path"]) == reference and "base64" not in saved and "mimeType" not in saved
    original = reference.read_bytes()
    target = decode(original)
    assert target.size == (SIZE["width"], SIZE["height"]) and target == projection()
    undo = call("undo")
    assert undo["undone"] == 1
    before = projection()
    assert before != target
    ref = call("study_canvas", remember=True, summary_only=True)
    assert ref["summary_only"] and ref["reference_id"] and "base64" not in ref and "panels" not in ref
    empty = call("study_canvas", compare_to=ref["reference_id"], summary_only=True)
    assert empty["changed_pixels"] == 0 and empty["changed_bounds"] is None

    result = call("stroke_batch", target_layer="Ink", strokes=STROKES, auto_review=True)
    assert result["ok"] and result["completed"] == 2
    canvas = result["canvas"]
    assert ref["frame_revision"] == canvas["reference_revision"] < canvas["frame_revision"]
    current = projection()
    check_feedback(canvas, before, current, folder)

    info = call("doc_info")
    options = dict(reference_path=str(reference), crop_rect=CROP)
    names = ["reference", "previous", "current", "difference"]
    report = call("review_canvas", **options, compare_to=ref["reference_id"], panels=names)
    assert report["area"] == CROP and [p["source"] for p in report["panels"]] == names
    for key in ("frame_revision", "reference_revision", "changed_bounds", "changed_pixels"):
        assert report[key] == canvas[key], key
    board = base64.b64decode(report["base64"], validate=True)
    (folder / "review.png").write_bytes(board)
    baseline, previous, now, difference = panels(report, board)
    assert baseline == target.crop(box(CROP))
    assert previous == before.crop(box(CROP)) and now == current.crop(box(CROP))
    assert difference == ImageChops.difference(baseline, now).convert("RGB").convert("RGBA")
    assert report["improved"][0]["area"]["x"] < 92 <= report["regressed"][0]["area"]["x"]
    assert report["current"]["rgb_mae"] > 0 and report["previous"]["rgb_mae"] > 0

    values = ["reference_squint", "previous_squint", "current_squint"]
    soft = call("review_canvas", **options, compare_to=ref["reference_id"], panels=values)
    assert [p["source"] for p in soft["panels"]] == values
    assert all(p["area"] == CROP for p in soft["panels"])
    for key in ("current", "previous", "reference", "frame_revision", "reference_revision"):
        assert soft[key] == report[key], key
    for frame in panels(soft, base64.b64decode(soft["base64"], validate=True)):
        red, green, blue, alpha = frame.split()
        assert red == green == blue and alpha.getextrema() == (255, 255)

    summary = call("review_canvas", **options, compare_to=canvas["compare_to"], summary_only=True)
    assert summary["summary_only"] and not summary.get("panels")
    assert not {"base64", "mimeType", "path"} & summary.keys()
    for key in ("current", "previous", "reference", "hotspots", "improved", "regressed"):
        assert summary[key] == report[key], key
    assert call("doc_info") == info and projection() == current and reference.read_bytes() == original
    call("doc_close", force=True)
    # Closing drains the native writer. Neither inspection nor the implicit
    # before/after snapshots should appear in the persisted event stream.
    with read_history(archive) as (db, _, complete):
        methods = [row[0] for row in db.execute("SELECT method FROM event ORDER BY seq")]
        assert complete and methods == ["document.create", "layer.create", "input.stroke",
                                        "history.undo", "input.stroke", "input.stroke"], methods
    print("Visual review OK", canvas["changed_bounds"], len(methods), "history events", flush=True)


if __name__ == "__main__":
    exe = project_executable(ROOT).resolve(strict=True)
    folder = ROOT / "build/tests" / ("visual-review-" + uuid4().hex[:10])
    folder.mkdir(parents=True)
    print(exe, folder, flush=True)
    with session(exe, folder) as k:
        config = Config.load(k.instance, endpoint="pipe://krita-agent-" + k.instance)
        with closing(PaintingTools(config)) as tools:
            exercise(tools, k.launch["session_id"], folder)
