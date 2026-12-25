"""Check the native capture reader without starting an image engine."""

from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import zlib

from artlab.recording.tile_history import frame_at, frames


def pack(data):
    return len(data).to_bytes(4, "big") + zlib.compress(data, 1)


class TileHistoryTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "sample.artlab"
        self.db = self.enterContext(closing(sqlite3.connect(self.path)))
        self.db.executescript("""
            PRAGMA user_version=5;
            CREATE TABLE status(complete);
            INSERT INTO status VALUES(1);
            CREATE TABLE event(seq INTEGER PRIMARY KEY,method,detail,capture_ns,checkpoint);
            CREATE TABLE tile(seq,layer,x,y,hash);
            CREATE TABLE block(hash,payload);
        """)
        self.blue = b"\xff\x00\x00\xff" * 4096
        key = sha256(self.blue).digest()
        self.db.execute("INSERT INTO block VALUES(?,?)", (key, pack(self.blue)))
        for seq, method in enumerate(("document.create", "input.stroke", "history.undo",
                                      "history.redo", "layer.delete", "history.undo")):
            layers = [] if seq == 4 else [{"uuid": "a", "default_pixel": "00000000"}]
            detail = pack(json.dumps(dict(method=method, layers=layers)).encode())
            self.db.execute("INSERT INTO event VALUES(?,?,?,0,?)", (seq, method, detail, int(seq in (0, 3))))
        self.db.executemany("INSERT INTO tile VALUES(?, 'a', -1, 2, ?)", [(1, key), (2, None), (3, key), (5, key)])
        self.db.commit()

    def test_linear_replay_and_removal(self):
        states = list(frames(self.path))
        self.assertEqual(states[1].tiles["a"][-1, 2], self.blue)
        self.assertEqual(states[2].tiles, {"a": {}})
        self.assertEqual(states[3].tiles, states[1].tiles)
        self.assertEqual(states[4].tiles, {})
        self.assertEqual(frame_at(self.path, 5), states[5])
        for n in (-1, 6):
            with self.assertRaises(IndexError):
                frame_at(self.path, n)

    def test_seek_skips_prior_events(self):
        self.db.execute("UPDATE event SET detail=NULL WHERE seq=1")
        self.db.commit()
        self.assertEqual(frame_at(self.path, 3).tiles["a"][-1, 2], self.blue)
        with self.assertRaises(ValueError):
            frame_at(self.path, 2)

    def test_incomplete_and_corrupt_capture(self):
        self.db.execute("UPDATE status SET complete=0")
        self.db.commit()
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            frame_at(self.path, 1)
        self.db.execute("UPDATE status SET complete=1")
        self.db.execute("UPDATE block SET payload=?", (pack(bytes(len(self.blue))),))
        self.db.commit()
        with self.assertRaisesRegex(ValueError, "Damaged"):
            frame_at(self.path, 1)
        self.db.execute("DELETE FROM block")
        self.db.commit()
        with self.assertRaises(ValueError):
            frame_at(self.path, 3)
