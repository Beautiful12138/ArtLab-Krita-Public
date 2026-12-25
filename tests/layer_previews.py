"""Compare temporary layer settings with real edits on a disposable native canvas."""
import argparse
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

from PIL import Image, ImageChops

from artlab.protocol.transport import JsonRpcClient
from artlab.recording.tile_history import frames
from artlab.session.config import Config
from tests.selection_edges import ROW, refuse
from tests.study import SIZE, STROKES, box, decode, panels
from tests.tile_history import DEV, ROOT, pen, session


AREA = dict(x=16, y=8, width=160, height=112)
SHOW = dict(overrides=[dict(layer_name="Light", visible=True)])
HIDE = dict(overrides=[dict(layer_name="Group", visible=False), *SHOW["overrides"]])
ZERO = dict(overrides=[dict(layer_name="Ink", opacity=0)])
BLEND = dict(overrides=[dict(layer_name="Group", blend_mode="multiply")])
MIX = dict(overrides=[dict(layer_name="Light", visible=True, opacity=.5, blend_mode="multiply"),
                      dict(layer_name="Group", opacity=.63, blend_mode="screen")])
SUBSET = dict(layers=["Ink"])
PLANS = [SHOW, HIDE, ZERO, BLEND, MIX]


def observe(k):
    k.call("observe_canvas")
    return decode(k.images[0])


def scene(k, folder):
    k.call("doc_create", **SIZE, fill_color="#D79551")
    k.call("layer_create", name="Group", layer_type="group", placement="top")
    k.call("layer_create", name="Ink", placement="inside", reference_layer="Group")
    k.call("stroke", **pen("Ink", 40, "#397ACC", (20, 64), (172, 64)))
    k.call("selection_rectangle", x=52, y=20, width=88, height=88, feather=6)
    k.call("layer_mask", name="Ink", action="create", mask_name="Edge")
    k.call("selection_clear")
    k.call("layer_create", name="Light", placement="inside", reference_layer="Group")
    k.call("stroke", **pen("Light", 32, "#FFCC79", (96, 12), (96, 116)))
    k.call("selection_rectangle", x=32, y=32, width=80, height=64, feather=4)
    shown = observe(k)
    shown.save(folder / "reference.png")
    previous = k.call("study_canvas", remember=True)["reference_id"]
    # Leave a real redo pending while all successful and rejected previews run.
    k.call("layer_update", name="Light", visible=False)
    k.call("layer_update", name="Light", visible=True)
    assert k.call("undo")["undone"] == 1
    k.call("doc_save", path=str(folder / "original.kra"))
    return previous, shown.crop(box(AREA))


def reject(k, reference, key):
    invalid = [[], [dict(layer_name="Ink")], [dict(visible=True)], [dict(layer_name="Ink", locked=True)],
               [dict(layer_name="Ink", visible=1)], [dict(layer_name="Ink", opacity=-.1)],
               [dict(layer_name="Ink", opacity=1.1)], [dict(layer_name="Ink", blend_mode="no-such-mode")],
               [dict(layer_name="Ink", visible=False), dict(layer_name="Ink", opacity=.5)],
               [dict(layer_name=f"Layer {i}", visible=True) for i in range(65)]]
    cases = [dict(views=[dict(overrides=items)]) for items in invalid]
    cases += [dict(views=[SHOW | SUBSET]), dict(layer_name="Ink", views=[SHOW])]
    cases += [dict(compare_to=key, views=[SHOW | conflict])
              for conflict in (dict(source="before"), dict(source="difference"), dict(focus_changes=True))]
    # Bypass the Python parameter checks on the isolated instance too.
    instance = k.launch["instance_id"]
    client = JsonRpcClient(Config.load(instance, endpoint="pipe://krita-agent-" + instance))

    def native(method, **options):
        return client.call(method, dict(session_id=k.launch["session_id"], **options))

    with patch("artlab.protocol.transport.validate_params", side_effect=lambda method, params: params):
        for case in cases:
            refuse(k.call, "study_canvas", -32602, **case)
            refuse(native, "canvas.study", -32602, **case)
    for target in ("Missing", "Edge"):
        bad = dict(overrides=[dict(layer_name=target, visible=False)])
        refuse(k.call, "study_canvas", remember=True, views=[MIX, bad])
        refuse(k.call, "review_canvas", reference_path=str(reference), layer_views=[MIX, bad])
    refuse(k.call, "review_canvas", -32602, reference_path=str(reference), layer_views=[SHOW | SUBSET])


