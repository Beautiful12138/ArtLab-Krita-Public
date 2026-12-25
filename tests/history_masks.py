"""Native A8 history checks. Run with -m tests.history_masks."""

import argparse
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from uuid import uuid4
import zlib

from artlab.recording.tile_history import frame_at, frames
from tests.history_restore import check_layers, rendered
from tests.selection_edges import NOTCH, ROW, SIZE, refuse
from tests.tile_history import DEV, ROOT, compare, pen, session


def sample(k):
    return k.call("selection_info", samples=ROW), rendered(k)


def assert_alpha(state, name, expected):
    """Independently sample one scanline from the uncomposited A8 blocks."""
    mask, = (n for n in state.metadata["layers"] if n["name"] == name)
    blocks = state.alpha_tiles[mask["uuid"]]
    default = state.alpha_defaults[mask["uuid"]]
    result = []
    for point in ROW:
        col, i = divmod(point["x"] - mask["x"], 64)
        row, j = divmod(point["y"] - mask["y"], 64)
        block = blocks.get((col, row))
        result.append(default if block is None else block[j * 64 + i])
    assert result == expected, (name, state.seq)


def check_size_boundary(k, source):
    """Synthesize a handoff crop and a later checkpoint with the same devices."""
    path = source.with_name("crop-fixture.artlab")
    initial = frame_at(source, 0).metadata
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as reader, \
            closing(sqlite3.connect(path)) as db, db:
        reader.backup(db)
        for table in ("event", "tile", "checkpoint", "mark", "kra_save"):
            db.execute(f"DELETE FROM {table} WHERE seq>0")
        for seq, width, full, checkpoint in [(1, 130, True, True), (2, 130, False, True),
                                              (3, 129, False, False), (4, 129, False, True)]:
            meta = dict(initial, method="artist.edit", params={}, width=width, snapshot_step=1, full_snapshot=full)
            meta.pop("session_id", None)
            raw = json.dumps(meta).encode()
            detail = len(raw).to_bytes(4, "big") + zlib.compress(raw)
            db.execute("INSERT INTO event VALUES(?, 'artist.edit', ?, 1, ?)", (seq, detail, checkpoint))
            if checkpoint:
                db.execute("INSERT INTO checkpoint SELECT ?,layer,map FROM checkpoint WHERE seq=0", (seq,))
    for step in (1, 2):
        assert k.call("doc_open", path=str(path), history_step=step)["document"]["width"] == 130
        k.call("doc_close", force=True)
    for step in (3, 4):
        refuse(k.call, "doc_open", path=str(path), history_step=step)


def run(exe):
    root = ROOT / "build/tests" / ("history-masks-" + uuid4().hex[:10])
    root.mkdir(parents=True)
    print(exe, root, flush=True)
    with session(exe, root) as k:
        k.call("doc_create", name="Mask history", **SIZE)
        source, = root.glob("*.artlab")
        references = [sample(k)]

        def edit(tool, **params):
            result = k.call(tool, **params)
            references.append(sample(k))
            return result

        edit("layer_create", name="Group", layer_type="group", placement="top")
        edit("layer_create", name="Ink", placement="inside", reference_layer="Group")
        edit("stroke", **pen("Ink", 42, "#185496", (5, 64), (187, 64)))
        edit("selection_polygon", points=NOTCH, antialias=False)
        edit("selection_feather", radius=8)
        soft = references[-1][0]["values"]
        assert 0 < soft[39] < soft[40] < soft[60] == 255 and soft[120] == 0
        mask = edit("layer_mask", action="create", name="Ink", mask_name="Edge")["mask_uuid"]
        edit("selection_rectangle", mode="subtract", x=47, y=35, width=18, height=55)
        cut = references[-1][0]["values"]
        assert cut[60] == 0 and cut[68] == soft[68]
        edit("selection_invert")
        assert references[-1][0]["values"] == [255 - value for value in cut]
        edit("selection_rectangle", x=108, y=26, width=35, height=70, feather=6)
        second = references[-1][0]["values"]
        edit("layer_mask", action="replace", name="Ink", mask_uuid=mask)
        edit("undo", steps=1)
        edit("redo", steps=1)
        assert references[10] == references[12] and references[10][1] != references[11][1] == references[6][1]
        edit("selection_clear")
        edit("layer_transform", name="Ink", scope="layer", dx=-27, dy=0)
        edit("selection_polygon", points=NOTCH, feather=5)
        group = edit("layer_mask", action="create", name="Group", mask_name="Group edge")["mask_uuid"]
        edit("layer_mask", action="remove", name="Group", mask_uuid=group)
        edit("undo", steps=1)
        assert references[16] == references[18] and references[16][1] != references[17][1]
        edit("selection_clear")
        edit("stroke", **pen("Ink", 12, "#C3600F", (42, 60), (126, 60)))
        final = root / "reference.kra"
        k.call("doc_save", path=str(final), copy_only=True)
        k.call("doc_close", force=True)
        digest = sha256(source.read_bytes()).hexdigest()
        states = list(frames(source))
        assert len(states) == len(references)
        assert_alpha(states[6], "Edge", soft)
        assert_alpha(states[10], "Edge", second)
        assert_alpha(states[11], "Edge", soft)
        assert_alpha(states[14], "Edge", second[27:] + [0] * 27)
        assert_alpha(states[18], "Group edge", references[18][0]["values"])
        assert states[19].alpha_tiles == states[20].alpha_tiles
        compare(states[-1], final)
        for state, expected in zip(states, references, strict=True):
            info = k.call("doc_open", path=str(source), history_step=state.seq)["document"]
            check_layers(info, state)
            assert sample(k) == expected, state.seq
            if state.seq == 18:
                # Both mask parents, the selected raster and the paint device
                # survive even when the archived project is no longer open.
                output = root / "restored.kra"
                k.call("doc_save", path=str(output), copy_only=True)
                compare(state, output)
                assert k.call("layer_mask", action="remove", name="Group", mask_uuid=group)["ok"]
                assert sample(k) == references[17]
            k.call("doc_close", force=True)
        before = set(root.glob("*.artlab"))
        k.call("doc_open", path=str(output))
        assert sample(k) == references[18]
        k.call("doc_close", force=True)
        reopened, = set(root.glob("*.artlab")) - before
        restored = frame_at(reopened, 0)
        assert_alpha(restored, "Group edge", references[18][0]["values"])
        assert_alpha(restored, "Edge", second[27:] + [0] * 27)
        check_size_boundary(k, source)
        assert sha256(source.read_bytes()).hexdigest() == digest
        report = dict(archive=source.name, steps=len(states), sha256=digest, reopened=reopened.name)
        (root / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(report, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, default=DEV)
    run(parser.parse_args().exe.resolve())
