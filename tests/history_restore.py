"""Restore a finalized native history, verify independence, and continue drawing."""

import argparse
from contextlib import closing
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from unittest.mock import patch
from uuid import uuid4

from PIL import Image

from artlab.protocol.messages import RpcError
from artlab.protocol.transport import JsonRpcClient
from artlab.recording.tile_history import frame_at
from artlab.session.config import Config
from tests.tile_history import DEV, ROOT, compare, pen, session


def rendered(k):
    k.call("observe_canvas")
    with Image.open(BytesIO(k.images[0])) as im:
        return sha256(im.convert("RGBA").tobytes()).hexdigest()


def check_layers(info, state):
    actual = info["layers"]
    layers = state.metadata["layers"]
    assert len(actual) == len(layers)
    for a, b in zip(actual, layers):
        assert a["uuid"].strip("{}") == b["uuid"]
        for key in ("name", "depth", "parent", "type", "visible", "opacity", "locked",
                    "alpha_locked", "inherit_alpha", "blend_mode", "active"):
            assert a[key] == b[key], (state.seq, key, a, b)


def check_geometry(k, root):
    previous = set(root.glob("*.artlab"))
    k.call("doc_create", name="Clip history", width=256, height=144)
    archive, = set(root.glob("*.artlab")) - previous
    k.call("layer_create", name="Body", placement="top")
    k.call("stroke", **pen("Body", 44, "#E09A46", (38, 60), (91, 60)))
    original = rendered(k)
    assert k.call("layer_blend_modes")["modes"]
    k.call("layer_clip", name="Body", new_name="Shadow", group_name="Form", blend_mode="multiply")
    assert rendered(k) == original
    k.call("stroke", **pen("Shadow", 21, "#4880AE", (20, 64), (118, 64)))
    shaded = rendered(k)
    k.call("layer_transform", name="Form", scope="layer", dx=97, dy=18)
    moved = rendered(k)
    k.call("selection_rectangle", x=128, y=55, width=30, height=50)
    k.call("layer_transform", name="Body", scope="selection", angle=90, dx=-60, interpolation="nearest")
    adjusted = rendered(k)
    assert len({original, shaded, moved, adjusted}) == 4
    reference = root / "clip-reference.kra"
    k.call("doc_save", path=str(reference), copy_only=True)
    # The clipped shadow has a nonzero device offset. Preview, measurements
    # and saving a copy must not shift the archive sequence.
    treatment = dict(name="Shadow", scope="selection", effect="levels", gamma=1.8, mix=0.75)
    k.call("canvas_histogram", layer_name="Shadow")
    # The previous transform moved Body out from under this part of Shadow.
    # A preview here must respect inherited alpha, even though Shadow has ink.
    k.call("layer_filter_preview", **treatment)
    with Image.open(BytesIO(k.images[0])) as im:
        assert sha256(im.convert("RGBA").tobytes()).hexdigest() == adjusted
    k.call("selection_rectangle", x=162, y=55, width=30, height=50)
    k.call("layer_filter_preview", **treatment)
    with Image.open(BytesIO(k.images[0])) as im:
        preview = sha256(im.convert("RGBA").tobytes()).hexdigest()
    assert rendered(k) == adjusted
    assert preview != adjusted
    k.call("layer_filter", **treatment)
    assert rendered(k) == preview
    filtered = root / "filter-reference.kra"
    k.call("doc_save", path=str(filtered), copy_only=True)
    # A study and batch preflight are observations. Each real stroke is an
    # independently restorable step, including one undone before closing.
    baseline = k.call("study_canvas", remember=True)
    strokes = [dict(preset_name="b) Basic-5 Size", size=6, color=color,
                    points=[dict(x=x, y=y) for x in (168, 185)])
               for y, color in ((64, "#78E6DE"), (95, "#A83867"))]
    batch = k.call("stroke_batch", target_layer="Body", strokes=strokes,
                   study=dict(compare_to=baseline["reference_id"]))
    assert batch["completed"] == 2 and batch["canvas"]["changed_pixels"] > 0
    with Image.open(BytesIO(k.images[0])) as im:
        both = sha256(im.convert("RGBA").tobytes()).hexdigest()
    assert rendered(k) == both
    full = root / "batch-both.kra"
    k.call("doc_save", path=str(full), copy_only=True)
    assert k.call("undo", steps=1)["undone"] == 1
    first = rendered(k)
    assert len({preview, first, both}) == 3
    partial = root / "batch-first.kra"
    k.call("doc_save", path=str(partial), copy_only=True)
    k.call("doc_close", force=True)
    compare(frame_at(archive, 7), reference)
    compare(frame_at(archive, 9), filtered)
    compare(frame_at(archive, 10), partial)
    compare(frame_at(archive, 11), full)
    with closing(sqlite3.connect(archive.as_uri() + "?mode=ro", uri=True)) as db:
        assert db.execute("SELECT seq,method FROM event WHERE seq>=9 ORDER BY seq").fetchall() == [
            (9, "layer.filter"), (10, "input.stroke"), (11, "input.stroke"), (12, "history.undo")]
    for step, expected in [(3, original), (4, shaded), (5, moved), (7, adjusted), (9, preview),
                           (10, first), (11, both), (12, first)]:
        k.call("doc_open", path=str(archive), history_step=step)
        check_layers(k.call("doc_info"), frame_at(archive, step))
        assert rendered(k) == expected, step
        k.call("doc_close", force=True)
    return archive.name


