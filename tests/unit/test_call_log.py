"""The creation index must never retain raw payloads or affect brush outcomes."""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

from artlab.adapters.cli import run
from artlab.painting.tools import PaintingTools
from artlab.protocol.messages import RpcError
from artlab.recording.call_log import read_log
from artlab.session.config import Config


BINDING = "a"*32+"."+"b"*32
MARK = {"points": [{"x": 555, "y": 888, "pressure": .31415926}]}


class CallLogTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.archive = self.root / "private.artlab"
        self.path = self.root / "private.calls.jsonl"
        self.db = self.enterContext(closing(sqlite3.connect(self.archive)))
        self.db.executescript("""
            PRAGMA user_version=6;
            PRAGMA journal_mode=WAL;
            CREATE TABLE status(complete INTEGER);
            INSERT INTO status VALUES(0);
            CREATE TABLE event(seq INTEGER PRIMARY KEY,method TEXT);
            INSERT INTO event VALUES(0,'document.create');
        """)
        self.tools = self.enterContext(closing(PaintingTools(Config.load())))
        self.tools.sessions = Mock()
        self.tools.sessions.execute.return_value = {"history": {"enabled": True, "path": str(self.archive)}}
        self.dispatch = self.enterContext(patch.object(self.tools, "_dispatch", return_value={"ok": True}))

    def log(self, action, **kw):
        return self.tools.call("krita_call_log", dict(action=action, **kw))

    def append(self, method):
        with self.db:
            self.db.execute("INSERT INTO event(method) VALUES(?)", (method,))

    def test_wait_for_slow_initial_checkpoint(self):
        with patch("artlab.recording.call_log.time.sleep"), patch(
                "artlab.recording.call_log._snapshot", side_effect=[(None, [], False)] * 30 + [(0, [], False)]):
            self.assertTrue(self.log("start", binding=BINDING)["enabled"])

    def test_wait_for_continued_session_instead_of_linking_to_sealed_parent(self):
        self.tools.sessions.execute.return_value["history"]["first_step"] = 8
        with patch("artlab.recording.call_log.time.sleep"), patch(
                "artlab.recording.call_log._snapshot", side_effect=[(7, [], True), (8, [], False)]):
            self.assertTrue(self.log("start", binding=BINDING)["enabled"])
        self.log("stop", binding=BINDING)
        self.assertEqual(read_log(self.path, include_header=True)["header"]["start_step"], 8)

    def test_off_by_default_and_read_after_close_without_credentials(self):
        self.tools.call("krita_study_canvas", {"binding": BINDING})
        self.assertFalse(self.path.exists())
        self.assertFalse(self.log("status", binding=BINDING)["enabled"])
        self.log("start", binding=BINDING)
        rect = dict(x=10, y=20, width=30, height=40)
        self.dispatch.return_value = {"base64": "raw-figure", "url": "raw-url", "reference_id": "raw-id"}
        self.tools.call("krita_study_canvas", dict(binding=BINDING, crop_rect=rect, views=[{"mirror": True}],
                                                  layer_name="never-copy", out_image="absolute-path.png"))
        self.tools.call("krita_study_canvas", {"session_id": "elsewhere"})
        self.tools.call("krita_study_canvas", {"binding": "c"*32+"."+"d"*32})
        self.assertEqual(self.log("stop", binding=BINDING)["calls"], 1)
        self.tools.call("krita_study_canvas", {"binding": BINDING})
        text = self.path.read_text(encoding="utf-8")
        for forbidden in ("base64", "url", "raw-", BINDING, "private", "never-copy", "absolute-path"):
            self.assertNotIn(forbidden, text)
        rows = run(["call-log", "--action", "read", "--path", str(self.path)])["calls"]
        self.assertEqual(len(rows), 1)
        self.assertGreaterEqual(rows[0]["offset_ms"], 0)
        self.assertEqual((rows[0]["at_step"], rows[0]["crop_rect"], rows[0]["views"]), (0, rect, [{"mirror": True}]))
        with self.assertRaises(FileExistsError):
            self.log("start", binding=BINDING, path=str(self.path))
        self.assertEqual(self.path.read_text(encoding="utf-8"), text)
        resumed = self.log("start", binding=BINDING)
        self.assertNotEqual(resumed["path"], str(self.path))

    def test_handback_keeps_log_only_for_the_same_live_archive(self):
        new = "a"*32 + "." + "e"*32
        target = dict(action="resume", run_id="a"*32, view_id="c"*32, connection_id="d"*32)
        self.log("start", binding=BINDING)
        response = {"binding": new, "history": {"path": "different.artlab"}}
        self.dispatch.return_value = response
        self.tools.call("krita_foreground", target)
        self.assertFalse(self.log("status", binding=new)["enabled"])
        response["history"]["path"] = str(self.archive)
        self.tools.call("krita_foreground", target)
        self.assertTrue(self.log("status", binding=new)["enabled"])
        self.assertFalse(self.log("status", binding=BINDING)["enabled"])

    def test_foreground_creation_matches_the_stroke_target_without_storing_identity(self):
        uid = "{aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee}"
        def send(name, args):
            if name == "krita_layer_create":
                self.append("layer.create")
                return {"layer": {"uuid": uid}}
            self.append("input.stroke")
            return {"completed": 1}
        self.dispatch.side_effect = send
        self.log("start", binding=BINDING)
        self.tools.call("krita_layer_create", dict(binding=BINDING, name="private"))
        self.tools.call("krita_stroke_batch", dict(binding=BINDING, target_uuid=uid, strokes=[MARK]))
        created, batch = read_log(self.path)["calls"]
        self.assertGreaterEqual(batch["offset_ms"], created["offset_ms"] + created["ms"] - .02)
        self.assertEqual(created["layer_key"], batch["layer_key"])
        self.assertNotIn(uid, self.path.read_text(encoding="utf-8"))

    def test_batch_read_and_partial_confirmation(self):
        route = dict(session_id="test")
        self.log("start", **route)
        def send(name, args):
            self.append("input.stroke")
            if len(args["strokes"]) == 2:
                raise RpcError(-32004, "private pause text", {"completed": 1, "cause": "private"})
            return dict(completed=1)
        self.dispatch.side_effect = send
        self.tools.call("krita_stroke_batch", dict(**route, target_layer="private", strokes=[MARK]))
        with self.assertRaises(RpcError):
            self.tools.call("krita_stroke_batch", dict(**route, target_layer="private", strokes=[MARK]*2))
        self.assertEqual(self.dispatch.call_count, 2)
        self.dispatch.side_effect = None
        self.tools.call("krita_doc_close", route)
        self.assertFalse(self.log("status", **route)["enabled"])
        page = read_log(self.path, limit=1)
        self.assertEqual(page["calls"][0]["first_step"], 1)
        self.assertEqual(page["next_call"], 2)
        item, = read_log(self.path, from_call=page["next_call"], filter_tool="krita_stroke_batch", history_step=2)["calls"]
        self.assertEqual((item["ok"], item["requested"], item["completed"], item["last_step"]), (False, 2, 1, 2))
        for field in ("private", "points", "31415926", "target_layer"):
            self.assertNotIn(field, self.path.read_text(encoding="utf-8"))

    def test_no_claim_after_external_edit_or_overlapping_calls(self):
        self.log("start", binding=BINDING)
        def nested(name, args):
            if name == "krita_study_canvas":
                self.tools.call("krita_layer_list", args)
            return {}
        self.dispatch.side_effect = nested
        self.tools.call("krita_study_canvas", {"binding": BINDING})
        self.assertTrue(all(r["unlinked"] for r in read_log(self.path)["calls"]))
        self.log("stop", binding=BINDING)
        other = self.root / "second.calls.jsonl"
        self.log("start", binding=BINDING, path=str(other))
        self.append("layer.create")
        self.tools.call("krita_layer_list", {"binding": BINDING})
        self.assertTrue(read_log(other)["calls"][0]["unlinked"])
        self.tools.call("krita_layer_list", {"binding": BINDING})
        self.assertEqual(read_log(other)["calls"][1]["at_step"], 1)

    def test_log_error_never_retries_or_fails_the_operation(self):
        self.log("start", binding=BINDING)
        with patch("artlab.recording.call_log._Log._append", side_effect=OSError("full")):
            result = self.tools.call("krita_study_canvas", dict(binding=BINDING))
        self.assertTrue(result["ok"])
        self.assertEqual(self.dispatch.call_count, 1)
        self.assertEqual(self.log("status", binding=BINDING)["error"], "OSError")
        self.tools.call("krita_foreground", dict(action="detach", binding=BINDING))
        self.assertEqual(self.log("status", binding=BINDING), {"enabled": False})

    def test_incomplete_tail_and_invalid_combinations(self):
        for kw in ({}, dict(binding=BINDING, session_id="wrong"), dict(binding=BINDING, limit=2),
                   dict(binding=BINDING, path=str(self.root/"file.png"))):
            with self.assertRaises(ValueError):
                self.log("start", **kw)
        with self.assertRaises(ValueError):
            self.log("read", binding=BINDING, path=str(self.path))
        self.log("start", binding=BINDING)
        self.log("stop", binding=BINDING)
        with self.path.open("ab") as stream:
            stream.write(b'{"call":1')
        self.assertTrue(read_log(self.path)["incomplete_tail"])
        with self.assertRaises(ValueError):
            run(["call-log", "--action", "start", "--session-id", "bad"])
