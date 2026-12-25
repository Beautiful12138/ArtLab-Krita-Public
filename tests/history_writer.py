"""Stress the actual Qt/SQLite writer, then reopen a sample with the native reader."""

import argparse
from contextlib import closing
from io import BytesIO
import os
import sqlite3
import subprocess
from time import perf_counter
from uuid import uuid4

from PIL import Image

from artlab.recording.tile_history import frame_at, frames
from tests.tile_history import DEV, ROOT, session


def exercise(count, *, writer_only=False):
    output = ROOT / "build/tests" / ("history-writer-" + uuid4().hex[:10])
    output.mkdir(parents=True)
    print(output, flush=True)
    toolchain = ROOT / "build/T001/toolchain/llvm-mingw"
    prefix = DEV.parents[1]
    service = ROOT / "src/artlab/native/service"
    binary, archive = output / "history-writer.exe", output / "steps.artlab"
    include = prefix / "include"
    subprocess.run([toolchain / "bin/x86_64-w64-mingw32-clang++.exe", "-std=c++17", "-O2",
                    "-I" + str(service),
                    *(arg for p in (include, include / "QtCore", include / "QtSql") for arg in ("-isystem", p)),
                    ROOT / "tests/native/history_writer.cpp", service / "KisAgentTileStore.cpp",
                    "-L" + str(prefix / "lib"), "-lQt6Sql", "-lQt6Core", "-o", binary], check=True)
    env = dict(os.environ, QT_PLUGIN_PATH=str(prefix / "plugins"))
    env["PATH"] = os.pathsep.join((str(DEV.parent), str(toolchain / "x86_64-w64-mingw32/bin"), env["PATH"]))
    subprocess.run([binary, archive, str(count)], check=True, env=env)
    with closing(sqlite3.connect(archive.as_uri() + "?mode=ro", uri=True)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (7,)
        assert db.execute("SELECT max(depth) FROM block").fetchone() == (min(4, count),)
        assert db.execute("SELECT seq FROM kra_save ORDER BY seq").fetchall() == [(count,), (count + 1,)]
    for seq, frame in enumerate(frames(archive)):
        assert frame.seq == seq
        tiles = next(iter(frame.tiles.values()))
        if seq == count + 1:
            assert not tiles and frame.metadata["method"] == "session.begin"
            continue
        assert tiles[-1, 0][0] == min(seq, 5)
        block = tiles[0, 0]
        assert block == (seq.to_bytes(3, "little") + b"\xff") * (64 * 64)
    assert seq == count + 1 and frame_at(archive, seq) == frame
    print(count + 2, "verified steps,", archive.stat().st_size, "bytes", flush=True)
    if writer_only:
        return archive
    with session(DEV) as k:
        for step in sorted({0, 1, 127, 128, 129, 13521, count // 2, count - 1, count}):
            if step > count:
                continue
            start = perf_counter()
            k.call("doc_open", path=str(archive), history_step=step)
            elapsed = perf_counter() - start
            k.call("observe_canvas")
            with Image.open(BytesIO(k.images[0])) as image:
                assert image.convert("RGBA").tobytes() == (step.to_bytes(3, "big") + b"\xff") * (64 * 64)
            k.call("doc_close", force=True)
            print("Restored", step, "in", round(elapsed * 1000, 2), "ms", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=50000)
    parser.add_argument("--writer-only", action="store_true", help="Verify Qt output without starting Krita")
    args = parser.parse_args()
    exercise(args.count, writer_only=args.writer_only)
