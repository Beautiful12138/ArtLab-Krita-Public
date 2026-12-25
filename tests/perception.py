"""P0 observation checks on disposable offscreen and foreground documents."""
import argparse
import base64
import json
from pathlib import Path
import time
from uuid import uuid4

from artlab.adapters.cli import run as cli
from artlab.protocol.messages import RpcError
from artlab.protocol.models import RPC_BY_TOOL
from artlab.recording.tile_history import frames
from artlab.session.foreground import execute
from tests.foreground import ROOT, window
from tests.selection_edges import refuse
from tests.study import FULL, SIZE, STROKES, decode, panels
from tests.tile_history import DEV, session


REGIONS = [dict(x=10, y=20, width=70, height=40), dict(x=96, y=67, width=80, height=40)]
POINTS = [dict(x=x, y=40) for x in (32, 56)]
MARK = STROKES[0] | dict(feedback=True)
HIDDEN = MARK | dict(size=6, color="#123456", points=[dict(x=x, y=40) for x in (26, 38)])


def exercise(call, folder, front=False):
    group = call("layer_create", name="Group", layer_type="group", placement="top")["layer"]
    container = dict(target_uuid=group["uuid"]) if front else dict(name="Group")
    reference = dict(reference_uuid=group["uuid"]) if front else dict(reference_layer="Group")
    layer = call("layer_create", name="Ink", placement="inside", **reference)["layer"]
    parent = dict(target_uuid=layer["uuid"]) if front else dict(name="Ink")
    target = parent if front else dict(target_layer="Ink")
    state = call("doc_info")
    blank, png = call("focus_canvas", action="set", regions=REGIONS)
    base, left, right = panels(blank, png)
    key = blank["focus_id"]
    refuse(call, "focus_canvas", -32602, action="set", regions=[dict(FULL, x=1)])
    refuse(call, "stroke_batch", **target, strokes=[MARK], focus_id=uuid4().hex)
    assert call("doc_info") == state
    result, png = call("stroke_batch", **target, strokes=[MARK], focus_id=key)
    feedback = result["canvas"]
    impact = result["impacts"][0]["impact"]
    assert impact["available"] and not impact["hidden_pixels"] and not impact["selection_active"], impact
    assert 13 <= impact["sections"]["middle"]["width_px"] <= 19, impact
    assert impact["target"]["changed_pixels"] == impact["visible"]["changed_pixels"], impact
    assert impact["target"]["mean_after_rgba"][:3] == [224, 80, 48], impact
    changed, other = feedback["regions"]
    assert changed["changed_pixels"] == impact["target"]["changed_pixels"] > 0
    assert changed["changed_bounds"] == impact["target"]["bounds"]
    assert not other["changed_pixels"] and not other["changed_bounds"]
    assert feedback["reference_revision"] == blank["frame_revision"] < feedback["frame_revision"]
    whole, before, after, _, before2, after2, _ = panels(feedback, png)
    assert base != whole and before == left != after and before2 == after2 == right
    assert call("focus_canvas", action="look", focus_id=key, summary_only=True)["regions"] == feedback["regions"]
    current = call("focus_canvas", action="rebase", focus_id=key, summary_only=True)
    assert current["focus_id"] != key and current["regions"] == feedback["regions"]
    refuse(call, "focus_canvas", action="look", focus_id=key)
    key = current["focus_id"]
    assert not call("focus_canvas", action="look", focus_id=key, summary_only=True)["regions"][0]["changed_pixels"]
    if not front:
        dot = dict(MARK, points=[dict(x=120, y=85)], size=5)
        measured = call("stroke", **target, **dot)["impact"]
        assert measured["target"]["changed_pixels"] > 0
        assert measured["sections"]["middle"]["width_px"] is None
        call("undo")
        assert "impact" not in call("stroke", **target, **(dot | {"feedback": False}), dispatch_mode="engine_stroke")
        call("undo")
        reference = folder / "before.png"
        whole.save(reference)
        out = call("paint_sequence", operations=[dict(op="paint", **target, strokes=[STROKES[1] | dict(feedback=True)])])
        assert out["impacts"][0]["operation_index"] == 0 and out["impacts"][0]["impact"]["available"]
        review = call("review_canvas", reference_path=str(reference), summary_only=True, sections=[
            dict(start=dict(x=130, y=65), end=dict(x=131, y=110), channel="red", levels=[190])])
        section = review["sections"][0]["levels"][0]
        assert not section["reference"]["edge_count"] and section["current"]["edge_count"] == 2, section
        assert call("undo")["undone"] == 1
    cover = call("layer_create", name="Cover", placement="top")["layer"]
    address = dict(target_uuid=cover["uuid"]) if front else dict(name="Cover")
    call("layer_fill", **address, color="#224488",
         points=[dict(x=x, y=y) for x, y in ((10, 20), (46, 20), (46, 60), (10, 60))])
    params = dict(layer_name="Ink", crop_rect=REGIONS[0], samples=POINTS)
    state = call("doc_info")
    refuse(call, "layer_contribution", layer_name="Group", crop_rect=REGIONS[0])
    refuse(call, "layer_contribution", -32602, layer_name="Ink", crop_rect=dict(FULL, x=1))
    result, png = call("layer_contribution", **params)
    merged, projected, without, difference = panels(result, png)
    assert projected.getpixel((22, 20)) == after.getpixel((22, 20)) and merged != projected and without != left
    assert [s["changed"] for s in result["samples"]] == [False, True], result
    assert result["stack"][result["target_index"]]["name"] == "Ink"
    assert result["raw_pixels"] == result["projected_pixels"] == changed["changed_pixels"]
    assert 0 < result["changed_pixels"] < result["raw_pixels"]
    assert difference.getpixel((22, 20))[0] == 0 < difference.getpixel((46, 20))[0]
    assert call("doc_info") == state
    (folder / ("front.png" if front else "offscreen.png")).write_bytes(png)
    hidden = call("stroke", **target, **HIDDEN, dispatch_mode="engine_stroke")["impact"]
    assert hidden["target"]["changed_pixels"] == hidden["hidden_pixels"] > 0 and not hidden["visible"]["changed_pixels"], hidden
    call("undo")
    assert panels(*call("layer_contribution", **params))[1] == projected
    call("layer_update", **address, opacity=.5)
    partial = call("layer_contribution", **params, summary_only=True)
    assert all(s["changed"] for s in partial["samples"])
    _, _, excluded, _ = panels(*call("layer_contribution", **params))
    call("layer_update", **container, visible=False)
    query = call("layer_contribution", **params, summary_only=True)
    assert not query["changed_pixels"] and query["projected_pixels"] == partial["projected_pixels"]
    assert decode(call("observe_canvas")[1]).crop((10, 20, 80, 60)) == excluded
    call("layer_update", **container, visible=True)
    call("selection_rectangle", x=45, y=20, width=30, height=40)
    selection = call("layer_contribution", **params, summary_only=True)
    assert [s["selection_alpha"] for s in selection["samples"]] == [0, 255]
    assert selection["changed_pixels"] == partial["changed_pixels"]
    clipped = call("stroke", **target, **HIDDEN, dispatch_mode="engine_stroke")["impact"]
    assert clipped["selection_active"] and not clipped["target"]["changed_pixels"]
    mask = call("layer_mask", action="create", mask_name="Window", **parent)
    assert mask["mask_uuid"]
    sample = call("layer_contribution", **params, summary_only=True)
    assert [s["mask_alpha"] for s in sample["samples"]] == [[0], [255]], sample
    assert [s["projected_alpha"] for s in sample["samples"]] == [0, 255]
    assert 0 < sample["projected_pixels"] < sample["raw_pixels"]
    if not front:
        call("selection_rectangle", x=45, y=20, width=30, height=40)
        call("selection_feather", radius=5)
        call("layer_mask", action="replace", mask_uuid=mask["mask_uuid"], **parent)
        check = call("layer_contribution", **(params | dict(samples=[dict(x=45, y=40)])), summary_only=True)
        soft = check["samples"][0]
        assert soft["raw_alpha"] == 255 and 0 < soft["mask_alpha"][0] < 255
        assert abs(soft["projected_alpha"] - soft["mask_alpha"][0]) <= 1
        call("layer_update", **parent, visible=False)
        hidden_layer = call("layer_contribution", **params, summary_only=True)
        assert hidden_layer["projected_pixels"] > 0 and not hidden_layer["changed_pixels"]
        assert not hidden_layer["effective_visible"]
    if front:
        variants = dict(crop_rect=REGIONS[0], views=[
            {}, {"overrides": [{"layer_name": "Cover", "visible": False}]},
            {"overrides": [{"layer_name": "Group", "opacity": .25, "blend_mode": "multiply"}]}])
        expected = panels(*call("study_canvas", **variants))
        assert expected[0] != expected[1] and expected[0] != expected[2]
        assert call("foreground", action="pause")["paused"]
        refuse(call, "stroke", -32004, **target, **HIDDEN, dispatch_mode="engine_stroke")
        paused = call("doc_info")
        assert panels(*call("study_canvas", **variants)) == expected
        refuse(call, "study_canvas", views=[{"overrides": [{"layer_name": "Window", "opacity": 0}]}])
        assert call("doc_info") == paused
        assert call("layer_contribution", **params, summary_only=True) == sample
    assert call("focus_canvas", action="look", focus_id=key, summary_only=True)["regions"][0]["changed_pixels"]
    assert call("focus_canvas", action="clear", focus_id=key)["cleared"]
    refuse(call, "focus_canvas", action="look", focus_id=key)
    print("Foreground" if front else "Offscreen", "verified", impact["target"], flush=True)


