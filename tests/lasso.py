"""Run -m tests.lasso against isolated offscreen and foreground paint documents."""
import argparse
import base64
import io
from pathlib import Path
from uuid import uuid4

from PIL import Image

from artlab.protocol.models import RPC_BY_TOOL
from artlab.recording.tile_history import frames
from artlab.session.foreground import execute
from tests.foreground import ROOT, window
from tests.selection_edges import SIZE, refuse, row
from tests.tile_history import DEV, session


def points(*coords):
    return [dict(x=x, y=y) for x, y in coords]


BOX = points((40, 24), (152, 24), (152, 104), (40, 104))
LOOP = points((32, 64), (32, 8), (160, 8), (160, 64), (160, 120), (32, 120), (32, 64))
SLOT = dict(mask_name="saved-edge")
BLUE = dict(color="#2469AE")


def read(png):
    return Image.open(io.BytesIO(png)).convert("RGBA")


def exercise(call, directory, front=False):
    layer = call("layer_create", name="Ink", placement="top")["layer"]
    address = dict(target_uuid=layer["uuid"]) if front else dict(name="Ink")

    def pixels():
        return read(call("observe_canvas", layer_name="Ink")).tobytes()

    def preview(**kw):
        data = call("selection_preview", **kw)
        return read(data)

    def mask(**kw):
        return preview(view="mask", **kw).getchannel("R").tobytes()

    pristine = pixels()
    refuse(call, "layer_fill", **BLUE, **address)
    refuse(call, "selection_preview")
    refuse(call, "selection_store", action="save", **SLOT, **address)
    b = dict(curve="bezier", points=LOOP, feather=3)
    proposed = mask(**b)
    assert any(0 < x < 255 for x in proposed) and proposed[64*192+96] == 255
    assert not call("selection_info")["active"] and pixels() == pristine
    call("selection_polygon", **b)
    assert mask() == proposed
    assert preview(crop_rect=dict(x=33, y=52, width=100, height=50), max_side=60).size == (60, 30)
    assert mask(points=BOX, curve="freehand") != mask(points=BOX)
    assert mask() == proposed
    assert call("undo")["undone"] == 1 and not call("selection_info")["active"]
    assert call("redo")["redone"] == 1 and mask() == proposed
    print("Preview matches committed curve; visual checks do not enter undo", flush=True)

    call("selection_store", action="save", **SLOT, **address)
    refuse(call, "selection_store", -32602, action="save", **SLOT, **address)
    assert mask() == proposed and pixels() == pristine
    call("selection_clear")
    call("selection_store", action="restore", **SLOT, **address)
    assert mask() == proposed
    call("selection_rectangle", x=40, y=24, width=112, height=80)
    call("selection_adjust", action="grow", radius=5)
    assert row(call) == [255 if 35 <= x < 157 else 0 for x in range(192)]
    call("selection_adjust", action="shrink", radius=7)
    assert row(call) == [255 if 42 <= x < 150 else 0 for x in range(192)]
    previous = mask()
    refuse(call, "selection_adjust", action="shrink", radius=70)
    assert mask() == previous
    call("layer_fill", **BLUE, **address, opacity=.5)
    assert mask() == previous
    half = read(call("observe_canvas", layer_name="Ink"))
    assert half.getpixel((41, 64))[3] == 0 and 126 <= half.getpixel((42, 64))[3] <= 129
    assert call("undo")["undone"] == 1 and pixels() == pristine
    call("layer_fill", **BLUE, **address, points=points((10, 10), (80, 10), (80, 100), (10, 100)))
    assert mask() == previous
    clipped = read(call("observe_canvas", layer_name="Ink"))
    assert [clipped.getpixel((x, 64))[3] for x in (41, 42, 79, 80)] == [0, 255, 255, 0]
    assert call("undo")["undone"] == 1 and pixels() == pristine
    call("selection_clear")
    print("Snapshot, grow/shrink, clipped fill and undo OK", flush=True)
    call("selection_rectangle", x=0, y=0, width=1, height=1)
    grown = call("selection_adjust", action="grow", radius=6)
    assert grown["bounds"] == dict(x=0, y=0, width=7, height=7), grown
    assert preview(crop_rect=dict(x=0, y=0, width=1, height=128), max_side=32).size == (1, 32)
    call("selection_clear")
    call("layer_update", **address, locked=True)
    refuse(call, "layer_fill", points=BOX, **address, **BLUE)
    call("layer_update", **address, locked=False, alpha_locked=True)
    refuse(call, "layer_fill", points=BOX, **address, **BLUE)
    call("layer_update", **address, alpha_locked=False)
    assert pixels() == pristine

    # Empty canvas: no edge evidence, no drift. Painted edge: pull a line
    # four pixels towards the real boundary, outside a two-pixel search.
    near = points((44, 24), (148, 24), (148, 104), (44, 104))
    assert mask(points=near, curve="magnetic") == mask(points=near)
    call("layer_fill", **BLUE, **address, points=BOX)
    assert not call("selection_info")["active"]
    before = pixels()
    assert before != pristine and call("undo")["undone"] == 1 and pixels() == pristine
    assert call("redo")["redone"] == 1 and pixels() == before
    assert mask(points=near, curve="magnetic", snap_radius=2)[64*192+41] == 0
    m = dict(points=near, curve="magnetic", snap_radius=6)
    expected = mask(**m)
    call("selection_polygon", **m)
    assert mask() == expected
    assert [row(call)[x] for x in (39, 40, 151, 152)] == [0, 255, 255, 0]
    candidate = dict(points=LOOP, curve="bezier", mode="subtract")
    change = mask(**candidate)
    assert mask() == expected and change != expected
    call("selection_polygon", **candidate)
    assert mask() == change
    refuse(call, "selection_polygon", -32602, points=points((0, 0), (193, 0), (0, 128)))
    assert mask() == change and pixels() == before
    print("Magnetic range, no-edge fallback and boolean preview OK", flush=True)
    if front:
        assert call("foreground", action="pause")["paused"]
        assert mask() == change and pixels() == before
        refuse(call, "layer_fill", -32004, **BLUE, **address)
        refuse(call, "selection_adjust", -32004, action="grow", radius=1)
        refuse(call, "selection_store", -32004, action="restore", **SLOT, **address)
        assert mask() == change and pixels() == before
        print("Paused canvas remains read-only", flush=True)
    else:
        call("doc_save", path=str(directory / "lasso.kra"), copy_only=True)
    return proposed, change, before