def create_source(k, root):
    k.call("doc_create", name="Study", width=320, height=200, fill_color="#182343", resolution_ppi=144)
    archive, = root.glob("*.artlab")
    k.call("layer_create", name="Scene", layer_type="group", placement="top")
    k.call("layer_create", name="Sky", layer_type="group", placement="inside", reference_layer="Scene")
    k.call("layer_create", name="Sun", placement="inside", reference_layer="Sky")
    k.call("stroke", **pen("Sun", 39, "#FFB245", (133, 70), (134, 70)))
    k.call("layer_create", name="Cover", placement="above", reference_layer="Sun")
    k.call("stroke", **pen("Cover", 93, "#526893", (133, 70), (134, 70)))
    hidden = rendered(k)
    k.call("layer_delete", name="Cover")
    warm = rendered(k)
    assert hidden != warm
    k.call("undo", steps=1)
    k.call("layer_update", name="Cover", alpha_locked=True, inherit_alpha=True, locked=True,
           opacity=0.38, blend_mode="multiply")
    k.call("selection_rectangle", x=37, y=21, width=62, height=36)
    selected = rendered(k)
    k.call("selection_clear")
    k.call("layer_create", name="Marks", placement="top")
    for i in range(13, 128):
        x, y = (i * 43 % 340) - 24, (i * 23 % 200)
        k.call("stroke", **pen("Marks", 6, "#DA893E", (x, y), (x+26, y+4)))
    k.call("layer_update", name="Scene", visible=False)
    checkpoint = rendered(k)
    k.call("undo", steps=1)
    latest = rendered(k)
    assert checkpoint != latest
    k.call("doc_save", path=str(root / "reference.kra"), copy_only=True)
    k.call("doc_close", force=True)
    compare(frame_at(archive, 129), root / "reference.kra")
    return archive, {6: hidden, 7: warm, 10: selected, 128: checkpoint, 129: latest}


def reject(k, archive):
    before = k.call("doc_info")
    image = rendered(k)
    endpoint = "pipe://krita-agent-" + k.instance
    client = JsonRpcClient(Config.load(k.instance, endpoint=endpoint))
    cases = [(dict(path=str(archive)), -32602), (dict(path=str(archive), history_step=-1), -32602),
             (dict(path=str(archive), history_step=999), -32602),
             (dict(path=str(archive), history_step=1, mode="true_pixel"), -32602),
             (dict(path=str(archive.with_suffix(".kra")), history_step=0), -32602)]
    for name, sql in [
        ("unfinished", "UPDATE status SET complete=0"),
        ("broken", "UPDATE block SET payload=x'0000400001'"),
        ("gap", "DELETE FROM event WHERE seq=3"),
        ("missing", "DELETE FROM block"),
    ]:
        dest = archive.with_name(name + ".artlab")
        shutil.copyfile(archive, dest)
        with closing(sqlite3.connect(dest)) as db, db:
            db.execute(sql)
        cases.append((dict(path=str(dest), history_step=6), -32003))
    with patch("artlab.protocol.transport.validate_params", side_effect=lambda method, params: params):
        for params, code in cases:
            try:
                client.call("document.open", params)
            except RpcError as exc:
                assert exc.code == code, (params, exc.as_dict())
            else:
                raise AssertionError(params)
            assert k.call("doc_info") == before and rendered(k) == image
    return len(cases)


