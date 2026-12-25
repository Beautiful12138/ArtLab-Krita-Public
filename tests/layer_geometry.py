"""Exercise native clipping and transforms. Run with -m tests.layer_geometry."""
import argparse
import base64
import io
import json
from pathlib import Path
from uuid import uuid4

from PIL import Image

from artlab.protocol.models import RPC_BY_TOOL
from artlab.recording.bundle import RecordingBundle
from artlab.session.foreground import execute
from tests.foreground import ROOT, window
from tests.selection_edges import refuse
from tests.tile_history import DEV, session


SIZE = dict(width=224, height=176)
RED = (255, 0, 0, 255)
GREEN = (0, 255, 0, 255)


def points(*pairs):
    return [dict(x=x, y=y) for x, y in pairs]


def exercise(call, folder, foreground):
    info = call("doc_info")
    assert (info["width"], info["height"]) == (224, 176)
    modes = call("layer_blend_modes")["modes"]
    ids = {mode["id"] for mode in modes}
    assert {"normal", "multiply"} <= ids and len(ids) == len(modes)
    assert all("category" in mode and mode["name"] for mode in modes)

    def observe(label=None, **kw):
        png = call("observe_canvas", **kw)
        if label:
            (folder / (label + ".png")).write_bytes(png)
        return Image.open(io.BytesIO(png)).convert("RGBA")

    def layers():
        return call("layer_list")["layers"]

    def target(layer):
        return dict(target_uuid=layer["uuid"]) if foreground else dict(name=layer["name"])

    def stroke(layer, color, y, size):
        dest = target(layer) if foreground else dict(target_layer=layer["name"])
        call("stroke", **dest, preset_name="b) Basic-5 Size", color=color, size=size,
             dispatch_mode="engine_stroke", points=points((4, y), (104, y)))

    def swatch(layer, color, x, y, width):
        call("selection_rectangle", x=x, y=y, width=width, height=32)
        stroke(layer, color, y + 16, 56)
        call("selection_clear")

    base = call("layer_create", name="Base", placement="top")["layer"]
    swatch(base, "#4080C0", 16, 16, 48)
    marks = call("layer_create", name="Marks", placement="top")["layer"]
    original = observe("base")
    ungrouped = layers()
    stack = [node["uuid"] for node in ungrouped]
    assert stack[:2] == [marks["uuid"], base["uuid"]]
    assert ungrouped[0]["paint_bounds"] is None
    assert ungrouped[1]["paint_bounds"] == dict(x=16, y=16, width=48, height=32)
    options = dict(group_name="Clipping", new_name="Glaze", blend_mode="multiply", opacity=0.5)
    refuse(call, "layer_clip", -32602, **target(base), **(options | dict(new_name="Marks")))
    assert observe() == original and [node["uuid"] for node in layers()] == stack
    clip = call("layer_clip", **target(base), **options)
    assert clip["ok"] and observe() == original

    def check_group():
        current = layers()
        assert [node["uuid"] for node in current] == [
            stack[0], clip["group_uuid"], clip["layer_uuid"], *stack[1:]
        ]
        group, glaze, bottom = current[1:4]
        assert group["group"] and group["name"] == "Clipping" and group["parent_uuid"] is None
        assert glaze["parent_uuid"] == bottom["parent_uuid"] == group["uuid"]
        assert glaze["name"] == "Glaze" and glaze["inherit_alpha"] and not bottom["inherit_alpha"]
        assert glaze["blend_mode"] == "multiply" and abs(glaze["opacity"] - 0.5) < 1 / 255
        return glaze

    check_group()
    assert layers()[1]["paint_bounds"] == ungrouped[1]["paint_bounds"]
    assert call("undo")["undone"] == 1 and observe() == original
    assert [node["uuid"] for node in layers()] == stack
    assert call("redo")["redone"] == 1
    glaze = check_group()
    stroke(glaze, "#8040FF", 32, 12)
    clipped = observe("clipped")
    # The opaque background would fill the whole stroke if the base were not isolated.
    assert observe(layer_name="Glaze").getpixel((78, 32))[3] == 255
    assert clipped.getpixel((78, 32)) == original.getpixel((78, 32)) == (255, 255, 255, 255)
    assert observe(layer_name="Clipping").getpixel((78, 32))[3] == 0
    assert clipped.getpixel((32, 21)) == (64, 128, 192, 255)
    mixed = clipped.getpixel((32, 32))
    # Half opacity over (64,128,192), multiplied by (128,64,255).
    assert max(abs(a - b) for a, b in zip(mixed, (48, 80, 192, 255), strict=True)) <= 2, mixed
    assert call("undo")["undone"] == 1 and observe() == original
    assert call("redo")["redone"] == 1 and observe() == clipped
    assert observe(layer_name="Base").getpixel((32, 32)) == (64, 128, 192, 255)

    # A group's paint, inherited alpha and the separate A8 device must move
    # together. Neither the empty surrounding area nor the mask is flattened.
    group = target(layers()[1])
    call("selection_rectangle", x=24, y=18, width=20, height=28)
    edge = call("layer_mask", **group, action="create", mask_name="Rim")
    call("selection_clear")
    masked = observe("masked", layer_name="Clipping")
    assert masked.getbbox() == (24, 18, 44, 46)
    call("layer_update", **target(glaze), locked=True)
    refuse(call, "layer_transform", **group, scope="layer", dx=88)
    call("layer_update", **target(glaze), locked=False)
    assert observe(layer_name="Clipping") == masked
    transformed = call("layer_transform", **group, scope="layer", dx=88, dy=8)
    assert transformed["devices"] == 3, transformed
    translated = observe("group-shift", layer_name="Clipping")
    assert translated.getbbox() == (112, 26, 132, 54)
    assert translated.crop(translated.getbbox()) == masked.crop(masked.getbbox())
    assert call("undo")["undone"] == 1 and observe(layer_name="Clipping") == masked
    assert call("redo")["redone"] == 1 and observe(layer_name="Clipping") == translated
    assert call("undo")["undone"] == 1
    call("layer_transform", **group, scope="layer", angle=90, pivot=dict(x=34, y=32), dx=50,
         interpolation="nearest")
    spun = observe("group-rotate", layer_name="Clipping")
    assert spun.getbbox() == (70, 22, 98, 42), spun.getbbox()
    assert spun.getpixel((84, 32)) == mixed
    assert call("undo")["undone"] == 1 and observe(layer_name="Clipping") == masked
    call("layer_mask", **group, action="remove", mask_uuid=edge["mask_uuid"])
    assert observe() == clipped

    swatch(marks, "#FF0000", 36, 80, 24)
    swatch(marks, "#00FF00", 60, 80, 24)
    original_marks = observe("marks", layer_name="Marks")
    assert original_marks.getbbox() == (36, 80, 84, 112)
    assert layers()[0]["paint_bounds"] == dict(x=36, y=80, width=48, height=32)
    before = observe()
    dest = target(marks)
    refuse(call, "layer_transform", **dest, scope="selection", dx=4)
    call("selection_rectangle", x=191, y=152, width=12, height=10)
    refuse(call, "layer_transform", **dest, scope="selection", dx=4)
    call("selection_clear")
    assert observe() == before and observe(layer_name="Marks") == original_marks
    for field, value in (("alpha_locked", True), ("locked", True), ("visible", False)):
        call("layer_update", **dest, **{field: value})
        refuse(call, "layer_transform", **dest, scope="layer", dx=4)
        call("layer_update", **dest, **{field: not value})
        assert observe() == before and observe(layer_name="Marks") == original_marks

    def transform(label, scope="layer", *, keep=False, **kw):
        assert call("layer_transform", **dest, scope=scope, **kw)["ok"]
        moved = observe(label, layer_name="Marks")
        assert moved != original_marks
        if scope == "selection":
            assert call("selection_info", samples=probes) == selected
        assert call("undo")["undone"] == 1 and observe() == before
        assert call("redo")["redone"] == 1 and observe(layer_name="Marks") == moved
        if not keep:
            assert call("undo")["undone"] == 1 and observe(layer_name="Marks") == original_marks
        return moved

    # The notch retains lower-right pixels even though they lie inside the bounding rectangle.
    polygon = points((32, 76), (88, 76), (88, 96), (60, 96), (60, 116), (32, 116))
    call("selection_polygon", points=polygon, antialias=False)
    probes = points((48, 104), (68, 86), (68, 104), (136, 148))
    selected = call("selection_info", samples=probes)
    assert selected["values"] == [255, 255, 0, 0]
    moved = transform("notch", scope="selection", dx=88, dy=44, interpolation="nearest")
    assert moved.getpixel((48, 104))[3] == moved.getpixel((68, 86))[3] == 0
    assert moved.getpixel((136, 148)) == RED and moved.getpixel((156, 130)) == GREEN
    assert moved.getpixel((68, 104)) == GREEN and moved.getpixel((156, 148))[3] == 0
    assert call("selection_info", samples=probes) == selected
    call("selection_clear")

    # A soft cut must leave the complementary alpha in the source and
    # transfer the actual mask weights to the destination, not a hard crop.
    call("selection_rectangle", x=48, y=80, width=24, height=32, feather=5)
    probes = points(*[(x, 96) for x in range(44, 53)])
    selected = call("selection_info", samples=probes)
    assert len(set(selected["values"])) > 3
    soft = transform("soft-move", scope="selection", dx=88)
    for p, weight in zip(probes, selected["values"], strict=True):
        assert abs(soft.getpixel((p["x"], 96))[3] - (255 - weight)) <= 1
        assert abs(soft.getpixel((p["x"] + 88, 96))[3] - weight) <= 1
    call("selection_clear")

    scaled = transform("scaled", scale_x=1.5, scale_y=0.5)
    assert scaled.getpixel((31, 96)) == RED and scaled.getpixel((89, 96)) == GREEN
    assert scaled.getpixel((48, 84))[3] == scaled.getpixel((72, 109))[3] == 0
    flipped = transform("mirror", scale_x=-1, interpolation="nearest")
    assert flipped.getpixel((48, 96)) == GREEN and flipped.getpixel((72, 96)) == RED
    rotated = transform("rotated", angle=90, pivot=dict(x=60, y=96), dx=60, interpolation="nearest")
    assert rotated.getpixel((120, 84)) == RED and rotated.getpixel((120, 108)) == GREEN
    assert rotated.getpixel((48, 96))[3] == 0
    refuse(call, "layer_transform", -32602, **dest, scope="layer",
           corners=points((1, 1), (2, 2), (3, 3), (4, 4)))
    refuse(call, "layer_transform", -32602, **dest, scope="layer",
           corners=points((16, 16), (180, 140), (16, 140), (180, 16)))
    refuse(call, "layer_transform", **dest, scope="layer", dx=400)
    # Large sampling requests must be rejected before allocating the target.
    refuse(call, "layer_transform", **dest, scope="layer",
           corners=points((0, 0), (50000, 0), (50000, 50000), (0, 50000)))
    # A partial move outside must retain paint for a round trip.
    call("layer_transform", **dest, scope="layer", dx=-56)
    assert layers()[0]["paint_bounds"] == dict(x=-20, y=80, width=48, height=32)
    call("layer_transform", **dest, scope="layer", dx=56)
    restored_marks = observe("roundtrip", layer_name="Marks")
    assert restored_marks == original_marks, (restored_marks.getbbox(), layers()[0]["paint_bounds"])
    swatch(marks, "#FF0000", 4, 80, 10)
    # A sparse bounding rectangle may span the canvas with no paint on it.
    refuse(call, "layer_transform", **dest, scope="layer", pivot=dict(x=25, y=96),
           scale_x=12, dx=87, interpolation="nearest")
    for _ in range(3):  # discard the added mark, its selection and its clear
        assert call("undo")["undone"] == 1
    assert observe() == before and observe(layer_name="Marks") == original_marks
    if not foreground:
        call("record_start", output_dir=str(folder / "recording"), substrokes=False)
    corners = points((110, 72), (198, 72), (170, 132), (138, 132))
    warped = transform("perspective", corners=corners, keep=True)
    assert warped.getpixel((125, 80)) == RED and warped.getpixel((183, 80)) == GREEN
    assert warped.getpixel((125, 124))[3] == warped.getpixel((183, 124))[3] == 0
    assert warped.getpixel((149, 124)) == RED and warped.getpixel((165, 124)) == GREEN
    assert warped.getpixel((48, 96))[3] == 0
    final = observe("final")
    assert final.crop((0, 0, 224, 64)) == clipped.crop((0, 0, 224, 64))
    if not foreground:
        call("record_stop")
        frames = [image.convert("RGBA") for _, _, image, _ in RecordingBundle(folder / "recording").projections()]
        assert frames == [before, final, before, final]
    path = folder / "geometry.kra"
    call("doc_save", path=str(path), copy_only=foreground)
    if foreground:
        assert call("foreground", action="pause")["paused"]
        refuse(call, "layer_transform", -32004, **dest, scope="layer", dx=4)
        refuse(call, "layer_clip", -32004, **dest, group_name="Late", new_name="Late paint")
        assert call("layer_blend_modes")["modes"] == modes
    else:
        call("doc_close", force=False)
        call("doc_open", path=str(path))
    check_group()
    assert observe() == final and observe(layer_name="Marks") == warped
    if not foreground:
        call("doc_close", force=True)
        call("doc_create", mode="true_pixel", grid_width=12, grid_height=8, pixel_scale=4)
        name = layers()[0]["name"]
        refuse(call, "layer_blend_modes")
        refuse(call, "layer_clip", name=name, group_name="Group", new_name="Top")
        refuse(call, "layer_transform", name=name, scope="layer", dx=2)
    report = dict(modes=len(ids), multiply=mixed, selection=selected["values"], warped_bounds=warped.getbbox())
    (folder / "checks.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    print(folder.name, report, flush=True)
    return final


def run(exe, mode):
    output = ROOT / "build/tests" / ("layer-geometry-" + uuid4().hex[:10])
    output.mkdir(parents=True)
    print(exe, output, flush=True)
    results = []
    if mode != "foreground":
        folder = output / "offscreen"
        folder.mkdir()
        with session(exe) as k:
            k.call("doc_create", **SIZE)

            def offscreen(tool, **kwargs):
                result = k.call(tool, **kwargs)
                return k.images[0] if tool == "observe_canvas" else result

            results.append(exercise(offscreen, folder, False))
    if mode != "offscreen":
        folder = output / "foreground"
        folder.mkdir()
        with window(exe, folder) as (run_id, proc):
            bound = execute("foreground.control", dict(action="new", run_id=run_id, **SIZE), 60)
            assert bound["pid"] == proc.pid and bound["run_id"] == run_id

            def foreground(tool, **kwargs):
                result = execute(RPC_BY_TOOL["krita_" + tool], dict(binding=bound["binding"], **kwargs), 60)
                return base64.b64decode(result["base64"]) if tool == "observe_canvas" else result

            results.append(exercise(foreground, folder, True))
    assert results[0] == results[-1]
    print("Clipping, blending and geometry OK", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, default=DEV)
    parser.add_argument("--mode", choices=["offscreen", "foreground", "both"], default="both")
    args = parser.parse_args()
    run(args.exe.resolve(), args.mode)
