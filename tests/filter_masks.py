"""Native editable filter masks, KRA and layered history. Run with -m tests.filter_masks."""
import argparse
import base64
from contextlib import closing
from pathlib import Path
import sqlite3
from uuid import uuid4

from artlab.protocol.models import RPC_BY_TOOL
from artlab.session.foreground import execute
from tests.filters import HUE, SIZE, decode, near
from tests.foreground import ROOT, window
from tests.native.kra_tiles import layer_defaults, layer_tiles
from tests.selection_edges import refuse, row
from tests.tile_history import DEV, session


def exercise(call, folder, foreground):
    def observe():
        pixels = decode(call("observe_canvas"))
        pixels.info.clear()
        return pixels

    def target(node):
        return dict(target_uuid=node["uuid"]) if foreground else dict(name=node["name"])

    changes = []

    def mask(node, action, **params):
        result = call("layer_filter_mask", **target(node), action=action, **params)
        assert result["action"] == action and result["layer_uuid"] == node["uuid"], result
        if "effect" in params:
            assert result["effect"] == params["effect"]
        if "mask_uuid" in params:
            assert result["mask_uuid"] == params["mask_uuid"]
        if "visible" in params:
            assert result["visible"] == params["visible"]
        changes.append((action, params.get("effect"), observe()))
        return result["mask_uuid"]

    group = call("layer_create", name="Light", layer_type="group", placement="top")["layer"]
    parent = dict(reference_uuid=group["uuid"]) if foreground else dict(reference_layer="Light")
    ink = call("layer_create", name="Ink", placement="inside", **parent)["layer"]
    brush = dict(target_uuid=ink["uuid"]) if foreground else dict(target_layer="Ink")
    for x1, x2, color in ((36, 68, "#ff0000"), (122, 154, "#808080")):
        call("stroke", **brush, size=56, color=color, preset_name="b) Basic-5 Size",
             dispatch_mode="engine_stroke", points=[dict(x=x, y=64) for x in (x1, x2)])
    original = observe()
    near(original.getpixel((46, 64)), (255, 0, 0, 255))
    before = folder / "original.kra"
    call("doc_save", path=str(before), copy_only=True)
    create = dict(action="create", mask_name="Sun", **HUE)
    refuse(call, "layer_filter_mask", **target(ink), **create, scope="selection")
    call("layer_update", **target(ink), locked=True)
    refuse(call, "layer_filter_mask", **target(ink), **create, scope="layer")
    call("layer_update", **target(ink), locked=False)

    # Whole-group masking remains independent of the selection.
    call("selection_rectangle", x=40, y=20, width=38, height=88, feather=5)
    coverage = row(call)
    assert len(set(coverage)) > 3
    whole = mask(group, scope="layer", **create)
    near(observe().getpixel((24, 64)), (0, 255, 0, 255))
    wrong_parent = dict(action="remove", mask_uuid=whole)
    refuse(call, "layer_filter_mask", **target(ink), **wrong_parent)
    refuse(call, "layer_filter_mask", -32602, **target(ink), scope="layer", **create)
    assert row(call) == coverage
    mask(group, "remove", mask_uuid=whole)
    assert observe() == original

    # Each saved projection is also compared to its restored history step.
    full = mask(ink, scope="layer", **create)
    curve = [dict(x=0, y=0), dict(x=128 / 255, y=0.75), dict(x=1, y=1)]
    for effect in (dict(effect="curves", points=curve), dict(effect="levels", gamma=1.8),
                   dict(effect="color_balance", tone="midtones", cyan_red=40, preserve_luminosity=False),
                   dict(effect="dodge", tone="midtones", exposure=0.5),
                   dict(effect="burn", tone="midtones", exposure=0.5),
                   dict(effect="gaussian_blur", radius=4), dict(effect="unsharp", radius=3)):
        mask(ink, "update", mask_uuid=full, **effect)
        if effect["effect"] != "unsharp":
            assert changes[-1][-1] != original, effect
    mask(ink, "remove", mask_uuid=full)
    assert observe() == original and row(call) == coverage

    local = mask(ink, scope="selection", **create)
    filtered = observe()
    for x in range(26, 70):
        weight = coverage[x]
        near(filtered.getpixel((x, 64)), (255 - weight, weight, 0, 255))
    assert row(call) == coverage
    call("selection_clear")
    assert observe() == filtered
    mask(ink, "update", mask_uuid=local, effect="hsv", hue=-120)
    cool = observe()
    for x in range(26, 70):
        weight = coverage[x]
        near(cool.getpixel((x, 64)), (255 - weight, 0, weight, 255))
    assert call("undo")["undone"] == 1 and observe() == filtered
    assert call("redo")["redone"] == 1 and observe() == cool
    mask(ink, "visibility", mask_uuid=local, visible=False)
    assert observe() == original
    assert call("undo")["undone"] == 1 and observe() == cool
    assert call("redo")["redone"] == 1 and observe() == original
    mask(ink, "visibility", mask_uuid=local, visible=True)
    assert observe() == cool
    mask(ink, "remove", mask_uuid=local)
    assert observe() == original
    assert call("undo")["undone"] == 1 and observe() == cool
    saved = folder / "filter-mask.kra"
    call("doc_save", path=str(saved), copy_only=True)
    assert layer_tiles(before) == layer_tiles(saved) and layer_defaults(before) == layer_defaults(saved)
    if foreground:
        assert call("foreground", action="pause")["paused"]
        refuse(call, "layer_filter_mask", -32004, **target(ink), action="remove", mask_uuid=local)
    else:
        call("doc_close", force=True)
        archive, = folder.glob("*.artlab")
        with closing(sqlite3.connect(archive.as_uri() + "?mode=ro", uri=True)) as db:
            steps = db.execute("SELECT seq FROM event WHERE method='layer.filter_mask' ORDER BY seq").fetchall()
        for (seq,), (action, effect, expected) in zip(steps, changes, strict=True):
            call("doc_open", path=str(archive), history_step=seq)
            assert observe() == expected, (seq, action, effect)
            if action == "update" and effect == "hsv":
                assert expected == cool
                call("layer_filter_mask", **target(ink), action="update", mask_uuid=local, **HUE)
                assert observe() == filtered
                assert call("undo")["undone"] == 1 and observe() == cool
            call("doc_close", force=True)
        print(len(steps), "filter mask steps restored", flush=True)
        call("doc_open", path=str(saved))
        assert observe() == cool
        assert any(n["uuid"] == local and n["type"] == "KisFilterMask"
                   for n in call("layer_list")["layers"])
        mask(ink, "update", mask_uuid=local, **HUE)
        assert observe() == filtered
        assert call("undo")["undone"] == 1
    assert observe() == cool
    print(folder.name, "editable mask OK", flush=True)
    return cool


