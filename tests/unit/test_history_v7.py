"""Exercise the v7 archive, including failure paths, without a running Krita."""

from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from struct import pack as binary
from tempfile import TemporaryDirectory
import unittest

from artlab.recording.archive import archive
from artlab.recording.bulk import history_analyze
from artlab.recording.history_inspect import history_inspect
from artlab.recording.tile_history import frame_at, frames
from tests.unit.test_history_video import layer
from tests.unit.test_tile_history import pack


INK, PAPER, MASK = (f"70000000-0000-4000-8000-{n:012d}" for n in range(1, 4))


class HistoryV7Tests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "v7.artlab"
        self.db = db = self.enterContext(closing(sqlite3.connect(self.path)))
        db.executescript("""
            PRAGMA user_version=7;
            PRAGMA journal_mode=WAL;
            CREATE TABLE status(complete INTEGER);
            INSERT INTO status VALUES(1);
            CREATE TABLE event(seq INTEGER PRIMARY KEY,method,detail,capture_ns,checkpoint);
            CREATE TABLE mark(seq INTEGER PRIMARY KEY,id TEXT UNIQUE,part TEXT);
            CREATE TABLE layer(id INTEGER PRIMARY KEY,uuid TEXT UNIQUE);
            CREATE TABLE tile(seq,layer,x,y,block,PRIMARY KEY(seq,layer,x,y)) WITHOUT ROWID;
            CREATE TABLE block(id INTEGER PRIMARY KEY,hash BLOB UNIQUE,payload BLOB,base,depth);
            CREATE TABLE map(id INTEGER PRIMARY KEY,hash BLOB UNIQUE,payload BLOB);
            CREATE TABLE checkpoint(seq,layer,map,PRIMARY KEY(seq,layer)) WITHOUT ROWID;
            CREATE TABLE resource(hash BLOB PRIMARY KEY,payload BLOB);
            CREATE TABLE kra_save(seq,sha256,PRIMARY KEY(seq,sha256));
        """)
        db.executemany("INSERT INTO layer VALUES(?,?)", enumerate((INK, PAPER, MASK), 1))
        self.pixels = {}
        for key in range(1, 6):
            raw = self.pixels[key] = bytes([key, 2, 5, 255]) * 4096
            base = key - 1 if key > 1 else None
            diff = bytes(a ^ b for a, b in zip(raw, self.pixels[base])) if base else raw
            db.execute("INSERT INTO block VALUES(?,?,?,?,?)", (key, sha256(raw).digest(), pack(diff), base, key - 1))
        self.coverage = bytes(range(256)) * 16
        db.execute("INSERT INTO block VALUES(6,?,?,NULL,0)", (sha256(self.coverage).digest(), pack(self.coverage)))
        for key, raw in enumerate((b"", binary("<iiQ", 0, 0, 6), binary("<iiQ", 0, 0, 5)), 1):
            db.execute("INSERT INTO map VALUES(?,?,?)", (key, sha256(raw).digest(), pack(raw) if raw else bytes(4)))
        db.executemany("INSERT INTO checkpoint VALUES(?,?,?)", [
            (0, 1, 1), (0, 2, 1), (0, 3, 2), (3, 1, 3), (3, 2, 1), (3, 3, 1)])
        db.executemany("INSERT INTO tile VALUES(?,?,?,?,?)", [
            (1, 1, -1, 3, 1), (1, 1, 0, 0, 1), (2, 1, -1, 3, None), (2, 1, 0, 0, 5),
            (2, 3, 0, 0, None), (4, 1, 0, 0, 3), (5, 1, 0, 0, None)])
        keys = []
        for data in (b"private-preset", b"private-samples", b"private-link"):
            key = sha256(data)
            db.execute("INSERT INTO resource VALUES(?,?)", (key.digest(), pack(data)))
            keys.append(key.hexdigest())
        brush = dict(capture="resolved", dispatch_mode="engine_stroke", deterministic=False, seed_mode="captured",
                     resource_sha256=keys, preset_sha256=keys[0], samples_sha256=keys[1], sample_source="json",
                     links=[dict(sha256=keys[2], filename="private-name")])
        layers = [layer(INK, name="Ink"), layer(PAPER, name="Paper", default_pixel="ffffffff", active=True),
                  dict(type="KisSelectionMask", uuid=MASK, alpha_default=0)]
        self.meta = []
        for seq, method in enumerate(("document.create", "input.stroke", "layer.update",
                                       "session.begin", "input.stroke", "history.undo")):
            meta = dict(method=method, layers=layers, params={}, width=64, height=64, snapshot_step=3 if seq >= 3 else 0)
            if seq == 0:
                meta.update(params=dict(width=64, height=64), session_id="a"*32, full_snapshot=True)
            if method == "session.begin":
                meta.update(session_id="b"*32, parent_step=2, kra_sha256="c"*64, full_snapshot=True)
                db.executemany("INSERT INTO kra_save VALUES(?,?)", [(2, "c"*64), (3, "c"*64)])
            if method == "input.stroke":
                params = dict(points=[dict(x=1, y=2), dict(x=3, y=4)], part="eye", size=4)
                meta.update(params=params, brush=brush, mark_layer=INK, mark_id=str(seq)*32)
                db.execute("INSERT INTO mark VALUES(?,?,?)", (seq, meta["mark_id"], "eye"))
            self.meta.append(meta)
            db.execute("INSERT INTO event VALUES(?,?,?,0,?)", (seq, method, pack(json.dumps(meta).encode()), seq in (0, 3)))
        db.commit()

    def test_checkpoint_seek_xor_empty_masks_and_live_commits(self):
        states = list(frames(self.path))
        self.assertEqual(states[0].alpha_tiles[MASK], {(0, 0): self.coverage})
        self.assertEqual(states[1].tiles[INK][-1, 3], self.pixels[1])
        self.assertEqual(states[2].tiles[INK], {(0, 0): self.pixels[5]})
        self.assertEqual(states[3].alpha_tiles[MASK], {})
        self.assertEqual(states[3].tiles, states[2].tiles)
        self.assertEqual(states[5].tiles[INK], {})
        self.assertEqual(frame_at(self.path, 4), states[4])
        self.db.execute("UPDATE status SET complete=0")
        self.db.commit()
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            frame_at(self.path, 3)
        with closing(frames(self.path, start=3, allow_incomplete=True)) as stream:
            self.assertEqual(next(stream), states[3])
            self.db.execute("UPDATE event SET detail=NULL WHERE seq IN (1,5)")
            self.db.commit()
            self.assertEqual(list(stream), states[4:])
        self.assertEqual(frame_at(self.path, 4, allow_incomplete=True), states[4])
        with self.assertRaises(ValueError):
            frame_at(self.path, 5, allow_incomplete=True)

    def test_directory_stroke_and_one_continuous_movie(self):
        boundary, = history_inspect(self.path, method="session.begin")["events"]
        self.assertEqual((boundary["session_id"], boundary["parent_step"], boundary["kra_sha256"]),
                         ("b"*32, 2, "c"*64))
        self.assertEqual([r["step"] for r in history_inspect(self.path, part="eye")["events"]], [1, 4])
        stroke = history_inspect(self.path, stroke_step=4)
        self.assertEqual(stroke["brush"]["resource_count"], 3)
        self.assertFalse(stroke["brush"]["deterministic"])
        self.assertNotIn("private-", json.dumps(stroke))
        self.assertEqual(history_analyze(self.path)["layers"][0]["strokes"], 2)
        self.assertEqual([r["step"] for r in archive("query", self.path, query="eye")["steps"]], [1, 4])
        output = self.root / "edit"
        archive("replay", self.path, output)
        manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(len(manifest["histories"]), 1)
        self.assertTrue(manifest["histories"][0]["video"]["verified"])
        steps = manifest["steps"]
        self.assertEqual(steps[3]["parent_step"], 2)
        self.assertNotIn("completion_frame", steps[3])
        self.assertEqual(steps[1]["clip"], steps[4]["clip"])
        self.assertLess(steps[1]["completion_frame"], steps[4]["completion_frame"])
        self.assertEqual(steps[4]["layer_id"], INK)
        self.assertNotIn("private-", json.dumps(manifest))

    def test_versions_page_unique_steps_within_and_across_sessions(self):
        self.db.executemany("INSERT INTO kra_save VALUES(?,?)", [(2, "d"*64), (5, "f"*64), (5, "e"*64)])
        self.db.commit()
        first = history_inspect(self.path, versions=True, limit=2)
        self.assertEqual(first["next_step"], 3)
        self.assertEqual([r["step"] for r in first["versions"]], [0, 2])
        self.assertEqual(first["versions"][1]["kra_sha256"], ["c"*64, "d"*64])
        self.assertFalse(any(r["can_resume"] for r in first["versions"]))
        second = history_inspect(self.path, versions=True, from_step=first["next_step"], limit=2)
        self.assertIsNone(second["next_step"])
        self.assertEqual([r["step"] for r in second["versions"]], [3, 5])
        self.assertFalse(second["versions"][0]["can_resume"])
        middle = history_inspect(self.path, versions=True, from_step=4)
        self.assertEqual(middle["versions"], [dict(step=5, method="history.undo", session_start=3,
                                                   session_id="b"*32, parent_step=2, can_resume=True,
                                                   kra_sha256=["e"*64, "f"*64])])
        self.assertEqual(history_inspect(self.path, versions=True, from_step=6)["versions"], [])
        self.db.execute("UPDATE status SET complete=0")
        self.db.commit()
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            history_inspect(self.path, versions=True)
        live = history_inspect(self.path, versions=True, history_allow_incomplete=True)
        self.assertFalse(any(r["can_resume"] for r in live["versions"]))

    def test_versions_no_head_save_and_invalid_requests(self):
        self.assertFalse(any(r["can_resume"] for r in history_inspect(self.path, versions=True)["versions"]))
        for options in (dict(method="session.begin"), dict(stroke_step=1), dict(history_step=0), dict(limit=0),
                        dict(part="eye"), dict(mark_id="1"*32), dict(from_step=-1), dict(exe="krita.exe")):
            with self.subTest(options=options), self.assertRaises(ValueError):
                history_inspect(self.path, versions=True, **options)
        self.db.execute("INSERT INTO kra_save VALUES(5, 'bad')")
        self.db.commit()
        with self.assertRaisesRegex(ValueError, "digest"):
            history_inspect(self.path, versions=True)
        self.db.execute("PRAGMA user_version=6")
        self.db.commit()
        with self.assertRaisesRegex(ValueError, "v7"):
            history_inspect(self.path, versions=True)

    def test_missing_or_damaged_brush_data_blocks_detail_but_not_pixel_recovery(self):
        brush = self.meta[4]["brush"]
        for key in brush["resource_sha256"]:
            shortened = dict(brush, resource_sha256=[other for other in brush["resource_sha256"] if other != key])
            detail = pack(json.dumps(dict(self.meta[4], brush=shortened)).encode())
            self.db.execute("UPDATE event SET detail=? WHERE seq=4", (detail,))
            self.db.commit()
            with self.assertRaisesRegex(ValueError, "resource"):
                history_inspect(self.path, stroke_step=4)
        self.db.execute("UPDATE resource SET payload=?", (pack(b"corrupt"),))
        self.db.commit()
        with self.assertRaisesRegex(ValueError, "Damaged"):
            history_inspect(self.path, stroke_step=1)
        self.assertEqual(frame_at(self.path, 4).tiles[INK][0, 0], self.pixels[3])

    def test_invalid_chain_maps_layer_and_session(self):
        cases = [
            ("UPDATE block SET depth=5 WHERE id=5", ()),
            ("UPDATE block SET depth=2 WHERE id=5", ()),
            ("UPDATE block SET base=5 WHERE id=5", ()),
            ("UPDATE block SET hash=zeroblob(32) WHERE id=1", ()),
            ("UPDATE block SET base=1 WHERE id=1", ()),
            ("DELETE FROM block WHERE id=2", ()),
            ("UPDATE map SET hash=zeroblob(32) WHERE id=3", ()),
            ("UPDATE checkpoint SET map=2 WHERE seq=3 AND layer=1", ()),
            ("DELETE FROM checkpoint WHERE seq=3 AND layer=2", ()),
            ("INSERT INTO tile VALUES(3,1,0,0,1)", ()),
            ("UPDATE tile SET layer=4 WHERE seq=4", ()),
            ("UPDATE tile SET x=-32767 WHERE seq=4", ()),
            ("UPDATE tile SET block=NULL,x=6 WHERE seq=4", ()),
        ]
        for raw in (b"bad", binary("<iiQ", 0, 0, 5)*2, binary("<iiQ", 0, 0, 2**63),
                    binary("<iiQ", -32767, 0, 5), binary("<iiQiiQ", 1, 0, 5, 0, 0, 5)):
            cases.append(("UPDATE map SET hash=?,payload=? WHERE id=3", (sha256(raw).digest(), pack(raw))))
        for change in (dict(parent_step=1), dict(full_snapshot=False), dict(snapshot_step=0)):
            detail = pack(json.dumps(self.meta[3] | change).encode())
            cases.append(("UPDATE event SET detail=? WHERE seq=3", (detail,)))
        for i, (sql, args) in enumerate(cases):
            path = self.root / f"broken-{i}.artlab"
            with self.subTest(sql=sql, case=i), closing(sqlite3.connect(path)) as db:
                self.db.backup(db)
                db.execute(sql, args)
                db.commit()
                with self.assertRaises(ValueError):
                    frame_at(path, 4)
