"""Exercise aggregate metadata and export safety without a live application."""

from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

from artlab.protocol.messages import RpcError
from artlab.recording.bulk import export_batch, history_analyze, history_export
from tests.unit.test_history_inspect import Projection
from tests.unit.test_tile_history import pack


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.path = root / "source.artlab"
        self.output = root / "frames"
        self.db = self.enterContext(closing(sqlite3.connect(self.path)))
        self.db.executescript("""
            PRAGMA user_version=6;
            CREATE TABLE status(complete INTEGER);
            INSERT INTO status VALUES(1);
            CREATE TABLE event(seq INTEGER PRIMARY KEY,method TEXT,detail BLOB);
        """)
        for seq, (method, params) in enumerate([
            ("document.create", {}), ("input.stroke", {"target_uuid": "{A}", "preset_name": "Brush"}),
            ("input.stroke", {"target_layer": "新名"}), ("history.undo", {}), ("artist.edit", {}),
        ]):
            layers = [dict(uuid="a", name="Ink" if seq < 2 else "新名", type="KisPaintLayer")]
            if seq >= 3:
                layers = [dict(uuid="b", name="新名")]
            data = dict(method=method, layers=layers, params=params)
            self.db.execute("INSERT INTO event VALUES(?,?,?)", (seq, method, pack(json.dumps(data).encode())))
        self.db.commit()
        self.instance = self.enterContext(patch("artlab.recording.bulk._instance"))
        self.client = Projection()
        self.instance.return_value.__enter__.return_value = self.client, 7

    def test_event_statistics_do_not_read_tile_data_or_merge_identical_names(self):
        for version in (4, 5, 6):
            self.db.execute(f"PRAGMA user_version={version}")
            result = history_analyze(self.path)
            self.assertEqual(result["events"], 5)
            self.assertEqual(result["methods"]["artist.edit"], 1)
            self.assertEqual(result["strokes"], 2)
            self.assertEqual(result["implicit_preset_strokes"], 1)
            self.assertEqual(result["presets"], {"Brush": 1})
            self.assertEqual([layer["strokes"] for layer in result["layers"]], [2, 0])
            self.assertEqual([layer["last_step"] for layer in result["layers"]], [2, 4])
            self.assertEqual(result["layers"][0]["name"], "新名")
        self.instance.assert_not_called()

    def test_steps_in_input_order_one_process_no_overwrites(self):
        old = sha256(self.path.read_bytes()).digest()
        result = history_export(self.path, self.output, steps="3-4, 0,3,1-2", max_side=64)
        self.assertEqual([row["step"] for row in result["files"]], [3, 4, 0, 1, 2])
        self.assertEqual(result["completed"], 5)
        self.assertEqual([v["history_step"] for v in self.client.opens], [3, 4, 0, 1, 2])
        for row in result["files"]:
            with Image.open(row["path"]) as image:
                self.assertEqual(image.size, (64, 32))
        self.assertEqual(old, sha256(self.path.read_bytes()).digest())
        with self.assertRaises(FileExistsError):
            history_export(self.path, self.output, steps="0-1")
        self.instance.assert_called_once()

    def test_invalid_png_keeps_prior_exports_in_error_report(self):
        with patch("PIL.PngImagePlugin.PngImageFile.verify", side_effect=[None, SyntaxError("bad CRC")]):
            with self.assertRaises(RpcError) as failure:
                history_export(self.path, self.output, steps="0,1")
        result = failure.exception.data
        self.assertEqual(result["completed"], 1)
        self.assertEqual(result["files"][0]["step"], 0)
        self.assertTrue(Path(result["files"][0]["path"]).is_file())
        self.assertFalse((self.output / "step-000001.png").exists())

    def test_reject_bad_steps_and_uncommitted_reads_before_output(self):
        for value in ("3-1", "0-3000000000", "1,-1", "", "3,,1", "0,5"):
            with self.assertRaises(ValueError):
                history_export(self.path, self.output, steps=value)
        self.db.execute("UPDATE status SET complete=0")
        self.db.commit()
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            history_analyze(self.path)
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            history_export(self.path, self.output, steps="0")
        self.assertFalse(self.output.exists())
        self.instance.assert_not_called()
        self.assertFalse(history_analyze(self.path, history_allow_incomplete=True)["complete"])
        history_export(self.path, self.output, steps="0", history_allow_incomplete=True)
        self.assertTrue(self.client.opens[0]["history_allow_incomplete"])
        self.db.execute("DELETE FROM event WHERE seq=2")
        self.db.commit()
        with self.assertRaisesRegex(ValueError, "[Dd]iscontinuous"):
            history_analyze(self.path, history_allow_incomplete=True)
        with self.assertRaisesRegex(ValueError, "[Dd]iscontinuous"):
            history_export(self.path, self.output, steps="0-4", history_allow_incomplete=True)


