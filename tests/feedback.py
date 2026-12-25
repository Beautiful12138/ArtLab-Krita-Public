"""Check the distributed Skill example, MCP feedback and history in one disposable session."""
import json
from pathlib import Path
import re
from uuid import uuid4

from artlab.recording.call_log import read_log
from artlab.recording.tile_history import read_history
from artlab.session.config import project_executable
from tests.study import SIZE, decode, panels
from tests.tile_history import ROOT, session


def size(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())


def exercise(exe, folder):
    skill = ROOT / ".agents/skills/artlab-paint/references/batch.md"
    operations = json.loads(re.search(r"```json\n(.*?)```", skill.read_text(encoding="utf-8"), re.S)[1])
    with session(exe, folder) as k:
        sid = k.launch["session_id"]
        k.call("doc_create", **SIZE, fill_color="#FFFFFF")
        log = k.call("call_log", session_id=sid, action="start")
        start = k.call("study_canvas", remember=True, response_mode="summary")
        assert not k.images and start["summary_only"] and "panels" not in start
        options = dict(session_id=sid, operations=operations + [dict(op="create", name="Not queued")])
        done = k.call("paint_sequence", **options)
        canvas = done["canvas"]
        assert done["completed"] == 4 and done["strokes_completed"] == 1 and done["remaining"] == 1
        assert done["reviewed"] and not done["selection_active"] and done["next_index"] == len(operations)
        assert "area" not in canvas["panels"][0] and "scale_x" not in canvas["panels"][0]
        assert canvas["panels"][1]["area"] == operations[-1]["study"]["views"][1]["crop_rect"]
        canvas_png, = k.images
        (folder / "sequence.png").write_bytes(canvas_png)
        whole, detail = panels(canvas, canvas_png)
        assert detail.size == (120, 112)
        assert whole.getpixel((96, 64)) != whole.getpixel((8, 64)) == whole.getpixel((184, 64))
        assert not k.call("selection_info")["active"]
        assert done["created"]["Ink"] in {v["uuid"] for v in k.call("layer_list")["layers"]}
        sample = folder / "sample.png"
        k.call("observe_canvas", out_image=str(sample))
        original = sample.read_bytes()
        assert decode(original) == whole

        # The second batch changes the picture. Its summary must still carry
        # the exact change bounds and the ID used for the pre-stroke snapshot.
        stroke = dict(target_layer="Ink", strokes=[dict(size=10, color="#a2391e", preset_name="b) Basic-5 Size",
                                                       points=[dict(x=32, y=18), dict(x=150, y=18)])])
        batch = k.call("stroke_batch", **stroke, auto_review=True, response_mode="summary")
        assert not k.images and batch["completed"] == 1 and batch["canvas"]["changed_pixels"] > 0
        assert batch["canvas"]["compare_to"] and "panels" not in batch["canvas"]
        info = k.call("doc_info")
        opts = dict(reference_path=str(sample), compare_to=start["reference_id"])
        visual = k.call("review_canvas", **opts)
        picture, = k.images
        (folder / "review.png").write_bytes(picture)
        names = [v["source"] for v in visual["panels"]]
        assert names == ["reference", "previous", "current"]
        assert "current" not in visual and "hotspots" not in visual
        full = k.call("review_canvas", **opts, panels=names, response_mode="analysis")
        assert k.images == [picture] and full["current"]["rgb_mae"] > 0 and full["hotspots"]
        assert size(visual) < size(full)
        summary = k.call("review_canvas", **opts, response_mode="summary")
        assert not k.images and summary["summary_only"]
        for key in ("current", "previous", "reference", "regressed", "improved", "hotspots"):
            assert summary[key] == full[key]
        for key in ("frame_revision", "document_generation", "reference_revision", "area", "changed_bounds"):
            assert summary[key] == visual[key] == full[key]
        joint = k.call("review_canvas", **opts, layer_views=[dict(layers=["Ink"])] * 4)
        assert len(joint["panels"]) == 6 and joint["panels"][-1]["layers"] == ["Ink"]
        # Even with no returned image, the review is a hard stop.
        stopped = k.call("paint_sequence", session_id=sid, response_mode="summary",
                         operations=[dict(op="review", study=dict(compare_to=start["reference_id"])),
                                     dict(op="create", name="Not queued")])
        assert not k.images and stopped["reviewed"] and stopped["remaining"] == 1 and stopped["completed"] == 0
        assert stopped["canvas"]["changed_bounds"] == full["changed_bounds"]
        assert k.call("doc_info") == info and sample.read_bytes() == original
        assert k.call("call_log", session_id=sid, action="stop")["linked"]
        rows = read_log(Path(log["path"]), limit=100)["calls"]
        seq = next(row for row in rows if row["tool"] == "krita_paint_sequence")
        assert seq["response_mode"] == "visual" and (seq["first_step"], seq["last_step"]) == (1, 4)
        assert not any(s in str(rows) for s in ("base64", "iVBOR", "Not queued", "points"))

        for i in range(10):
            added = k.call("layer_create", name=f"Layer {i}", placement="top")
            assert "layers" not in added and added["layer"]["uuid"]
        full_edit = k.call("layer_update", name="Ink", opacity=.7, include_layers=True)
        edit = k.call("layer_update", name="Ink", opacity=.8)
        assert edit["layer_count"] == len(full_edit["layers"]) == len(k.call("layer_list")["layers"])
        assert "layers" not in edit and edit["layer"]["uuid"] == done["created"]["Ink"]
        assert size(edit) < size(full_edit)
        k.call("doc_close", force=True)
    with read_history(Path(log["history_path"])) as (db, _, complete):
        methods = [r[0] for r in db.execute("SELECT method FROM event ORDER BY seq")]
        assert complete and methods == ["document.create", "layer.create", "selection.polygon", "input.stroke",
                                        "selection.clear", "input.stroke"] + ["layer.create"]*10 + ["layer.update"]*2
    print("UTF-8 JSON bytes, equal panels", size(full), "->", size(visual), "PNG bytes", len(picture))
    print("Layer edits", edit["layer_count"], "layers", size(full_edit), "->", size(edit), "history", len(methods))


if __name__ == "__main__":
    exe = project_executable(ROOT).resolve(strict=True)
    folder = ROOT / "build/tests" / ("feedback-" + uuid4().hex[:10])
    folder.mkdir(parents=True)
    print(exe, folder, flush=True)
    exercise(exe, folder)
