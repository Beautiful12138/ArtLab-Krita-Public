"""Native selection and transparency-mask checks. Run with -m tests.selection_edges."""
import argparse
import base64
import io
import json
from pathlib import Path
from uuid import uuid4
from xml.dom.minidom import parseString
from zipfile import ZipFile

from PIL import Image

from artlab.protocol.messages import RpcError
from artlab.protocol.models import RPC_BY_TOOL
from artlab.recording.bundle import RecordingBundle
from artlab.session.foreground import execute
from tests.foreground import ROOT, window
from tests.tile_history import DEV, session


SIZE = dict(width=192, height=128)
ROW = [dict(x=x, y=64) for x in range(SIZE["width"])]
# A concave selection. At y=64 only x=40..79 is inside, despite a right bound of 136.
NOTCH = [dict(x=x, y=y) for x, y in ((40, 8), (136, 8), (136, 38), (80, 38), (80, 96), (40, 96))]


def refuse(call, tool, code=-32003, **options):
    try:
        call(tool, **options)
    except RpcError as error:
        assert error.code == code, (tool, error.as_dict())
    except RuntimeError as error:
        assert str(code) in str(error), (tool, error)
    else:
        raise AssertionError(f"Unexpectedly accepted {tool} {options}")


def row(call):
    return call("selection_info", samples=ROW)["values"]


def local_selection_copy(path):
    """Move the saved selection under Ink to simulate an artist's local selection."""
    fixture = path.with_name("local-selection.kra")
    with ZipFile(path) as source, ZipFile(fixture, "x") as dest:
        for entry in source.infolist():
            data = source.read(entry)
            if entry.filename == "maindoc.xml":
                doc = parseString(data)
                selection, = (n for n in doc.getElementsByTagName("mask")
                              if n.getAttribute("nodetype") == "selectionmask")
                ink, = (n for n in doc.getElementsByTagName("layer") if n.getAttribute("name") == "Ink")
                ink.getElementsByTagName("masks")[0].appendChild(selection)
                data = doc.toxml(encoding="UTF-8")
            dest.writestr(entry, data)
    return fixture


def combinations(call):
    assert row(call) == [0] * 192
    call("selection_polygon", points=NOTCH, antialias=False)
    call("selection_rectangle", mode="add", x=64, y=40, width=72, height=48)
    assert row(call) == [255 if 40 <= x < 136 else 0 for x in range(192)]
    call("selection_polygon", mode="subtract", points=NOTCH, antialias=False)
    assert row(call) == [255 if 80 <= x < 136 else 0 for x in range(192)]
    call("selection_rectangle", mode="intersect", x=64, y=60, width=40, height=8)
    selected = row(call)
    assert selected == [255 if 80 <= x < 104 else 0 for x in range(192)]
    refuse(call, "selection_rectangle", mode="intersect", x=0, y=0, width=8, height=8)
    refuse(call, "selection_polygon", code=-32602, points=NOTCH + [dict(x=193, y=18)])
    refuse(call, "selection_polygon", code=-32602, points=[NOTCH[0]] * 3)
    refuse(call, "selection_info", code=-32602, samples=[dict(x=192, y=64)])
    assert row(call) == selected
    call("selection_invert")
    assert row(call) == [255 - value for value in selected]
    assert call("undo")["undone"] == 1 and row(call) == selected
    call("selection_rectangle", x=0, y=0, **SIZE)
    refuse(call, "selection_invert")
    assert row(call) == [255] * 192
    triangle = [dict(x=0, y=0), dict(x=192, y=0), dict(x=0, y=128)]
    call("selection_polygon", points=triangle)
    assert any(0 < value < 255 for value in row(call))
    call("selection_polygon", points=triangle, antialias=False)
    assert set(row(call)) == {0, 255}
    call("selection_clear")