class Canvas:
    def __init__(self):
        self.exports = []
        self.run_id = "first"
        self.generation = 1
        self.revision = 0
        self.paused = False
        self.on_export = lambda: None

    def call(self, name, args):
        if name == "krita_foreground":
            return dict(paused=self.paused, connected=True)
        if name in ("krita_observe_canvas", "krita_ping"):
            return dict(document_generation=self.generation, frame_revision=self.revision, run_id=self.run_id)
        if name == "krita_doc_info":
            return dict(mode="paint", layers=[dict(name=n) for n in ["Ink", "../纸:*", "A", "A"]])
        if name != "krita_export":
            raise AssertionError(name)
        self.exports.append(args)
        Image.new("RGBA", (96, 48), (34, 72, 18, 128)).save(args["path"])
        self.on_export()


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory())) / "output"
        self.canvas = Canvas()

    def test_layer_names_are_data_and_source_is_read_once_per_layer(self):
        result = export_batch(self.canvas, self.folder, session_id="default",
                              layers=["Ink", "../纸:*"], sizes=[96, 72, 120])
        self.assertEqual(len(self.canvas.exports), 2)
        self.assertEqual(result["completed"], 6)
        self.assertEqual([r["width"] for r in result["files"]], [96, 72, 120]*2)
        for row in result["files"]:
            path = Path(row["path"])
            self.assertEqual(path.parent, self.folder)
            with Image.open(path) as image:
                self.assertEqual(image.size, (row["width"], row["width"]//2))
                self.assertEqual(image.getpixel((1, 1))[3], 128)

    def test_invalid_routes_layers_and_existing_outputs_do_not_export(self):
        for args in ({}, dict(binding="test", session_id="test"), dict(session_id="test", sizes=[0]),
                     dict(session_id="test", sizes=[64, 64])):
            with self.assertRaises(ValueError):
                export_batch(self.canvas, self.folder, **args)
        for layers in (["Ink", "Missing"], ["A"]):
            with self.assertRaisesRegex(RpcError, "ambiguous"):
                export_batch(self.canvas, self.folder, session_id="test", layers=layers)
        previous = self.folder / "canvas-96.png"
        previous.write_bytes(b"Original")
        with self.assertRaises(FileExistsError):
            export_batch(self.canvas, self.folder, session_id="test", sizes=[24, 96])
        self.assertEqual(previous.read_bytes(), b"Original")
        self.assertEqual(self.canvas.exports, [])

    def test_conflict_after_preflight_keeps_progress(self):
        dest = self.folder / "canvas-16.png"
        self.canvas.on_export = lambda: dest.write_bytes(b"Original")
        with self.assertRaises(RpcError) as error:
            export_batch(self.canvas, self.folder, session_id="test", sizes=[8, 16, 32])
        self.assertEqual(error.exception.data["completed"], 1)
        self.assertEqual(dest.read_bytes(), b"Original")
        self.assertTrue(Path(error.exception.data["files"][0]["path"]).is_file())
        self.assertFalse((self.folder / "canvas-32.png").exists())

    def test_stop_or_change_during_capture_blocks_publication(self):
        for field in ("generation", "revision", "paused", "run_id"):
            self.canvas = Canvas()
            self.canvas.on_export = lambda: setattr(self.canvas, field, 2)
            route = {"session_id": "test"} if field == "run_id" else {"binding": "active"}
            with self.assertRaises(RpcError) as stopped:
                export_batch(self.canvas, self.folder, layers=["Ink", "../纸:*"], **route)
            self.assertEqual(stopped.exception.code, -32004)
            self.assertEqual(stopped.exception.data["completed"], 0)
            self.assertEqual(len(self.canvas.exports), 1)
            self.assertFalse(list(self.folder.iterdir()))
