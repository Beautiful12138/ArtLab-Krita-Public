"""Isolated native acceptance for tile history. Run with -m tests.tile_history."""

import argparse
from contextlib import closing
import json
import math
from pathlib import Path
import sqlite3
import statistics
from time import perf_counter_ns
from uuid import UUID, uuid4

from artlab.recording.tile_history import frame_at, frames
from tests.native.kra_tiles import layer_defaults, layer_tiles
from tests.session import Krita, ROOT


DEV = ROOT / "build/T001/qt6/prefix/bin/krita.exe"
SWITCH = "ARTLAB_TILE_HISTORY_DIR"


def session(exe, directory=None):
    app = Krita(exe, "tile-history-" + uuid4().hex[:10])
    app.env[SWITCH] = "off"
    if directory is not None:
        app.env[SWITCH] = str(directory)
    return app


def stats(values):
    return {"median_ms": round(statistics.median(values), 4),
            "p95_ms": round(sorted(values)[math.ceil(.95 * len(values)) - 1], 4)}


def timed(k, tool, **args):
    start = perf_counter_ns()
    k.call(tool, **args)
    return (perf_counter_ns() - start) / 1e6


def pen(target, size, color, *points):
    return dict(target_layer=target, preset_name="b) Basic-5 Size", size=size, color=color,
                dispatch_mode="engine_stroke", points=[dict(x=x, y=y) for x, y in points])


def compare(frame, reference):
    expected = layer_tiles(reference)
    assert frame.defaults == layer_defaults(reference), (frame.seq, "defaults")
    assert frame.tiles.keys() == expected.keys(), (frame.seq, "layer IDs")
    for layer, tiles in expected.items():
        assert frame.tiles[layer] == tiles, (frame.seq, layer, frame.tiles[layer].keys() ^ tiles.keys())