def previews(k, folder, previous, shown, current):
    reference = folder / "reference.png"
    original = reference.read_bytes()
    # No plain current panel here. Remember must still retain the real canvas.
    study = k.call("study_canvas", crop_rect=AREA, remember=True, views=[*PLANS, SUBSET])
    (folder / "study.png").write_bytes(k.images[0])
    assert [p.get("overrides") for p in study["panels"]] == [p["overrides"] for p in PLANS] + [None]
    light, hidden, zero, blended, mixed, subset = panels(study, k.images[0])
    assert light == shown and hidden == zero
    assert len({im.tobytes() for im in (light, hidden, blended, mixed, current)}) == 5
    alpha = subset.getchannel("A")
    assert alpha.getpixel((80, 56)) == 255 and 0 < alpha.getpixel((36, 56)) < 255
    key = study["reference_id"]
    detail = dict(x=64, y=32, width=64, height=64)
    again = k.call("study_canvas", compare_to=key, views=[
        MIX, dict(source="before"), SHOW, {}, MIX | dict(crop_rect=detail, mirror=True, view_scale=2)])
    assert again["changed_pixels"] == 0 and again["changed_bounds"] is None
    assert again["frame_revision"] == again["reference_revision"] == study["frame_revision"]
    alt, old, other, now, zoom = panels(again, k.images[0])
    assert alt == mixed and other == light and old == now == current
    crop = mixed.crop((48, 24, 112, 88)).transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    assert zoom == crop.resize((128, 128), Image.Resampling.NEAREST)

    # Fill the reference ring. A failed last panel must not evict the oldest snapshot.
    for _ in range(2):
        k.call("study_canvas", remember=True, summary_only=True)
    reject(k, reference, key)
    options = dict(reference_path=str(reference), compare_to=previous, crop_rect=AREA,
                   layer_views=[SHOW, SUBSET | dict(mode="alpha"), MIX | dict(mode="impact")])
    review = k.call("review_canvas", **options)
    png, = k.images
    (folder / "review.png").write_bytes(png)
    assert [p.get("overrides") for p in review["panels"][3:]] == [SHOW["overrides"], None, MIX["overrides"]]
    target, earlier, actual, proposal, coverage, impact = panels(review, png)
    assert target == earlier == proposal == shown and actual == current
    assert coverage == alpha.convert("RGBA")
    assert impact == ImageChops.difference(current, mixed).convert("RGB").convert("RGBA")
    full = k.call("review_canvas", **options, response_mode="analysis", panels=["reference", "previous", "current"])
    assert k.images == [png] and full["current"]["rgb_mae"] > 0 == full["previous"]["rgb_mae"]
    assert reference.read_bytes() == original
    return [light, hidden, zero, blended, mixed]


def ambiguous(k, folder):
    # The editor enforces unique names. Simulate an artist's KRA with two namesakes.
    duplicate = folder / "ambiguous.kra"
    with ZipFile(folder / "original.kra") as source, ZipFile(duplicate, "x") as dest:
        for entry in source.infolist():
            data = source.read(entry)
            if entry.filename == "maindoc.xml":
                data = data.replace(b'name="Light"', b'name="Ink"')
            dest.writestr(entry, data)
    k.call("doc_open", path=str(duplicate))
    before = k.call("doc_info")
    assert sum(layer["name"] == "Ink" for layer in before["layers"]) == 2
    refuse(k.call, "study_canvas", views=[ZERO])
    assert k.call("doc_info") == before
    k.call("doc_close", force=False)