def run(exe, mode):
    directory = ROOT / "build/tests" / ("lasso-" + uuid4().hex[:10])
    directory.mkdir(parents=True)
    print(exe, directory, flush=True)
    if mode != "foreground":
        with session(exe, directory) as k:
            assert k.call("ping")["artlab_capabilities"]["lasso"]
            sid = k.launch["session_id"]
            k.call("doc_create", **SIZE)
            source, = directory.glob("*.artlab")
            k.call("call_log", session_id=sid, action="start", mode="full")

            def off(tool, **kw):
                result = k.call(tool, session_id=sid, **kw)
                return k.images[0] if tool in ("observe_canvas", "selection_preview") else result

            saved, current, painted = exercise(off, directory)
            assert k.call("call_log", session_id=sid, action="stop")["linked"]
            k.call("doc_close", force=True)
            states = list(frames(source))
            methods = [state.metadata["method"] for state in states]
            assert "selection.preview" not in methods
            assert {"selection.store", "layer.fill", "selection.adjust"} <= set(methods)
            log, = directory.glob("*.calls.jsonl")
            assert "base64" not in log.read_text(encoding="utf-8")
            assert any((directory / "observations").rglob("*.png"))
            for options in (dict(path=str(directory / "lasso.kra")), dict(path=str(source), history_step=states[-1].seq)):
                k.call("doc_open", **options)
                assert read(off("observe_canvas", layer_name="Ink")).tobytes() == painted
                assert read(off("selection_preview", view="mask")).getchannel("R").tobytes() == current
                off("selection_store", name="Ink", action="restore", **SLOT)
                assert read(off("selection_preview", view="mask")).getchannel("R").tobytes() == saved
                off("layer_fill", name="Ink", color="#FFCA00")
                assert read(off("observe_canvas", layer_name="Ink")).tobytes() != painted
                k.call("selection_clear")
                mask_bytes = read(off("selection_preview", view="mask", points=LOOP, curve="bezier")).getchannel("R").tobytes()
                batch = k.call("paint_sequence", session_id=sid, operations=[
                    dict(op="create", name="test-fill"),
                    dict(op="polygon", curve="bezier", points=LOOP),
                    dict(op="fill", created="test-fill", **BLUE),
                    dict(op="clear"),
                    dict(op="fill", target_layer="Ink", curve="freehand", points=BOX, **BLUE)])
                assert batch["completed"] == 5 and batch["strokes_completed"] == 0
                assert not off("selection_info")["active"]
                off("selection_alpha", name="test-fill")
                assert read(off("selection_preview", view="mask")).getchannel("R").tobytes() == mask_bytes
                k.call("doc_close", force=True)
            print("KRA and native history restore editable named selection + paint", flush=True)

    if mode != "offscreen":
        with window(exe, directory) as (run_id, proc):
            bound = execute("foreground.control", dict(action="new", run_id=run_id, **SIZE), 60)
            assert bound["pid"] == proc.pid and bound["run_id"] == run_id

            def front(tool, **kw):
                result = execute(RPC_BY_TOOL["krita_" + tool], dict(binding=bound["binding"], **kw), 60)
                return base64.b64decode(result["base64"]) if tool in ("observe_canvas", "selection_preview") else result

            exercise(front, directory, True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, default=DEV)
    parser.add_argument("--mode", choices=("foreground", "offscreen", "both"), default="both")
    args = parser.parse_args()
    run(args.exe.resolve(), args.mode)
