"""Synthetic v6 read/seek stress test. Does not start Krita or measure painting or capture."""

import argparse
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import sqlite3
from time import perf_counter
from uuid import uuid4

from artlab.recording.history_inspect import history_inspect
from artlab.recording.tile_history import frame_at, frames
from tests.tile_history import ROOT, stats
from tests.unit.test_tile_history import pack


PAINT, MASK = "01ce0228-eeae-41e6-ba6c-68b3ed5245a3", "63e50551-f53b-4a03-b1de-d8e42351f0cd"


def block(seq):
    # Periodic A8 changes interspersed with paint changes across 32 columns.
    if seq % 251 == 0:
        return MASK, 0, bytes((seq % 256,)) * 4096
    return PAINT, seq % 32, bytes((seq % 255, 87, 162, 255)) * 4096


def generate(path, count):
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            PRAGMA user_version=6;
            PRAGMA journal_mode=WAL;
            CREATE TABLE status(complete INTEGER);
            INSERT INTO status VALUES(0);
            CREATE TABLE event(seq INTEGER PRIMARY KEY,method TEXT,detail BLOB,capture_ns INTEGER,checkpoint INTEGER);
            CREATE INDEX checkpoints ON event(seq) WHERE checkpoint=1;
            CREATE TABLE block(hash BLOB PRIMARY KEY,payload BLOB);
            CREATE TABLE tile(seq INTEGER,layer TEXT,x INTEGER,y INTEGER,hash BLOB,
                              PRIMARY KEY(seq,layer,x,y)) WITHOUT ROWID;
        """)
        common = dict(x=0, y=0, blend_mode="normal", visible=True, opacity=1, locked=False,
                      group=False, inherit_alpha=False, alpha_locked=False)
        layers = [
            dict(common, name="Ink", type="KisPaintLayer", uuid=PAINT, depth=0, parent=None, active=True,
                 default_pixel="00000000"),
            dict(common, name="Mask", type="KisTransparencyMask", uuid=MASK, depth=1, parent="Ink",
                 active=False, alpha_default=255),
        ]
        live, keys = {}, {}
        for seq in range(count + 1):
            layer, col, pixels = block(seq)
            if pixels not in keys:
                keys[pixels] = sha256(pixels).digest()
                db.execute("INSERT INTO block VALUES(?,?)", (keys[pixels], pack(pixels)))
            live[layer, col] = keys[pixels]
            checkpoint = seq % 128 == 0
            if not seq:
                method, params = "document.create", dict(name="Synthetic", width=2048, height=1024)
            elif layer == MASK:
                method, params = "layer.mask", dict(name="Ink", action="replace")
            else:
                method = "input.stroke"
                params = dict(target_layer="Ink", size=12, points=[dict(x=64*col, y=32)], color="#A25733")
            detail = dict(method=method, layers=layers, params=params, width=2048, height=1024)
            db.execute("INSERT INTO event VALUES(?,?,?,0,?)", (seq, method, pack(json.dumps(detail).encode()), checkpoint))
            rows = live if checkpoint else {(layer, col): keys[pixels]}
            db.executemany("INSERT INTO tile VALUES(?,?,?,0,?)", ((seq, l, x, key) for (l, x), key in rows.items()))
        db.execute("UPDATE status SET complete=1")


def run(count):
    if count < 512:
        raise ValueError("Use at least 512 operations to exercise multiple checkpoints")
    folder = ROOT / "build/tests" / ("history-query-" + uuid4().hex[:10])
    folder.mkdir(parents=True)
    path = folder / "synthetic.artlab"
    print(folder, flush=True)
    generate(path, count)
    digest = sha256(path.read_bytes()).hexdigest()
    random = Random(14)
    targets = {0, 1, 127, 128, 129, count - 1, count, min(13521, count)}
    targets.update(random.sample(range(count), 64))
    expected = {}
    paint, alpha = {PAINT: {}}, {MASK: {}}
    start = perf_counter()
    seen = 0
    for seq, frame in enumerate(frames(path)):
        uid, col, data = block(seq)
        (paint if uid == PAINT else alpha)[uid][col, 0] = data
        assert frame.seq == seq and frame.tiles == paint and frame.alpha_tiles == alpha, seq
        if seq in targets:
            expected[seq] = frame
        seen += 1
    assert seen == count + 1
    scan = perf_counter() - start
    lookups, pages = [], []
    shuffled = sorted(targets)
    random.shuffle(shuffled)
    for seq in shuffled:
        start = perf_counter()
        frame = frame_at(path, seq)
        lookups.append(1000 * (perf_counter() - start))
        assert frame == expected[seq], seq
        start = perf_counter()
        page = history_inspect(path, from_step=seq)
        pages.append(1000 * (perf_counter() - start))
        assert page["latest_step"] == count
        assert [v["step"] for v in page["events"]] == list(range(seq, min(seq + 20, count + 1)))
    filtered, cursor = [], 0
    while cursor is not None:
        page = history_inspect(path, method="layer.mask", from_step=cursor, limit=37)
        filtered.extend(op["step"] for op in page["events"])
        cursor = page["next_step"]
    assert filtered == list(range(251, count + 1, 251))
    assert sha256(path.read_bytes()).hexdigest() == digest
    report = dict(kind="synthetic v6 reader only", states=seen, sequential_s=round(scan, 4), bytes=path.stat().st_size,
                  random_seeks=len(shuffled), frame_at=stats(lookups), page_of_20=stats(pages),
                  matching_mask_events=len(filtered), sha256=digest)
    (folder / "report.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    print(report, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=50000)
    run(parser.parse_args().count)