def accuracy(exe, output):
    directory = output / "check"
    directory.mkdir()
    expected = []
    with session(exe, directory) as k:
        def edit(tool, **options):
            result = k.call(tool, **options)
            if tool in ("undo", "redo"):
                assert result["undone" if tool == "undo" else "redone"] == options["steps"]
            path = directory / f"{len(expected):02}.kra"
            k.call("doc_save", path=str(path), copy_only=True)
            expected.append((path, k.call("doc_info")["layers"]))

        edit("doc_create", width=400, height=240, fill_color="#182343")
        assert k.call("redo", steps=1)["redone"] == 0
        edit("layer_create", name="Sun", placement="top")
        edit("stroke", **pen("Sun", 15, "#41537B", (-35, 175), (430, 212)))
        edit("layer_create", name="Cover", placement="top")
        edit("stroke", **pen("Cover", 104, "#526893", (277, 82), (278, 82)))
        k.call("observe_canvas")
        covered = k.images[0]
        edit("stroke", **pen("Sun", 60, "#FFB245", (277, 82), (278, 82)))
        k.call("observe_canvas")
        assert k.images[0] == covered
        edit("layer_delete", name="Cover")
        edit("undo", steps=1)
        edit("redo", steps=1)
        edit("undo", steps=2)
        edit("stroke", **pen("Sun", 60, "#91EFEB", (277, 82), (278, 82)))
        assert not k.call("doc_info")["can_redo"]
        k.call("observe_canvas")
        assert k.images[0] == covered
        edit("layer_delete", name="Cover")
        edit("stroke", pointer_type="eraser", **pen("Sun", 38, "#FFFFFF", (251, 80), (312, 80)))
        edit("undo", steps=1)
        edit("redo", steps=1)
        edit("layer_duplicate", name="Sun", new_name="Copy")
        edit("layer_update", name="Copy", opacity=0.45)
        edit("layer_merge_down", name="Copy")
        edit("undo", steps=1)
        edit("selection_rectangle", x=88, y=96, width=80, height=72)
        edit("stroke", **pen("Sun", 21, "#BCDDEF", (5, 102), (282, 123)))
        edit("selection_clear")
        try:
            k.call("stroke", **pen("Missing", 12, "#DDDDDD", (1, 1), (8, 8)))
        except RuntimeError as error:
            assert "Unknown layer" in str(error)
        else:
            raise AssertionError("Accepted a missing layer")
        archive, = directory.glob("*.artlab")
        k.call("doc_create", width=160, height=160)
        second, = set(directory.glob("*.artlab")) - {archive}
        k.call("layer_create", name="Other")
        k.call("doc_close", force=True)
        assert len(list(frames(second))) == 2
        edit("layer_create", name="Back")
        # Cross a checkpoint without saving intermediate KRAs. The last few
        # edits exercise deletion, re-entry and the removal of a tile.
        for i in range(len(expected), 127):
            x, y = 10 + (i * 11) % 355, 16 + (i * 17) % 200
            k.call("stroke", **pen("Back", 7, "#123ABC", (x, y), (x + 20, y + 6)))
        k.call("layer_delete", name="Back")
        k.call("undo", steps=1)
        check = directory / "checkpoint-128.kra"
        k.call("doc_save", path=str(check), copy_only=True)
        k.call("stroke", **pen("Back", 13, "#0098FC", (500, 22), (560, 27)))
        k.call("undo", steps=1)
        # Shutdown must flush the first document without an explicit close.

    states = list(frames(archive))
    assert len(states) == 131, len(states)
    for seq in (128, 130):
        restored = frame_at(archive, seq)
        assert restored == states[seq]
        compare(restored, check)
    assert states[129].tiles != states[128].tiles
    for frame, (path, layers) in zip(states, expected):
        compare(frame, path)
        actual = frame.metadata["layers"]
        assert len(actual) == len(layers)
        for a, b in zip(actual, layers):
            assert a["uuid"] == str(UUID(b["uuid"]))
            for key in ("depth", "name", "visible", "opacity", "blend_mode"):
                assert a[key] == b[key], (frame.seq, key)
    assert states[5].tiles != states[10].tiles
    assert states[4].tiles == states[9].tiles
    assert states[19].metadata["selection"] == [88, 96, 80, 72]
    assert "selection" not in states[21].metadata
    with closing(sqlite3.connect(archive.as_uri() + "?mode=ro", uri=True)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert db.execute("PRAGMA user_version").fetchone() == (7,)
        blocks = db.execute("SELECT count(*) FROM block").fetchone()[0]
        # Include block references in checkpoint maps as well as event deltas.
        refs = db.execute("SELECT count(block) FROM tile").fetchone()[0]
        for seq, in db.execute("SELECT seq FROM event WHERE checkpoint=1"):
            refs += sum(map(len, states[seq].tiles.values())) + sum(map(len, states[seq].alpha_tiles.values()))
        assert 0 < blocks < refs
        assert db.execute("SELECT count(*) FROM tile WHERE block IS NULL").fetchone()[0] > 0
    return dict(steps=len(states), kra_checks=len(expected)+2, blocks=blocks, references=refs, archive=archive.name)


def failed_writer(exe, output):
    # An absent directory simulates a failure to create the archive.
    with session(exe, output / "missing") as k:
        k.call("doc_create", width=160, height=160)
        try:
            k.call("layer_create", name="Must not apply")
        except RuntimeError as error:
            assert "History unavailable" in str(error)
        else:
            raise AssertionError("Silent capture failure")
        assert all(layer["name"] != "Must not apply" for layer in k.call("doc_info")["layers"])
        path = output / "rescue.kra"
        k.call("doc_save", path=str(path), copy_only=True)
        assert layer_tiles(path)
        k.call("doc_close", force=True)


def benchmark(exe, output, enabled, count):
    directory = output / ("on" if enabled else "off")
    directory.mkdir()
    calls, exports = [], []
    with session(exe, directory if enabled else None) as k:
        k.call("doc_create", name="Scale", width=4096, height=4096, fill_color="#191D37")
        k.call("layer_create", name="Mark", placement="top")
        for i in range(count):
            # Same first eight marks as the full-save prototype, then repeat in other regions.
            x, y = 30 + (i % 8) * 42 + (i // 8 % 8) * 450, 50 + i * 45 % 3900
            calls.append(timed(k, "stroke", **pen("Mark", 12, "#E7A24B", (x, y), (x+98, y+20))))
        # No export between the last stroke and the close that drains the queue.
        close_ms = timed(k, "doc_close", force=True)
        if not enabled:
            k.call("doc_create", name="ExportCost", width=4096, height=4096, fill_color="#191D37")
            k.call("layer_create", name="Mark", placement="top")
            for i in range(8):
                x, y = 30 + i * 42, 50 + i * 45
                k.call("stroke", **pen("Mark", 12, "#E7A24B", (x, y), (x+98, y+20)))
                path = directory / f"full-{i}.kra"
                exports.append(timed(k, "doc_save", path=str(path), copy_only=True))
            k.call("doc_close", force=True)
    row = dict(samples=count, stroke=stats(calls), close_ms=round(close_ms, 4), calls_ms=calls)
    if enabled:
        archive, = directory.glob("*.artlab")
        with closing(sqlite3.connect(archive.as_uri() + "?mode=ro", uri=True)) as db:
            assert db.execute("SELECT complete FROM status").fetchall() == [(1,)]
            times = [t / 1e6 for t, in db.execute(
                "SELECT capture_ns FROM event WHERE method='input.stroke' ORDER BY seq")]
            assert len(times) == count
            counts = [n for n, in db.execute("SELECT count(t.layer) FROM event e LEFT JOIN tile t ON e.seq=t.seq "
                                             "WHERE e.seq>=2 GROUP BY e.seq ORDER BY e.seq")]
            checkpoints = [n for n, in db.execute("SELECT seq FROM event WHERE checkpoint=1 ORDER BY seq")]
            assert checkpoints == list(range(0, count + 2, 128))
            assert len(counts) == count
        row.update(capture=stats(times), capture_ms=times, tiles=counts, archive_bytes=archive.stat().st_size,
                   checkpoints=checkpoints)
        for state in frames(archive):
            if state.seq == count + 1 or state.seq % 128 in (0, 1, 127):
                assert frame_at(archive, state.seq) == state
        assert state.seq == count + 1
    else:
        assert not list(directory.glob("*.artlab"))
        row.update(export=stats(exports), exports_ms=exports)
    print(directory.name, {k: v for k, v in row.items() if not isinstance(v, list)}, flush=True)
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, default=DEV)
    parser.add_argument("--benchmark", type=int, default=0, metavar="STROKES")
    args = parser.parse_args()
    exe = args.exe.resolve(strict=True)
    output = ROOT / "build/tests" / ("tile-history-" + uuid4().hex[:10])
    output.mkdir(parents=True)
    print("Testing", exe, "in", output, flush=True)
    report = {"exe": str(exe)}
    if args.benchmark:
        for enabled in (False, True):
            report["on" if enabled else "off"] = benchmark(exe, output, enabled, args.benchmark)
            (output / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    else:
        report["check"] = accuracy(exe, output)
        print(report["check"], flush=True)
        failed_writer(exe, output)
        report["failed_writer"] = "blocked editing, saved a separate KRA"
        (output / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
