"""Disposable transparency-mask brush and readback checks, via MCP and foreground."""
import argparse
import base64
from pathlib import Path
from uuid import uuid4

from PIL import ImageChops

from artlab.protocol.models import RPC_BY_TOOL
from artlab.recording.tile_history import frames
from artlab.session.foreground import execute
from tests.foreground import window
from tests.history_masks import assert_alpha
from tests.selection_edges import ROW, SIZE, refuse
from tests.study import decode
from tests.tile_history import DEV, ROOT, compare, session


def exercise(call, folder, foreground):
    layer = call("layer_create", name="Ink", placement="top")["layer"]
    parent = dict(target_uuid=layer["uuid"]) if foreground else dict(name="Ink")
    target = parent if foreground else dict(target_layer="Ink")
    call("stroke", **target, dispatch_mode="engine_stroke", preset_name="b) Basic-1",
         size=40, color="#38579A", points=[ROW[6], ROW[-7]])
    original = decode(call("observe_canvas", layer_name="Ink"))
    call("selection_rectangle", x=0, y=0, **SIZE)
    key = call("layer_mask", **parent, action="create", mask_name="Veil")["mask_uuid"]
    call("selection_clear")
    mask = dict(parent, mask_uuid=key)
    line = dict(action="paint", value=0, size=24, points=[ROW[16], ROW[172]])

    def inspect(**opts):
        result = decode(call("layer_mask", **mask, action="observe", **opts))
        assert result.getchannel("R") == result.getchannel("G") == result.getchannel("B")
        assert result.getchannel("A").getextrema() == (255, 255)
        return result.getchannel("R")

    white = inspect()
    assert white.getextrema() == (255, 255)
    assert inspect(max_side=48).size == (48, 32)
    refuse(call, "layer_mask", **parent, mask_uuid=layer["uuid"], **line)
    call("layer_mask", **mask, **line)
    black = inspect()
    assert black.getpixel((96, 64)) == 0 and black.getpixel((96, 110)) == 255
    assert decode(call("observe_canvas", layer_name="Ink")).getpixel((96, 64))[3] == 0
    assert call("undo")["undone"] == 1 and inspect() == white
    assert call("redo")["redone"] == 1 and inspect() == black
    call("layer_mask", **mask, **dict(line, value=255, points=[ROW[50]], size=19))
    assert inspect().getpixel((50, 64)) == 255
    call("selection_rectangle", x=80, y=48, width=48, height=32)
    call("layer_mask", **mask, **dict(line, value=128, preset_name="b) Basic-5 Size"))
    mid = inspect()
    assert inspect(crop_rect=dict(x=64, y=47, width=73, height=34)) == mid.crop((64, 47, 137, 81))
    samples = [mid.getpixel((x, 64)) for x in (24, 50, 96, 148)]
    assert samples == [0, 255, 128, 0], samples
    assert call("selection_info", samples=[ROW[50], ROW[96]])["values"] == [0, 255]
    call("selection_clear")
    masked = decode(call("observe_canvas", layer_name="Ink"))
    composite = decode(call("observe_canvas"))
    assert abs(masked.getpixel((96, 64))[3] - 128) <= 1
    path = folder / "mask.kra"
    call("doc_save", path=str(path), copy_only=True)
    call("layer_update", **parent, locked=True)
    assert inspect() == mid
    refuse(call, "layer_mask", **mask, **line)
    call("layer_update", **parent, locked=False)
    if foreground:
        assert call("foreground", action="pause")["paused"]
        refuse(call, "layer_mask", -32004, **mask, **line)
        assert inspect() == mid
        return

    archive, = folder.glob("*.artlab")
    call("doc_close", force=True)
    states = list(frames(archive))
    assert len(states) == 15, [s.metadata["method"] for s in states]
    assert states[2].tiles == states[12].tiles
    compare(states[12], path)
    for step, expected in [(6, black), (7, white), (8, black), (12, mid)]:
        assert_alpha(states[step], "Veil", [expected.getpixel((p["x"], p["y"])) for p in ROW])
    for source in (dict(path=str(archive), history_step=12), dict(path=str(path))):
        call("doc_open", **source)
        assert inspect() == mid and decode(call("observe_canvas")) == composite
        restored = decode(call("observe_canvas", layer_name="Ink"))
        # Krita can rebuild fully transparent projection pixels with a different
        # hidden RGB. Check every alpha and all RGB where any coverage remains.
        alpha = masked.getchannel("A")
        assert restored.getchannel("A") == alpha
        changed = ImageChops.difference(restored, masked).convert("RGB")
        changed.paste((0, 0, 0), mask=alpha.point(lambda a: 0 if a else 255))
        assert changed.getbbox() is None
        call("layer_mask", **mask, action="remove")
        assert decode(call("observe_canvas", layer_name="Ink")) == original
        call("doc_close", force=True)


def run(exe, mode):
    root = ROOT / "build/tests" / ("mask-paint-" + uuid4().hex[:10])
    root.mkdir(parents=True)
    print(exe, root, flush=True)
    if mode != "foreground":
        with session(exe, root) as k:
            k.call("doc_create", **SIZE)

            def mcp(tool, **options):
                result = k.call(tool, **options)
                return k.images[0] if k.images else result

            exercise(mcp, root, False)
        print("MCP mask strokes, undo, KRA and A8 history OK", flush=True)
    if mode != "offscreen":
        folder = root / "foreground"
        folder.mkdir()
        with window(exe, folder) as (run_id, proc):
            bound = execute("foreground.control", dict(action="new", run_id=run_id, **SIZE), 60)
            assert bound["pid"] == proc.pid

            def interactive(tool, **options):
                reply = execute(RPC_BY_TOOL["krita_" + tool], dict(binding=bound["binding"], **options), 60)
                return base64.b64decode(reply["base64"]) if "base64" in reply else reply

            exercise(interactive, folder, True)
        print("Foreground mask strokes and paused readback OK", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, default=DEV)
    parser.add_argument("--mode", choices=["offscreen", "foreground", "both"], default="both")
    args = parser.parse_args()
    run(args.exe.resolve(), args.mode)
