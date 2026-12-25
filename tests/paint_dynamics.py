"""Disposable real canvas proofs and per-channel stroke curves. Run as -m tests.paint_dynamics."""
import argparse
import base64
from hashlib import sha256
from math import isclose, log
from pathlib import Path
from uuid import uuid4

from artlab.protocol.models import RPC_BY_TOOL
from artlab.recording.tile_history import frames
from artlab.session.foreground import execute
from tests.foreground import ROOT, window
from tests.selection_edges import refuse
from tests.study import box, decode
from tests.tile_history import DEV, session


SIZE = dict(width=320, height=144)
CROP = dict(x=8, y=10, width=304, height=124)
INK = dict(preset_name="b) Basic-5 Size", size=28, color="#EA7B43",
           points=[dict(x=20, y=40), dict(x=300, y=40)],
           dynamics=dict(size=[.16, 1, .16], opacity=[.12, 1], speed=[.5, 1.5]))
IMAGE = {"observe_canvas", "brush_preview"}


def exercise(call, folder, foreground):
    ink = call("layer_create", name="Ink", placement="top")["layer"]
    cover = call("layer_create", name="Cover", placement="top")["layer"]

    def target(layer):
        return dict(target_uuid=layer["uuid"]) if foreground else dict(target_layer=layer["name"])

    def picture():
        return call("observe_canvas", crop_rect=CROP)[1]

    call("stroke", **target(cover), color="#384D58", preset_name=INK["preset_name"], size=16,
         dispatch_mode="engine_stroke", points=[dict(x=100, y=20), dict(x=100, y=62)])
    call("selection_rectangle", x=32, y=16, width=256, height=112)
    before, selection, image = call("doc_info"), call("selection_info"), picture()
    proof = INK | target(ink) | dict(crop_rect=CROP)
    result, candidate = call("brush_preview", **proof)
    candidate.save(folder / "proof.png")
    assert result["source_sha256"] == sha256(image.tobytes()).hexdigest()
    assert result["area"] == CROP and result["target_uuid"] == ink["uuid"]
    assert isclose(result["duration_ms"], 280 * log(3))
    assert candidate != image
    assert candidate.getpixel((92, 30)) == image.getpixel((92, 30))  # Occluded by Cover.
    assert candidate.getpixel((19, 30)) == image.getpixel((19, 30))  # Outside selection.
    # Translating the same gesture must not shift the distance sensor along it.
    shifted = proof | dict(points=[dict(x=20, y=98), dict(x=300, y=98)])
    _, moved = call("brush_preview", **shifted)
    assert candidate.crop((110, 10, 300, 50)) == moved.crop((110, 68, 300, 108))
    if not foreground:
        board, grid = call("brush_preview", **proof,
                           variants=[dict(color="#42DDDC"), dict(size=8), dict(opacity=.2)])
        grid.save(folder / "variants.png")
        trials = [grid.crop(box(p["rect"])) for p in board["panels"]]
        assert trials[0] == candidate and len({im.tobytes() for im in trials}) == 4
    refuse(call, "brush_preview", code=-32602, **(proof | dict(points=[dict(x=6, y=6)] * 2)))
    refuse(call, "stroke", code=-32602, **target(ink),
           **(INK | dict(preset_name="k) Blender Smear", dispatch_mode="engine_stroke")))
    assert picture() == image and call("selection_info") == selection
    assert call("doc_info") == before, "A preview or failed operation changed the document"
    painted = call("stroke", **target(ink), **INK, dispatch_mode="engine_stroke")
    assert isclose(painted["duration_ms"], result["duration_ms"])
    assert isclose(painted["stroke_length_px"], 280)
    assert picture() == candidate
    call("undo", steps=1)
    assert picture() == image
    call("redo", steps=1)
    assert picture() == candidate
    flow = INK | dict(points=[dict(x=20, y=98), dict(x=300, y=98)],
                      dynamics=dict(flow=[.005, .01, 1], speed=[2, 2]))
    written = call("stroke", **target(ink), **flow, dispatch_mode="engine_stroke")
    assert isclose(written["duration_ms"], 140)
    _, raw = call("observe_canvas", layer_name="Ink")
    raw.save(folder / "ink.png")
    alpha = raw.getchannel("A")
    xs = (52, 160, 268)
    thickness = [sum(alpha.getpixel((x, y)) > 6 for y in range(15, 65)) for x in xs]
    opacity = [alpha.getpixel((x, 40)) for x in xs]
    deposits = [alpha.getpixel((x, 98)) for x in xs]
    print(folder.name, "width", thickness, "opacity", opacity, "flow", deposits, flush=True)
    assert max(thickness[0], thickness[-1]) < thickness[1] * .75
    assert opacity[0] + 30 < opacity[1] < opacity[2] - 30
    assert deposits[0] + 60 < deposits[-1]
    standard = dict(**target(ink), preset_name=INK["preset_name"], color="#2F4564",
                    size=12, opacity=.7, taper_start=.17,
                    points=[dict(x=38, y=70, pressure=.8), dict(x=285, y=69, pressure=.6)])
    prior, live = call("doc_info"), picture()
    _, swatch = call("brush_preview", preset_name=INK["preset_name"], width=160, height=100)
    assert swatch.size == (160, 100)
    _, simple = call("brush_preview", **standard, crop_rect=CROP)
    assert simple != live and call("doc_info") == prior and picture() == live
    call("stroke", **standard, dispatch_mode="engine_stroke")
    assert picture() == simple
    assert call("selection_info") == selection
    assert call("doc_info")["brush"] == before["brush"]
    return proof, picture()


def offscreen(exe, folder):
    with session(exe, folder) as k:
        archive = Path(k.call("doc_create", **SIZE)["document"]["history"]["path"])

        def call(tool, **kwargs):
            result = k.call(tool, **kwargs)
            return (result, decode(k.images[0])) if tool in IMAGE else result

        _, final = exercise(call, folder, False)
        k.call("doc_close", force=True)
        history = list(frames(archive))
        assert len(history) == 10, [frame.metadata["method"] for frame in history]
        k.call("doc_open", path=str(archive), history_step=9)
        assert call("observe_canvas", crop_rect=CROP)[1] == final


def foreground(exe, folder):
    with window(exe, folder) as (run, proc):
        bound = execute("foreground.control", dict(action="new", run_id=run, **SIZE), 60)
        assert bound["pid"] == proc.pid

        def call(tool, **kwargs):
            result = execute(RPC_BY_TOOL["krita_" + tool], dict(binding=bound["binding"], **kwargs), 60)
            return (result, decode(base64.b64decode(result["base64"]))) if tool in IMAGE else result

        proof, _ = exercise(call, folder, True)
        assert execute("foreground.control", dict(binding=bound["binding"], action="pause"), 60)["paused"]
        refuse(call, "brush_preview", code=-32004, **proof)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["both", "offscreen", "foreground"], default="both")
    parser.add_argument("--exe", type=Path, default=DEV)
    args = parser.parse_args()
    root = ROOT / "build/tests" / ("paint-dynamics-" + uuid4().hex[:10])
    print(args.exe.resolve(), root, flush=True)
    for test in (offscreen, foreground):
        if args.mode in ("both", test.__name__):
            output = root / test.__name__
            output.mkdir(parents=True)
            test(args.exe.resolve(), output)
    print("Canvas proof and dynamics OK", flush=True)
