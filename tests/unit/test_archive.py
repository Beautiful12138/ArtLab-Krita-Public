"""Independent records, attachment integrity, search and publish boundaries."""
import base64
from contextlib import closing
from io import BytesIO
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
import zlib

from PIL import Image

from artlab.adapters.cli import run
from artlab.painting.tools import PaintingTools
from artlab.recording.call_log import read_log
from artlab.session.config import Config

BINDING = "8"*32 + "." + "b"*32


def packed(method, params):
    payload = json.dumps(dict(method=method, params=params, layers=[
        dict(name="=眼尾", uuid="{eye}", active=True)])).encode()
    return len(payload).to_bytes(4, "big") + zlib.compress(payload)


def history(path, label="sample", *, sealed=False):
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            PRAGMA user_version=6;
            PRAGMA journal_mode=WAL;
            CREATE TABLE status (complete INTEGER);
            CREATE TABLE event(seq INTEGER PRIMARY KEY, method TEXT, detail BLOB);
        """)
        db.execute("INSERT INTO status VALUES (?)", (int(sealed),))
        db.execute("INSERT INTO event VALUES (0, 'document.create', ?)",
                   (packed("document.create", dict(name=label)),))


def seal(path):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE status SET complete=1")


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "work.artlab"
        history(self.path)
        out = BytesIO()
        Image.new("RGB", (12, 10), "#1111FF").save(out, format="PNG")
        self.raw = out.getvalue()
        self.png = dict(mimeType="image/png", base64=base64.b64encode(self.raw).decode(),
                        panels=[dict(mode="color", area=dict(x=1, y=2, width=12, height=10))],
                        reference_id="danger-private", url="local-only")
        self.tools = self.enterContext(closing(PaintingTools(Config.load())))
        self.tools.sessions = Mock()
        self.tools.sessions.execute.return_value = {"history": {"enabled": True, "path": str(self.path)}}
        self.send = self.enterContext(patch.object(self.tools, "_dispatch", return_value=self.png))

    def call(self, tool="study_canvas", **kwargs):
        return self.tools.call("krita_" + tool, dict(binding=BINDING, **kwargs))

    def log(self, action, **kwargs):
        return self.call("call_log", action=action, **kwargs)

    def start(self, **kwargs):
        record = self.log("start", mode="full", **kwargs)
        self.directory = Path(record["observations"]["directory"])
        self.logfile = Path(record["path"])

    def finish(self):
        self.log("stop")
        seal(self.path)

    def test_dedup_geometry_and_explicit_notes(self):
        self.start()
        self.call(views=[dict(mirror=True)], layer_name="never-save")
        self.send.return_value = dict(canvas=self.png, completed=1)
        self.call("stroke_batch", target_uuid="{aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa}",
                  strokes=[dict(points=[dict(x=1, y=1)])], study=dict(max_side=128))
        annotation = self.log("note", call=1, text="接触处 <script> & 局部", kind="feedback")
        self.assertEqual(annotation["step"], 0)
        self.assertIsNone(self.log("note", call=2, text="未关联")["step"])
        for kwargs in [dict(text=""), dict(text=" "), dict(text="x", call=3),
                       dict(text="x", history_step=1), dict(text="x", history_step=0, call=2),
                       dict(text="x", filter_tool="tool")]:
            with self.assertRaises(ValueError):
                self.log("note", **kwargs)
        self.finish()
        self.assertEqual(len(list(self.directory.rglob("*.png"))), 1)
        for data in (self.logfile.read_bytes(), (self.directory / "index.sqlite").read_bytes()):
            for key in ("danger-private", "never-save", BINDING, "local-only", "base64", "iVBOR", str(self.root)):
                self.assertNotIn(key.encode(), data)
        self.assertNotIn("接触", self.logfile.read_text(encoding="utf-8"))
        dest = self.root / "edit"
        run(["archive", "materials", str(self.root), str(dest)])
        self.assertFalse(Path(str(self.path)+"-shm").exists())
        rows = json.loads((dest / "manifest.json").read_text(encoding="utf-8"))["calls"]
        self.assertEqual(rows[0]["image"], rows[1]["image"])
        self.assertTrue(rows[0]["details"]["request"]["views"][0]["mirror"])
        self.assertTrue(rows[1]["unlinked"])
        html = (dest / "index.html").read_text(encoding="utf-8")
        self.assertIn("&lt;script&gt;", html)
        self.assertNotIn("<script>", html)
        self.assertNotIn(str(self.root), html)
        self.assertEqual((dest / rows[0]["image"]).read_bytes(), self.raw)
        results = run(["archive", "query", str(self.path), "--query", "接触"])
        self.assertEqual(results["observations"][0]["call"], 1)
        self.assertEqual(results["notes"][0]["kind"], "feedback")
        zero = run(["archive", "query", str(self.path), "--from-step", "0"])
        self.assertEqual([r["call"] for r in zero["observations"]], [1])
        with self.assertRaises(FileExistsError):
            run(["archive", "materials", str(self.root), str(dest)])

    def test_temporary_layer_properties_are_indexed_without_names(self):
        self.start()
        properties = dict(visible=False, opacity=0, blend_mode="hard mix")
        view = dict(overrides=[dict(properties, layer_name="private-ink")])
        self.send.return_value = self.png | dict(panels=[dict(view, mode="color")])
        self.call(views=[view])
        self.call("review_canvas", reference_path="private-reference", layer_views=[view])
        self.finish()
        for blob in (self.logfile.read_bytes(), (self.directory / "index.sqlite").read_bytes()):
            self.assertNotIn(b"private-ink", blob)
            self.assertNotIn(b"private-reference", blob)
        dest = self.root / "edit"
        run(["archive", "materials", str(self.root), str(dest)])
        rows = json.loads((dest / "manifest.json").read_text(encoding="utf-8"))["calls"]
        for row, key in zip(rows, ("views", "layer_views"), strict=True):
            self.assertEqual(row[key], [dict(override_count=1)])
            details = row["details"]
            changes = details["request"][key][0]["overrides"]
            self.assertEqual(changes, details["image"]["panels"][0]["overrides"])
            self.assertRegex(changes[0].pop("layer_key"), "^[a-f0-9]{12}$")
            self.assertEqual(changes, [properties])

    def test_reconnect_and_trial_export(self):
        self.start()
        self.call()
        first = self.directory
        self.log("stop")
        self.start()
        self.assertNotEqual(first, self.directory)
        variants = [dict(size=3, opacity=.8), dict(color="#ffaacc")]
        self.call("brush_preview", crop_rect=dict(x=1, y=2, width=10, height=10),
                  points=[dict(x=1, y=2)], variants=variants, size=4)
        self.log("note", text="internal only")
        self.finish()
        dest = self.root / "proof"
        run(["archive", "experiments", str(self.root), str(dest)])
        proof, = json.loads((dest / "experiments.json").read_text(encoding="utf-8"))
        self.assertEqual(proof["details"]["proof"]["variants"], variants)
        self.assertEqual((proof["session"], proof["call"]), (2, 1))
        self.assertNotIn("internal only", (dest / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(len(run(["archive", "query", str(self.root)])["observations"]), 2)

    def test_stored_preview_and_mask_are_independent_of_the_client_files(self):
        self.start()
        preview = self.root / "temporary.png"
        preview.write_bytes(self.raw)
        self.send.return_value = {"path": str(preview)}
        self.call("observe_canvas", out_image=str(preview), show_rulers=True, grid_step_px=50)
        preview.unlink()
        self.send.return_value = self.png
        self.call("layer_mask", action="observe", target_uuid="{aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa}")
        self.finish()
        dest = self.root / "views"
        report = run(["archive", "observations", str(self.path), str(dest)])
        self.assertEqual(report["available"], 2)
        self.assertEqual(len(list(dest.rglob("*.png"))), 1)
        files = (dest / "manifest.json").read_text(encoding="utf-8")
        self.assertNotIn("temporary.png", files)
        first, second = json.loads(files)["observations"]
        self.assertEqual(first["details"]["request"]["grid_step_px"], 50)
        self.assertTrue(second["mask_observation"])

    def test_index_write_failure_does_not_leave_unindexed_new_image(self):
        self.start()
        with closing(sqlite3.connect(self.directory / "index.sqlite")) as db, db:
            db.execute("DROP TABLE observation")
        self.assertEqual(self.call(), self.png)
        self.assertEqual(self.log("status")["observations"]["failures"], 1)
        self.assertFalse(list(self.directory.rglob("*.png")))
        self.finish()

    def test_failed_attachment_never_retries_or_hides_other_records(self):
        self.start()
        with patch("artlab.recording.observations.Observations.capture", side_effect=OSError("secret")):
            self.assertEqual(self.call(), self.png)
        self.assertEqual(self.send.call_count, 1)
        self.assertTrue(self.log("status")["enabled"])
        self.assertEqual(self.log("status")["observations"]["failures"], 1)
        self.call()
        self.finish()
        self.assertNotIn("secret", self.logfile.read_text())
        self.assertEqual([c["attachment"] for c in read_log(self.logfile)["calls"]], ["missing", "observation"])
        stats = run(["archive", "statistics", str(self.path)])["statistics"]
        self.assertEqual(stats["images"], dict(available=1, missing=1))
        image = next(self.directory.rglob("*.png"))
        image.write_bytes(b"damaged")
        dest = self.root / "views"
        result = run(["archive", "observations", str(self.path), str(dest)])
        self.assertEqual(result["available"], 0)
        self.assertFalse(list(dest.rglob("*.png")))
        (self.directory / "index.sqlite").write_bytes(b"damaged")
        query = run(["archive", "query", str(self.path)])
        self.assertTrue(query["histories"][0]["warnings"])
        self.assertTrue(all(r["status"] == "missing" for r in query["observations"]))

    def test_bad_identity_and_explicit_path(self):
        self.start(path=str(self.root / "custom.calls.jsonl"))
        self.call()
        self.finish()
        other = self.root / "other.artlab"
        history(other, label="different", sealed=True)
        with self.assertRaises(ValueError):
            run(["archive", "query", str(other), "--log", str(self.logfile)])
        with self.assertRaises(ValueError):
            run(["archive", "query", str(self.root), "--log", str(self.logfile)])
        data = run(["archive", "query", str(self.path), "--log", str(self.logfile)])
        self.assertEqual(data["observations"][0]["status"], "available")
        self.logfile.write_text(self.logfile.read_text().replace(self.directory.name, "../escape"))
        data = run(["archive", "query", str(self.path), "--log", str(self.logfile)])
        self.assertEqual(data["observations"][0]["status"], "missing")

    def test_no_leak_across_takes_and_legacy_missing(self):
        self.log("start")
        self.call()
        with self.assertRaises(ValueError):
            self.log("note", text="only full")
        self.finish()
        other = self.root / "earlier-name.artlab"
        history(other, sealed=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            for method, args in (("input.stroke", dict(pointer_type="eraser")),
                                 ("input.stroke", dict(points=[dict(pressure=.6)])),
                                 ("layer.mask", dict(action="paint"))):
                db.execute("INSERT INTO event(method,detail) VALUES (?,?)", (method, packed(method, args)))
        stats = run(["archive", "statistics", str(self.root)])["statistics"]
        self.assertEqual(stats["strokes"], dict(paint=1, eraser=1, mask=1))
        self.assertEqual(stats["images"], dict(not_recorded=1))
        self.assertEqual(stats["takes"], 2)
        query = run(["archive", "query", str(self.root), "--query", "眼尾", "--from-step", "2", "--limit", "1"])
        self.assertEqual(query["steps"][0]["peak_pressure"], .6)
        self.assertEqual(query["steps"][0]["take"], 1)
        self.assertEqual(query["observations"], [])
        dest = self.root / "materials"
        run(["archive", "materials", str(self.root), str(dest)])
        self.assertIn("'=眼尾", (dest / "steps.csv").read_text(encoding="utf-8-sig"))
        self.assertFalse(list(dest.rglob("*.png")))

    def test_no_incomplete_export_and_no_guessed_returned_image(self):
        self.start()
        self.send.return_value = {"path": str(self.root / "wrong.png")}
        self.call(out_image=str(self.root / "test.png"))
        self.assertEqual(self.log("status")["observations"]["failures"], 1)
        dest = self.root / "export"
        with self.assertRaises(ValueError):
            run(["archive", "materials", str(self.root), str(dest)])
        self.assertFalse(dest.exists())
        self.finish()
        with patch("artlab.recording.materials._gallery", side_effect=OSError):
            with self.assertRaises(OSError):
                run(["archive", "observations", str(self.path), str(dest)])
        self.assertFalse(dest.exists())

    def test_publish_only_explicit_inputs(self):
        desc = self.root / "description.txt"
        desc.write_text("我在 Krita 画下这一笔。\n", encoding="utf-8")
        cover = self.root / "chosen.png"
        cover.write_bytes(self.raw)
        args = ["archive", "publish", str(self.root), "--title", "过程", "--description-file", str(desc),
                "--artist", "Original", "--credit", "临摹", "--music", "BGM 1", "--music", "BGM 2"]
        dest = self.root / "video/publish"
        with self.assertRaises(OSError):
            run([*args, "--cover", str(desc)])
        self.assertFalse(dest.exists())
        result = run([*args, "--cover", str(cover)])
        self.assertFalse(result["published"])
        self.assertEqual(set(result["files"]), {"credits.json", "cover.png", "description.md", "title.md"})
        self.assertEqual((dest / "cover.png").read_bytes(), cover.read_bytes())
        self.assertEqual(json.loads((dest / "credits.json").read_text(encoding="utf-8"))["music"], ["BGM 1", "BGM 2"])
        with self.assertRaises(FileExistsError):
            run(args)
