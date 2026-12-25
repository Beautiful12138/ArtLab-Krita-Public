"""Check compact MCP observations and immutable detail lookups on an offscreen canvas."""
from pathlib import Path
from uuid import uuid4

from artlab.recording.call_log import read_log
from artlab.recording.tile_history import read_history
from artlab.session.config import project_executable
from tests.feedback import size
from tests.study import SIZE
from tests.tile_history import ROOT, pen, session


CROP = dict(x=8, y=12, width=176, height=104)
STRIPES = (26, 52, 78, 104, 130, 156)
SAMPLES = [dict(x=x, y=y) for x in STRIPES for y in (40, 80)]


def scene(k, folder):
    for x in STRIPES:
        layer = f"Ink {x}"
        k.call("layer_create", name=layer, placement="top")
        k.call("stroke", **pen(layer, 10, "#000000", (x, 24), (x, 104)))
    reference = folder / "stripes.png"
    k.call("observe_canvas", out_image=str(reference))
    # Only the upper sample of the first stripe is under opaque white paint.
    k.call("layer_create", name="Cover", placement="top")
    k.call("stroke", **pen("Cover", 18, "#FFFFFF", (26, 20), (26, 52)))
    before = k.call("study_canvas", remember=True, summary_only=True)
    k.call("stroke", **pen("Ink 78", 16, "#000000", (78, 24), (78, 104)))
    return dict(reference_path=str(reference), compare_to=before["reference_id"], crop_rect=CROP)


def pair(k, tool, options, summary, snapshots):
    compact = k.call(tool, **options, summary_only=summary)
    images = k.images
    full = k.call(tool, **options, summary_only=summary, include_details=True)
    assert k.images == images
    if summary:
        assert not images and compact["summary_only"] and full["summary_only"]
    else:
        png, = images
        assert png.startswith(b"\x89PNG\r\n\x1a\n") and compact["panels"] == full["panels"]
    assert full["area"] == compact["area"] == CROP and "detail_id" not in full
    assert size(compact) < size(full)
    print(tool, "summary" if summary else "visual", "UTF-8 JSON bytes", size(full), "->", size(compact),
          "PNG bytes", sum(map(len, images)), flush=True)
    key = compact.pop("detail_id")
    assert key and key not in snapshots
    snapshots[key] = full
    return compact, full


def contribution(compact, full):
    assert full["stack"][full["target_index"]]["uuid"] == full["target_uuid"]
    assert len(full["stack"]) > len(STRIPES) and not full["stack_truncated"]
    assert 0 < full["changed_pixels"] < full["raw_pixels"]
    assert [s["changed"] for s in full["samples"][:2]] == [False, True]
    assert all(len(s["stack"]) == len(full["stack"]) for s in full["samples"])
    expected = full.copy()
    expected["stack_count"] = len(expected.pop("stack"))
    expected["samples"] = [{k: v for k, v in s.items() if k != "stack"} for s in full["samples"]]
    assert compact == expected


def review(compact, full):
    assert compact | {"sections": full["sections"]} == full
    assert full["changed_pixels"] > 0 and full["frame_revision"] > full["reference_revision"]
    for part, original in zip(compact["sections"], full["sections"], strict=True):
        assert part | {"levels": original["levels"]} == original
        for level, source in zip(part["levels"], original["levels"], strict=True):
            for key in ("level", "vs_reference", "vs_before"):
                assert level[key] == source[key]
            for name in ("reference", "before", "current"):
                for key in ("edge_count", "ambiguous", "truncated"):
                    assert level[name][key] == source[name][key]
    many, single = full["sections"]
    assert all(level["current"]["truncated"] and level["vs_before"]["status"] == "ambiguous"
               for level in many["levels"])
    assert all(level["vs_reference"]["width_delta_px"] > 0 for level in single["levels"])


def lookup(k, snapshots):
    state = k.call("doc_info")
    for key, full in snapshots.items():
        assert k.call("feedback_details", detail_id=key) == full
        assert not k.images
    assert k.call("doc_info") == state


def exercise(exe, folder):
    with session(exe, folder) as k:
        sid = k.launch["session_id"]
        k.call("doc_create", **SIZE, fill_color="#FFFFFF")
        log = k.call("call_log", session_id=sid, action="start", mode="full")
        base = scene(k, folder)
        layers = dict(layer_name="Ink 26", crop_rect=CROP, samples=SAMPLES)
        sections = [dict(start=dict(x=a, y=80), end=dict(x=b, y=80), levels=[48, 96, 144, 208])
                    for a, b in ((12, 180), (90, 66))]
        options = dict(base, sections=sections)
        snapshots = {}
        info = k.call("doc_info")
        assert "detail_id" not in k.call("review_canvas", **base)
        analysis = k.call("review_canvas", **options, response_mode="analysis")
        assert "detail_id" not in analysis and analysis["current"]["rgb_mae"] > 0 and k.images
        for summary in (False, True):
            contribution(*pair(k, "layer_contribution", layers, summary, snapshots))
            compact, full = pair(k, "review_canvas", options, summary, snapshots)
            assert full["sections"] == analysis["sections"]
            review(compact, full)
        assert k.call("doc_info") == info

        # Change the sampled layer stack and composite. Stroke feedback has its
        # own section format and must stay complete in the original response.
        stroke = k.call("stroke", **pen("Cover", 12, "#E05030", (26, 32), (26, 96)), feedback=True)
        assert "detail_id" not in stroke and not k.images
        impact = stroke["impact"]
        assert impact["available"] and not impact["hidden_pixels"] and not impact["selection_active"]
        red, green, blue, alpha = impact["target"]["mean_after_rgba"]
        assert red > green > blue and alpha > 0
        for name in ("target", "visible"):
            assert impact[name]["changed_pixels"] > 0 and impact[name]["bounds"] and impact[name]["mean_after_rgba"]
        assert set(impact["sections"]) == {"start", "middle", "end"}
        assert impact["sections"]["middle"]["width_px"] > 0
        assert all(s["selection_alpha"] == 255 for s in impact["sections"].values())
        status = k.call("call_log", session_id=sid, action="status")
        lookup(k, snapshots)
        assert k.call("call_log", session_id=sid, action="status") == status
        stopped = k.call("call_log", session_id=sid, action="stop")
        assert stopped["linked"] and not stopped["observations"]["failures"]
        k.call("doc_close", force=True)
        # No original document, layer, matching size or valid compare_to remains.
        k.call("doc_create", width=64, height=64)
        lookup(k, snapshots)
        k.call("doc_close", force=True)

    rows = read_log(Path(log["path"]), limit=100)["calls"]
    assert all(row["tool"] != "krita_feedback_details" for row in rows)
    for tool, count in (("krita_layer_contribution", 4), ("krita_review_canvas", 6)):
        reads = [row for row in rows if row["tool"] == tool]
        assert len(reads) == count and all("at_step" in row for row in reads)
    with read_history(Path(log["history_path"])) as (db, _, complete):
        methods = [row[0] for row in db.execute("SELECT method FROM event ORDER BY seq")]
        expected = ["layer.create", "input.stroke"] * (len(STRIPES) + 1)
        assert complete and methods == ["document.create", *expected, "input.stroke", "input.stroke"], methods
    print("Restored", len(snapshots), "reports after stroke and document change. History steps", len(methods))


if __name__ == "__main__":
    exe = project_executable(ROOT).resolve(strict=True)
    folder = ROOT / "build/tests" / ("feedback-details-" + uuid4().hex[:10])
    folder.mkdir(parents=True)
    print(exe, folder, flush=True)
    exercise(exe, folder)