def run(exe, mode):
    output = ROOT / "build/tests" / ("filter-masks-" + uuid4().hex[:10])
    output.mkdir(parents=True)
    print(exe, output, flush=True)
    images = []
    if mode != "foreground":
        folder = output / "offscreen"
        folder.mkdir()
        with session(exe, folder) as k:
            k.call("doc_create", **SIZE)

            def offscreen(tool, **options):
                result = k.call(tool, **options)
                return k.images[0] if tool == "observe_canvas" else result

            images.append(exercise(offscreen, folder, False))
    if mode != "offscreen":
        folder = output / "foreground"
        folder.mkdir()
        with window(exe, folder) as (run_id, proc):
            bound = execute("foreground.control", dict(action="new", run_id=run_id, **SIZE), 60)
            assert bound["pid"] == proc.pid and bound["run_id"] == run_id

            def foreground(tool, **options):
                result = execute(RPC_BY_TOOL["krita_" + tool], dict(binding=bound["binding"], **options), 60)
                return base64.b64decode(result["base64"]) if tool == "observe_canvas" else result

            images.append(exercise(foreground, folder, True))
    assert images[0] == images[-1]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, default=DEV)
    parser.add_argument("--mode", choices=["offscreen", "foreground", "both"], default="both")
    args = parser.parse_args()
    run(args.exe.resolve(), args.mode)