def run(exe, mode):
    folder = ROOT / "build/tests" / ("perception-" + uuid4().hex[:10])
    folder.mkdir(parents=True)
    print(exe, folder, flush=True)
    if mode != "foreground":
        with session(exe, folder) as k:
            sid = k.launch["session_id"]
            k.call("doc_create", **SIZE)
            log = k.call("call_log", session_id=sid, action="start", mode="full")

            def off(tool, **options):
                if tool == "layer_contribution":
                    options["include_details"] = True
                result = k.call(tool, session_id=sid, **options)
                return (result, k.images[0]) if k.images else result

            try:
                exercise(off, folder)
            except Exception:
                k.call("doc_close", force=True)
                raise
            old = off("focus_canvas", action="set", regions=REGIONS, summary_only=True)["focus_id"]
            stopped = off("call_log", action="stop")
            assert stopped["linked"] and not stopped.get("observations", {}).get("failures"), stopped
            saved = folder / "feedback.kra"
            off("doc_save", path=str(saved), copy_only=True)
            frozen = decode(off("observe_canvas")[1])
            proof = off("layer_contribution", layer_name="Ink", crop_rect=REGIONS[0], summary_only=True)
            k.call("doc_close", force=True)
            states = list(frames(Path(log["history_path"])))
            methods = [s.metadata["method"] for s in states]
            assert "canvas.focus" not in methods and "canvas.contribution" not in methods
            assert "input.stroke" in methods
            assert "base64" not in Path(log["path"]).read_text(encoding="utf-8")
            for doc in (dict(path=str(saved)), dict(path=log["history_path"], history_step=states[-1].seq)):
                off("doc_open", **doc)
                assert decode(off("observe_canvas")[1]) == frozen
                restored = off("layer_contribution", layer_name="Ink", crop_rect=REGIONS[0], summary_only=True)
                for field in ("raw_pixels", "projected_pixels", "changed_pixels", "effective_visible"):
                    assert restored[field] == proof[field], (field, restored[field], proof[field])
                k.call("doc_close", force=True)
            k.call("doc_create", width=2100, height=2100)
            refuse(off, "focus_canvas", action="look", focus_id=old)
            off("layer_create", name="Blank", placement="top")
            before = off("doc_info")
            refuse(off, "stroke", -32602, target_layer="Blank",
                   **dict(MARK, points=[dict(x=5, y=5), dict(x=2095, y=2095)]))
            assert off("doc_info") == before
            k.call("doc_close", force=True)
    if mode != "offscreen":
        with window(exe, folder) as (run_id, proc):
            bound = execute("foreground.control", dict(action="new", run_id=run_id, **SIZE), 60)
            assert bound["pid"] == proc.pid
            old = execute("canvas.focus", dict(binding=bound["binding"], action="set", regions=REGIONS), 60)
            execute("foreground.control", dict(action="detach", binding=bound["binding"]), 60)
            time.sleep(.4)
            bound = execute("foreground.control", dict(action="attach", run_id=run_id, view_id=bound["view_id"]), 60)

            def front(tool, **options):
                if tool == "stroke_batch":
                    path = folder / "batch.png"
                    result = cli(["stroke-batch", "--binding", bound["binding"], "--target-uuid", options["target_uuid"],
                                  "--strokes", json.dumps(options["strokes"]), "--focus-id", options["focus_id"],
                                  "--out-image", str(path)])
                    return result, path.read_bytes()
                # A thumbnail refresh can temporarily make the foreground busy
                # after handoff. Only poll a rejected read, never resubmit ink.
                deadline = time.monotonic() + 3
                while True:
                    try:
                        result = execute(RPC_BY_TOOL["krita_" + tool], dict(binding=bound["binding"], **options), 60)
                        break
                    except RpcError as error:
                        if (tool not in ("focus_canvas", "layer_contribution", "observe_canvas", "study_canvas", "doc_info")
                                or error.code != -32004 or str(error) != "Canvas is busy" or time.monotonic() >= deadline):
                            raise
                        time.sleep(.05)
                return (result, base64.b64decode(result.pop("base64"))) if "base64" in result else result

            refuse(front, "focus_canvas", action="look", focus_id=old["focus_id"])
            exercise(front, folder, True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, default=DEV)
    parser.add_argument("--mode", choices=("foreground", "offscreen", "both"), default="both")
    args = parser.parse_args()
    run(args.exe.resolve(), args.mode)
