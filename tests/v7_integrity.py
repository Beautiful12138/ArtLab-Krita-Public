"""Check the native v7 reader against Python on disposable Qt writer output."""

import argparse
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import shutil
import sqlite3

from artlab.protocol.messages import RpcError
from artlab.protocol.transport import JsonRpcClient
from artlab.recording.tile_history import frame_at
from artlab.session.config import Config
from tests.history_writer import exercise
from tests.tile_history import DEV, compare, session


def reject(client, path, step):
    try:
        frame_at(path, step)
    except ValueError:
        pass
    else:
        raise AssertionError(f"Python accepted {path.name} at {step}")
    try:
        client.call("document.open", dict(path=str(path), history_step=step))
    except RpcError as exc:
        assert exc.code == -32003, (path.name, exc.as_dict())
    else:
        raise AssertionError(f"Native reader accepted {path.name} at {step}")


def restore(k, path, step, *, live=False):
    frame = frame_at(path, step, allow_incomplete=live)
    result = k.call("doc_open", path=str(path), history_step=step, history_allow_incomplete=live)
    assert result["document"]["modified"] and not result["document"]["path"]
    # A flattened screenshot would miss the XOR chain at the negative tile index.
    copy = path.with_name(f"{path.stem}-{step}.kra")
    k.call("doc_save", path=str(copy), copy_only=True)
    compare(frame, copy)
    k.call("doc_close", force=True)
    return frame


def run(exe):
    source = exercise(129, writer_only=True)
    digest = sha256(source.read_bytes()).digest()
    wal = Path(str(source) + "-wal")
    assert not wal.exists() or not wal.stat().st_size
    clean = source.with_name("sealed.artlab")
    shutil.copyfile(source, clean)
    cases = [
        ("map-digest", 128, "UPDATE map SET hash=zeroblob(32) WHERE id=(SELECT map FROM checkpoint WHERE seq=128)"),
        ("missing-layer", 129, "DELETE FROM checkpoint WHERE seq=128"),
        ("empty-session", 130, "DELETE FROM checkpoint WHERE seq=130"),
        ("mixed-index", 128, "INSERT INTO tile SELECT 128,layer,x,y,block FROM tile WHERE seq=129"),
        ("wrong-depth", 4, "UPDATE block SET depth=3 WHERE depth=4"),
        ("bad-ancestor", 4, "UPDATE block SET hash=zeroblob(32) WHERE depth=2"),
        ("cycle", 4, "UPDATE block SET base=id WHERE depth=3"),
        ("missing-parent", 4, "DELETE FROM block WHERE depth=1"),
    ]
    with session(exe) as k:
        client = JsonRpcClient(Config.load(k.instance, endpoint="pipe://krita-agent-" + k.instance))
        k.call("doc_create", name="Unchanged", width=96, height=96)
        before = k.call("doc_info")
        for step in (4, 128, 129, 130):
            restore(k, clean, step)
        assert sha256(clean.read_bytes()).digest() == digest
        for name, step, sql in cases:
            path = source.with_name(name + ".artlab")
            shutil.copyfile(source, path)
            with closing(sqlite3.connect(path)) as db, db:
                assert db.execute(sql).rowcount == 1, name
            damaged = sha256(path.read_bytes()).digest()
            reject(client, path, step)
            assert sha256(path.read_bytes()).digest() == damaged
            assert k.call("doc_info") == before, name

        path = source.with_name("live.artlab")
        shutil.copyfile(source, path)
        with closing(sqlite3.connect(path)) as db:
            assert db.execute("PRAGMA journal_mode").fetchone() == ("wal",)
            db.execute("UPDATE status SET complete=0")
            db.commit()
            # Hold an uncommitted seal and a torn checkpoint. Both readers must
            # see only the committed, unsealed version, even in recovery mode.
            db.execute("UPDATE status SET complete=1")
            db.execute("DELETE FROM checkpoint WHERE seq=128")
            reject(client, path, 129)
            assert restore(k, path, 129, live=True) == frame_at(clean, 129)
            db.rollback()
            assert db.execute("SELECT complete FROM status").fetchall() == [(0,)]
        assert k.call("doc_info") == before
        k.call("doc_close", force=True)
    assert sha256(source.read_bytes()).digest() == digest
    print("Matched four sealed steps and one live step, rejected", len(cases),
          "damaged files and implicit live recovery. Original SHA-256", digest.hex(), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, default=DEV)
    executable = parser.parse_args().exe.resolve(strict=True)
    print("Testing", executable, flush=True)
    run(executable)