def exercise(call, folder, foreground):
    info = call("doc_info")
    assert (info["width"], info["height"]) == (192, 128)
    group = call("layer_create", name="Group", layer_type="group")["layer"]
    reference = dict(reference_uuid=group["uuid"]) if foreground else dict(reference_layer="Group")
    container = dict(target_uuid=group["uuid"]) if foreground else dict(name="Group")
    layer = call("layer_create", name="Ink", placement="inside", **reference)["layer"]
    parent = dict(target_uuid=layer["uuid"]) if foreground else dict(name="Ink")
    target = parent if foreground else dict(target_layer="Ink")

    def observe(label=None, **kw):
        png = call("observe_canvas", **kw)
        if label:
            (folder / (label + ".png")).write_bytes(png)
        return Image.open(io.BytesIO(png)).convert("RGBA")

    def line():
        call("stroke", **target, preset_name="b) Basic-5 Size", size=18, color="#000000",
             dispatch_mode="engine_stroke", points=[ROW[4], ROW[-5]])

    def check_stroke(label, expected):
        line()
        alpha = observe(label, layer_name="Ink").getchannel("A")
        actual = [alpha.getpixel((x, 64)) for x in range(192)]
        assert max(abs(a - b) for a, b in zip(actual, expected, strict=True)) <= 2, (actual, expected)
        assert call("undo")["undone"] == 1 and row(call) == expected

    combinations(call)
    call("selection_polygon", points=NOTCH, antialias=False)
    hard = row(call)
    assert hard == [255 if 40 <= x < 80 else 0 for x in range(192)]
    check_stroke("hard", hard)
    call("selection_feather", radius=8)
    soft = row(call)
    assert 0 == soft[12] < soft[39] < soft[40] < soft[60] == 255
    assert soft[60] > soft[79] > soft[80] > soft[124] == 0
    check_stroke("soft", soft)
    assert call("undo")["undone"] == 1 and row(call) == hard
    assert call("redo")["redone"] == 1 and row(call) == soft
    call("selection_clear")
    line()
    full = observe("unmasked")
    refuse(call, "layer_mask", **parent, action="create", mask_name="Edge")
    call("selection_polygon", points=NOTCH, antialias=False, feather=8)
    assert row(call) == soft
    if not foreground:
        call("record_start", output_dir=str(folder / "recording"), substrokes=False)
    mask = call("layer_mask", **parent, action="create", mask_name="Edge")
    key = mask["mask_uuid"]
    assert mask["mask_name"] == "Edge" and key != layer["uuid"] and row(call) == soft
    original = observe("masked")
    def check_projection(**params):
        image = observe(**params)
        alpha = [image.getpixel((x, 64))[3] for x in range(192)]
        assert max(abs(a - b) for a, b in zip(alpha, soft, strict=True)) <= 2, (params, alpha)

    check_projection(layer_name="Ink")
    check_projection(layers=["Ink"])
    check_projection(layers=["Group"])
    refuse(call, "observe_canvas", layers=["Edge"])
    if not foreground:
        export = folder / "isolated.png"
        call("export", path=str(export), layers=["Ink"])
        assert Image.open(export).convert("RGBA") == observe(layers=["Ink"])
    # Black on white gives an independent coverage check using the merged projection.
    values = [255 - original.getpixel((x, 64))[0] for x in range(192)]
    assert max(abs(a - b) for a, b in zip(values, soft, strict=True)) <= 2, (values, soft)
    assert call("undo")["undone"] == 1 and observe() == full
    assert call("redo")["redone"] == 1 and observe() == original
    refuse(call, "layer_mask", -32602, **parent, action="create", mask_name="Edge")
    call("selection_clear")
    assert observe() == original
    call("layer_update", **container, locked=True)
    refuse(call, "layer_mask", **parent, action="remove", mask_uuid=key)
    call("layer_update", **container, locked=False)
    refuse(call, "layer_mask", **container, action="remove", mask_uuid=key)
    call("selection_rectangle", x=104, y=24, width=48, height=80, feather=8)
    changed = row(call)
    assert 0 < changed[103] < changed[104] < 255 and observe() == original
    refuse(call, "layer_mask", **parent, action="replace", mask_uuid=layer["uuid"])
    assert observe() == original
    assert call("layer_mask", **parent, action="replace", mask_uuid=key)["mask_uuid"] == key
    replaced = observe("replaced")
    assert replaced.getpixel((60, 64))[0] == 255 and replaced.getpixel((128, 64))[0] == 0
    assert row(call) == changed
    assert call("undo")["undone"] == 1 and observe() == original
    assert call("redo")["redone"] == 1 and observe() == replaced
    call("layer_mask", **parent, action="remove", mask_uuid=key)
    assert observe() == full
    assert call("undo")["undone"] == 1 and observe() == replaced
    assert call("redo")["redone"] == 1 and observe() == full
    assert call("undo")["undone"] == 1 and observe() == replaced
    if not foreground:
        call("record_stop")
        frames = [frame.convert("RGBA") for _, _, frame, _ in RecordingBundle(folder / "recording").projections()]
        assert frames[0] == full and frames[-1] == replaced and original in frames
    call("selection_polygon", points=NOTCH, antialias=False, feather=8)
    assert row(call) == soft and observe() == replaced
    path = folder / "edges.kra"
    call("doc_save", path=str(path), copy_only=foreground)
    if foreground:
        assert call("foreground", action="pause")["paused"]
        refuse(call, "selection_polygon", -32004, points=NOTCH)
        refuse(call, "selection_invert", -32004)
        refuse(call, "selection_feather", -32004, radius=4)
        refuse(call, "layer_mask", -32004, **parent, action="remove", mask_uuid=key)
        assert row(call) == soft and observe() == replaced
    else:
        call("doc_close", force=False)
        call("doc_open", path=str(path))
        masks = [node for node in call("layer_list")["layers"] if node["type"] == "KisTransparencyMask"]
        assert len(masks) == 1 and masks[0]["parent"] == "Ink" and masks[0]["uuid"] == key, masks
        assert masks[0]["parent_uuid"] == layer["uuid"]
        assert row(call) == soft and observe() == replaced
        call("layer_mask", **parent, action="remove", mask_uuid=key)
        assert observe() == full
        call("layer_mask", **container, action="create", mask_name="Group edge")
        call("selection_clear")
        assert observe() == original
        check_projection(layer_name="Group")
        check_projection(layers=["Group"])
        call("doc_close", force=True)
        call("doc_open", path=str(local_selection_copy(path)))
        assert not call("selection_info")["active"]
        assert any(n["type"] == "KisSelectionMask" and n["parent"] == "Ink"
                   for n in call("layer_list")["layers"])
        call("selection_rectangle", x=104, y=24, width=48, height=80)
        refuse(call, "stroke", **target, color="#FF0000", size=18, dispatch_mode="engine_stroke",
               preset_name="b) Basic-5 Size", points=[ROW[4], ROW[-5]])
        assert observe() == replaced
        call("doc_close", force=True)
        call("doc_create", mode="true_pixel", grid_width=8, grid_height=8, pixel_scale=4)
        refuse(call, "selection_polygon", points=NOTCH)
        refuse(call, "layer_mask", name=call("layer_list")["layers"][0]["name"],
               action="create", mask_name="Unsupported")
    metrics = dict(hard=hard, soft=soft, projection=values, replacement=changed)
    (folder / "coverage.json").write_text(json.dumps(metrics))
    print(folder.name, "soft boundary", soft[36:44], flush=True)
    return metrics


def run(exe, mode):
    output = ROOT / "build/tests" / ("selection-edges-" + uuid4().hex[:10])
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
    print("Selection edges and editable transparency masks OK", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, default=DEV)
    parser.add_argument("--mode", choices=["offscreen", "foreground", "both"], default="both")
    args = parser.parse_args()
    run(args.exe.resolve(), args.mode)
