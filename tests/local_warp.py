"""Real local warp, KRA and history round trips. Run with -m tests.local_warp."""
import argparse
import base64
import io
import json
import os
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from PIL import Image

from artlab.protocol.models import RPC_BY_TOOL
from artlab.recording.bundle import RecordingBundle
from artlab.recording.replay import session_replay
from artlab.recording.tile_history import frames
from artlab.session.foreground import execute
from tests.foreground import ROOT, window
from tests.selection_edges import refuse
from tests.tile_history import DEV, compare, session


SIZE = dict(width=192, height=128)
MESH = [dict(x=x, y=y, dx=int((x, y) == (96, 64))*15, dy=0)
        for y in (20, 64, 108) for x in (32, 96, 160)]
PUSH = [dict(x=96, y=64, dx=-14, dy=0, radius=42)]


def pixel_png(data):
    return Image.open(io.BytesIO(data)).convert("RGBA")


def exercise(call, foreground):
    def target(layer):
        return dict(target_uuid=layer["uuid"]) if foreground else dict(name=layer["name"])

    def snapshot(name=None):
        return pixel_png(call("observe_canvas", **(dict(layer_name=name) if name else {})))

    base = call("layer_create", name="Ink", placement="top")["layer"]
    ink = target(base) if foreground else dict(target_layer="Ink")
    call("stroke", **ink, preset_name="b) Basic-5 Size", color="#FF0000", size=10, dispatch_mode="engine_stroke",
         points=[dict(x=96, y=8), dict(x=96, y=120)])
    original = snapshot("Ink")
    assert original.getpixel((96, 64)) == (255, 0, 0, 255)
    options = dict(**target(base), scope="layer", new_name="Grid", group_name="Warp", mesh=MESH)
    folded = [p.copy() for p in MESH]
    folded[4]["dx"] = 70
    refuse(call, "layer_transform", -32602, **(options | dict(mesh=folded)))
    narrow = [p | dict(x=32.01) if p["x"] == 96 else p for p in MESH]
    refuse(call, "layer_transform", -32602, **(options | dict(mesh=narrow)))
    heavy = dict(**target(base), scope="layer", new_name="Heavy", group_name="Warp")
    refuse(call, "layer_transform", **heavy, pushes=[PUSH[0] | dict(radius=4096)])
    refuse(call, "layer_transform", -32602, **heavy, pushes=[PUSH[0] | dict(dx=22)])
    call("selection_rectangle", x=0, y=0, width=24, height=24)
    refuse(call, "layer_transform", **options)
    call("selection_clear")
    assert snapshot("Ink") == original
    result = call("layer_transform", **options)
    group, grid, source, *_ = call("layer_list")["layers"]
    assert group["uuid"] == result["group_uuid"] and source["uuid"] == base["uuid"]
    assert grid["warp"] == result["warp"] == dict(source_uuid=base["uuid"], group_uuid=group["uuid"], mesh=MESH)
    assert not source["visible"] and grid["visible"] and grid["uuid"] == result["layer_uuid"]
    warped = snapshot("Grid")
    assert warped.getpixel((111, 64)) == (255, 0, 0, 255) and warped.getpixel((96, 64))[3] == 0
    assert warped.crop((0, 0, 192, 20)) == original.crop((0, 0, 192, 20))
    colors = warped.getcolors(warped.width * warped.height)
    assert any(0 < px[3] < 255 for _, px in colors)
    assert all(px[:3] == (255, 0, 0) for _, px in colors if px[3])
    assert call("undo")["undone"] == 1 and snapshot("Ink") == original
    assert call("layer_list")["layers"][0]["uuid"] == base["uuid"]
    assert call("redo")["redone"] == 1 and snapshot("Grid") == warped

    options = dict(**target(group), scope="layer", source_uuid=base["uuid"], previous_uuid=grid["uuid"],
                   new_name="Push", pushes=PUSH)
    refuse(call, "layer_transform", **(options | dict(source_uuid=grid["uuid"])))
    refuse(call, "layer_transform", **(options | dict(previous_uuid=base["uuid"])))
    call("layer_update", **target(source), visible=True)
    refuse(call, "layer_transform", **options)
    call("layer_update", **target(source), visible=False)
    assert snapshot("Grid") == warped and snapshot("Ink") == original
    extra = {"reference_uuid": group["uuid"]} if foreground else {"reference_layer": group["name"]}
    call("layer_create", name="Artist", placement="inside", **extra)
    refuse(call, "layer_transform", **options)
    assert any(n["name"] == "Artist" and n["visible"] for n in call("layer_list")["layers"])
    assert call("undo")["undone"] == 1
    # An artist may have painted on the previous result. A parameter edit
    # hides that exact layer but keeps all its original and newly added pixels.
    on_grid = target(grid) if foreground else dict(target_layer="Grid")
    call("stroke", **on_grid, preset_name="b) Basic-5 Size", color="#00FF00", size=12,
         dispatch_mode="engine_stroke", points=[dict(x=41, y=32)])
    modified = snapshot("Grid")
    assert modified.getpixel((41, 32)) == (0, 255, 0, 255)
    second = call("layer_transform", **options)
    group, pushed, grid, source, *_ = call("layer_list")["layers"]
    assert second["hidden_uuid"] == grid["uuid"] and pushed["warp"]["pushes"] == PUSH
    assert pushed["visible"] and not grid["visible"] and not source["visible"]
    liquid = snapshot("Push")
    assert liquid.getpixel((82, 64)) == (255, 0, 0, 255) and liquid.getpixel((111, 64))[3] == 0
    assert snapshot("Grid") == modified and liquid.getpixel((41, 32))[3] == 0
    assert call("undo")["undone"] == 1 and snapshot("Grid") == modified
    assert call("layer_list")["layers"][1]["visible"]
    assert call("redo")["redone"] == 1 and snapshot("Push") == liquid
    return warped, liquid, pushed["warp"]