def exercise(k, root):
    archive, images = create_source(k, root)
    digest = sha256(archive.read_bytes()).hexdigest()
    k.call("doc_create", name="Untouched", width=120, height=80)
    k.call("layer_create", name="Do not replace")
    untouched = k.call("doc_info")
    rejected = reject(k, archive)
    # Real CLI and MCP address the same isolated offscreen instance.
    result = subprocess.run([sys.executable, "-B", ROOT / "tools/studio.py", "--endpoint",
                             "pipe://krita-agent-" + k.instance, "doc-open", archive, "--history-step", "0"],
                            capture_output=True, cwd=ROOT, timeout=40)
    assert result.returncode == 0, result.stderr
    check_layers(json.loads(result.stdout)["document"], frame_at(archive, 0))
    k.call("doc_close", force=True)
    for seq, image in images.items():
        state = frame_at(archive, seq)
        info = k.call("doc_open", path=str(archive), history_step=seq)["document"]
        assert (info["width"], info["height"], info["resolution_ppi"]) == (320, 200, 144)
        assert not info["path"] and info["modified"] and not info["can_undo"] and not info["can_redo"]
        check_layers(info, state)
        assert rendered(k) == image, seq
        selection = k.call("selection_info")
        assert selection["active"] == (seq == 10)
        if seq == 10:
            assert selection["bounds"] == dict(x=37, y=21, width=62, height=36)
        output = root / f"step-{seq}.kra"
        k.call("doc_save", path=str(output))
        compare(state, output)
        k.call("doc_close", force=False)
        k.call("doc_open", path=str(output))
        assert rendered(k) == image
        k.call("doc_close", force=False)
        assert k.call("doc_info") == untouched

    prior = set(root.glob("*.artlab"))
    k.call("doc_open", path=str(archive), history_step=6)
    branch, = set(root.glob("*.artlab")) - prior
    k.call("layer_delete", name="Cover")
    assert rendered(k) == images[7]
    k.call("layer_create", name="Light", placement="top")
    k.call("stroke", **pen("Light", 8, "#E3D146", (79, 155), (192, 155)))
    changed = rendered(k)
    assert changed != images[7]
    k.call("undo", steps=1)
    assert rendered(k) == images[7]
    k.call("redo", steps=1)
    assert rendered(k) == changed
    path = root / "continued.kra"
    k.call("doc_save", path=str(path))
    k.call("doc_close", force=False)
    k.call("doc_open", path=str(path))
    assert rendered(k) == changed
    k.call("doc_close", force=False)

    assert sha256(archive.read_bytes()).hexdigest() == digest
    start = frame_at(branch, 0)
    assert start.metadata["source_step"] == 6 and start.tiles == frame_at(archive, 6).tiles
    compare(frame_at(branch, 5), path)
    # Move only our own fixture to prove that the continuation stands alone.
    archived = root / "source-closed.artlab"
    archive.rename(archived)
    k.call("doc_open", path=str(branch), history_step=5)
    assert rendered(k) == changed
    k.call("doc_close", force=True)
    assert k.call("doc_info") == untouched
    k.call("doc_close", force=True)
    return dict(source=archived.name, sha256=digest, branch=branch.name, reopened=list(images), rejected=rejected)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, default=DEV)
    exe = parser.parse_args().exe.resolve(strict=True)
    output = ROOT / "build/tests" / ("history-restore-" + uuid4().hex[:10])
    output.mkdir(parents=True)
    print("Testing", exe, "in", output, flush=True)
    with session(exe, output) as app:
        report = exercise(app, output)
        report["geometry"] = check_geometry(app, output)
    (output / "report.json").write_text(json.dumps({"exe": str(exe), **report}, indent=2), encoding="utf8")
    print(report)