def planned_and_batch(k):
    """A review can name a layer created earlier in the same request."""
    sid = k.launch["session_id"]
    k.call("doc_create", **SIZE)
    baseline = observe(k)
    review = dict(views=[{}, ZERO, dict(overrides=[dict(layer_name="Ink", opacity=.5)])])
    create = dict(op="create", name="Ink")
    paint = dict(op="paint", created="Ink", strokes=STROKES[:1])
    invalid = dict(views=[dict(overrides=[dict(layer_name="Ink", blend_mode="no-such-mode")])])
    initial = k.call("doc_info")
    refuse(k.call, "paint_sequence", -32004, session_id=sid,
           operations=[create, paint, dict(op="review", study=invalid)])
    assert k.call("doc_info") == initial
    result = k.call("paint_sequence", session_id=sid,
                    operations=[create, paint, dict(op="review", study=review)])
    first, hidden, half = panels(result["canvas"], k.images[0])
    assert first == observe(k) and hidden == baseline and first != half != hidden and first != hidden
    state = k.call("doc_info")
    refuse(k.call, "stroke_batch", -32602, session_id=sid, target_layer="Ink", strokes=STROKES[1:], study=invalid)
    assert k.call("doc_info") == state
    result = k.call("stroke_batch", session_id=sid, target_layer="Ink", strokes=STROKES[1:], study=review)
    second, hidden, half = panels(result["canvas"], k.images[0])
    assert second == observe(k) and second != first and hidden == baseline and second != half != hidden
    assert k.call("undo")["undone"] == 1 and observe(k) == first
    k.call("doc_close", force=True)


def run(exe):
    folder = ROOT / "build/tests" / ("layer-previews-" + uuid4().hex[:10])
    folder.mkdir(parents=True)
    print(exe, folder, flush=True)
    with session(exe, folder) as k:
        assert k.call("ping")["artlab_capabilities"]["study_overrides"]
        previous, shown = scene(k, folder)
        baseline = observe(k)
        before = k.call("doc_info")
        selection = k.call("selection_info", samples=ROW)
        assert before["can_redo"] and not before["modified"] and selection["active"]
        expected = previews(k, folder, previous, shown, baseline.crop(box(AREA)))
        assert k.call("doc_info") == before and k.call("selection_info", samples=ROW) == selection
        assert observe(k) == baseline
        assert k.call("redo")["redone"] == 1 and observe(k).crop(box(AREA)) == shown
        assert k.call("undo")["undone"] == 1 and observe(k) == baseline

        methods = ["document.create", "layer.create", "layer.create", "input.stroke", "selection.rectangle",
                   "layer.mask", "selection.clear", "layer.create", "input.stroke", "selection.rectangle",
                   "layer.update", "layer.update", "history.undo", "history.redo", "history.undo"]
        for plan, preview in zip(PLANS, expected, strict=True):
            for setting in plan["overrides"]:
                props = setting.copy()
                k.call("layer_update", name=props.pop("layer_name"), **props)
                methods.append("layer.update")
            actual = observe(k).crop(box(AREA))
            assert actual == preview, (plan, ImageChops.difference(actual, preview).getbbox(alpha_only=False))
            count = len(plan["overrides"])
            assert k.call("undo", steps=count)["undone"] == count and observe(k) == baseline
            methods.append("history.undo")
        k.call("doc_close", force=True)
        recorded = [frame.metadata["method"] for frame in frames(Path(before["history"]["path"]))]
        assert recorded == methods, recorded
        ambiguous(k, folder)
        planned_and_batch(k)
        k.call("doc_create", mode="true_pixel", grid_width=8, grid_height=8, pixel_scale=4)
        layer = k.call("layer_list")["layers"][0]["name"]
        refuse(k.call, "study_canvas", views=[dict(overrides=[dict(layer_name=layer, opacity=.5)])])
        k.call("doc_close", force=True)
        print("Five native edits matched. Review, mask, references, rejection, selection, redo, history, sequence and batch OK")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, default=DEV)
    run(parser.parse_args().exe.resolve(strict=True))
