"""Exercise full MCP recording and offline editing, in a disposable private Krita."""

from hashlib import sha256
import json
import os
from pathlib import Path
from shutil import move
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

from artlab.adapters.cli import run
from tests.portable_client import mcp

ROOT = Path(__file__).resolve().parents[1]


def exercise(work):
    exe = ROOT / "runtime" / json.loads((ROOT / "runtime/active.json").read_text())["name"] / "bin/krita.exe"
    print("Krita", exe, flush=True)
    command = [sys.executable, "-B", str(ROOT / "tools/studio.py"), "mcp"]
    history = work / "history"
    history.mkdir()
    opts = dict(cwd=ROOT, env=dict(os.environ, ARTLAB_TILE_HISTORY_DIR=str(history)))
    sid = "full-" + uuid4().hex[:10]
    area = dict(x=26, y=34, width=80, height=60)
    expected = []
    with mcp(command, work, opts) as call:
        def tool(name, /, **options):
            return call(name, session_id=sid, **options)

        def capture(name, /, **options):
            result = tool(name, **options)
            assert call.png, name
            expected.append(sha256(call.png).hexdigest())
            return result

        proc = tool("launch", exe=str(exe), profile=str(work / "profile"), show_preview=False)
        assert proc["launched"] and proc["qpa_platform"] == "offscreen"
        try:
            tool("doc_create", width=180, height=140, fill_color="#FFFFFF")
            log = tool("call_log", action="start", mode="full")
            path = Path(log["path"])
            assert log["mode"] == "full" and path.parent == history
            layer = "眼尾 · 睫毛"
            tool("layer_create", name=layer, placement="top")
            stroke = dict(preset_name="b) Basic-5 Size", size=7, color="#006161",
                          points=[dict(x=36+i, y=55, pressure=(i+1)/40) for i in range(40)])
            capture("stroke_batch", strokes=[stroke, stroke], target_layer=layer, study=dict(crop_rect=area))
            capture("study_canvas", crop_rect=area, views=[{"mirror": True}, {"mode": "color"}])
            proof = dict(**stroke, target_layer=layer, crop_rect=area, variants=[{"size": 18, "color": "#EC8641"}])
            capture("brush_preview", **proof)
            note = tool("call_log", action="note", kind="feedback", text="眼尾收细，保留遮挡。", call=4)
            assert note["step"] == 3, note
            capture("observe_canvas", crop_rect=area, show_grid=True)
            capture("observe_canvas", crop_rect=area, show_grid=True)
            tool("study_canvas", response_mode="summary")
            assert call.png is None
            reference = work / "reference.png"
            tool("export", path=str(reference))
            capture("review_canvas", reference_path=str(reference), panels=["current", "reference"])
            capture("paint_sequence", operations=[dict(op="review", study=dict(crop_rect=area))])
            capture("layer_filter_preview", name=layer, scope="layer", effect="gaussian_blur", radius=2)
            tool("layer_create", name="Top", placement="top")
            capture("review_canvas", reference_path=str(reference), layer_views=[dict(layers=[layer, "Top"])])
            tool("stroke_batch", strokes=[stroke | dict(color="#800080")], target_layer="Top")
            tool("selection_rectangle", x=0, y=0, width=180, height=140)
            mask = tool("layer_mask", name="Top", action="create", mask_name="Veil")
            tool("selection_clear")
            capture("layer_mask", name="Top", mask_uuid=mask["mask_uuid"], action="observe")
            status = tool("call_log", action="status")
            assert status["observations"]["images"] == len(expected) and not status["observations"]["failures"], status
            assert len(list(Path(log["observations"]["directory"]).rglob("*.png"))) == len(set(expected))
            tool("doc_close", force=True)
            assert tool("call_log", action="status") == {"enabled": False}
        finally:
            tool("shutdown", force=True)
    assert not any(k in path.read_text(encoding="utf-8") for k in ("base64", "iVBOR", sid, str(work), "眼尾"))
    # A different process can work with a moved history and no connection or chat.
    moved = work / "portable"
    move(history, moved)
    dest = work / "materials"
    report = run(["archive", "materials", str(moved), str(dest), "--with-replay"])
    manifest = json.loads((dest / "manifest.json").read_text(encoding="utf-8"))
    clip = manifest["histories"][0]["video"]
    assert (dest / clip["clip"]).is_file() and clip["verified"]
    visible = [s for s in manifest["steps"] if "last_frame" in s]
    assert visible[-1]["last_frame"] == clip["frames"]-1
    assert visible[0]["first_frame"] == 0
    assert all(b["first_frame"] == a["last_frame"]+1 for a, b in zip(visible, visible[1:]))
    assert all(s["first_frame"] <= s["completion_frame"] <= s["last_frame"] for s in visible)
    assert manifest["notes"][0]["step"] == 3
    images = [r for r in manifest["calls"] if "image" in r]
    assert [sha256((dest / r["image"]).read_bytes()).hexdigest() for r in images] == expected
    assert len(images[1]["details"]["image"]["panels"]) == 2
    assert images[2]["details"]["proof"]["variants"] == proof["variants"]
    assert images[2]["details"]["proof"]["points"] == stroke["points"]
    assert len(images[2]["details"]["image"]["panels"]) == 2
    assert images[-3]["details"]["proof"]["effect"] == "gaussian_blur"
    assert len(images[-2]["details"]["request"]["layer_views"][0]["layer_keys"]) == 2
    assert images[-2]["at_step"] == 4 and images[-2]["display_step"] < 4
    assert "completion_frame" not in images[-2]
    assert images[-1]["mask_observation"]
    assert (dest / "index.html").is_file() and report["notes"] == 1
    stats = run(["archive", "statistics", str(moved)])["statistics"]
    assert stats["images"] == {"available": len(expected), "summary": 1}, stats
    assert stats["layer_switches"] == 1 and stats["experiments"] == 2, stats
    print("Verified", stats, clip, flush=True)


if __name__ == "__main__":
    with TemporaryDirectory(dir=ROOT / "build", prefix="full-archive-") as folder:
        exercise(Path(folder))