def offscreen(exe, folder):
    with session(exe, folder) as k:
        k.call("doc_create", **SIZE)

        def call(tool, **params):
            result = k.call(tool, **params)
            return k.images[0] if tool == "observe_canvas" else result

        warped, liquid, recipe = exercise(call, False)
        kra = folder / "warp.kra"
        k.call("doc_save", path=str(kra), copy_only=True)
        k.call("doc_close", force=True)
        history, = folder.glob("*.artlab")
        saved = list(frames(history))[-1]
        compare(saved, kra)
        assert saved.metadata["layers"][1]["warp"] == recipe
        for args in (dict(path=str(kra)), dict(path=str(history), history_step=saved.seq)):
            k.call("doc_open", **args)
            group, pushed, grid, source, *_ = k.call("layer_list")["layers"]
            assert pushed["warp"] == recipe and grid["warp"]["mesh"] == MESH, pushed
            assert pixel_png(call("observe_canvas", layer_name="Push")) == liquid
            k.call("layer_transform", name=group["name"], scope="layer", source_uuid=source["uuid"],
                   previous_uuid=pushed["uuid"], new_name="Again", mesh=MESH)
            assert pixel_png(call("observe_canvas", layer_name="Again")) == warped
            k.call("doc_close", force=True)
        return warped, liquid


def foreground(exe, folder):
    with window(exe, folder) as (run, proc):
        bound = execute("foreground.control", dict(action="new", run_id=run, **SIZE), 60)
        assert bound["pid"] == proc.pid

        def call(tool, **params):
            reply = execute(RPC_BY_TOOL["krita_" + tool], dict(binding=bound["binding"], **params), 60)
            return base64.b64decode(reply["base64"]) if tool == "observe_canvas" else reply

        return exercise(call, True)[:2]


def replay(exe, folder):
    # Confirm a later revision resolves both recorded UUIDs in a fresh instance.
    old, grid = ("{" + str(uuid4()) + "}" for _ in range(2))
    calls = [
        dict(method="document.create", params=SIZE),
        dict(method="layer.create", params=dict(name="Ink", placement="top")),
        dict(method="input.stroke", params=dict(target_layer="Ink", preset_name="b) Basic-5 Size", size=10,
             color="#FF0000", dispatch_mode="engine_stroke", points=[dict(x=96, y=8), dict(x=96, y=120)])),
        dict(method="layer.transform", params=dict(name="Ink", scope="layer", mesh=MESH,
             group_name="Warp", new_name="Grid"), result=dict(ok=True, source_uuid=old, layer_uuid=grid)),
        dict(method="layer.transform", params=dict(name="Warp", scope="layer", pushes=PUSH,
             source_uuid=old, previous_uuid=grid, new_name="Push")),
    ]
    source, capture = folder / "calls.json", folder / "capture"
    source.write_text(json.dumps(calls), encoding="utf8")
    with patch.dict(os.environ, session(exe).env):
        report = session_replay(str(source), str(capture), exe=str(exe))
    assert report["reconstructed_equals_live"] and report["executed"]["layer.transform"] == 2
    for _, _, final, _ in RecordingBundle(capture).projections():
        pass
    assert final.getpixel((82, 64)) == (255, 0, 0, 255)
    assert final.getpixel((111, 64)) != (255, 0, 0, 255)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, default=DEV)
    parser.add_argument("--mode", choices=["offscreen", "foreground", "both", "replay"], default="both")
    args = parser.parse_args()
    root = ROOT / "build/tests" / ("warp-" + uuid4().hex[:10])
    root.mkdir(parents=True)
    results = []
    print(args.exe.resolve(), root, flush=True)
    for test in (offscreen, foreground, replay):
        if args.mode == test.__name__ or (args.mode == "both" and test is not replay):
            folder = root / test.__name__
            folder.mkdir()
            results.append(test(args.exe.resolve(), folder))
            print(test.__name__, "OK", flush=True)
    assert results[0] == results[-1]
