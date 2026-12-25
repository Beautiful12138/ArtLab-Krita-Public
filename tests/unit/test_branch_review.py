"""Compare/choose checked snapshots without touching the active session."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

from artlab.adapters.cli import run
from artlab.adapters.images import mcp_content
from artlab.recording.branches import history_branch
from tests.unit.test_branch_files import sample, _DOC
from tests.unit.test_tile_history import pack


class BranchReviewTests(unittest.TestCase):
    def setUp(self):
        self.root = root = Path(self.enterContext(TemporaryDirectory())) / "候选"
        root.mkdir()
        initial = sample(root / "A.kra")
        (root / "B.kra").write_bytes((root / "A.kra").read_bytes())
        Image.new("RGBA", (37, 19), "white").save(root / "start.png")
        self.base = dict(version=1, parent="original.artlab", history_step=4, method="input.stroke",
                         initial_sha256=initial, preview="start.png", variants=["A.kra", "B.kra"])
        self.file = root / "branch.json"
        self.file.write_text(json.dumps(self.base))
        self.private = self.enterContext(patch("artlab.recording.branch_review._instance"))
        self.private.return_value.__enter__.return_value = (self, 100)
        self.calls = []

    def call(self, method, args):
        self.calls.append(method)
        if method == "document.open":
            self.assertNotIn("continue_history", args)
            path = Path(args["path"])
            self.assertFalse(path.is_relative_to(self.root))
            self.key = path.stem
            return dict(document=dict(width=37, height=19, mode="paint", layers=[{}]))
        if method == "document.export":
            Image.new("RGBA", (37, 19), "blue" if self.key == "A" else "white").save(args["path"])

    def action(self, action, **options):
        return history_branch(self.root, action=action, **options)

    def select(self, review, key="A"):
        return self.action("select", candidate=key, review_id=review["review_id"], note="选中")

    def test_v1_reopens_and_commits_only_the_reviewed_bytes(self):
        manifest = self.file.read_bytes()
        reply = self.action("compare")
        self.assertEqual(reply["baseline"], "start")
        self.assertEqual(reply["changes"]["B"]["changed_pixels"], 0)
        self.assertEqual(reply["changes"]["A"]["changed_pixels"], 37 * 19)
        self.assertEqual([c["type"] for c in mcp_content(reply)], ["text", "image"])
        self.assertEqual(self.calls, ["document.open", "document.export", "document.close"] * 2)
        chosen = self.select(reply)["current"]
        path = Path(chosen["kra"])
        self.assertEqual(chosen["candidate"], "A")
        self.assertEqual(path.read_bytes(), (self.root / "A.kra").read_bytes())
        with self.assertRaisesRegex(ValueError, "Stale"):
            self.select(reply, "B")
        self.assertEqual(self.action("list")["current"], chosen)
        next_choice = self.select(self.action("compare", candidates=["A", "B"]), "B")
        self.assertEqual(next_choice["current"]["candidate"], "B")
        self.assertTrue(path.is_file())
        self.assertEqual(len(next_choice["decisions"]), 2)
        self.assertEqual(manifest, self.file.read_bytes())

    def test_files_not_shown_cannot_be_selected_or_swapped(self):
        reply = self.action("compare", candidates=["start", "B"])
        with self.assertRaisesRegex(ValueError, "included"):
            self.select(reply)
        sample(self.root / "B.kra", _DOC + " ")
        with self.assertRaisesRegex(ValueError, "Stale"):
            self.select(reply, "B")
        self.assertIsNone(self.action("list")["current"])
        self.action("register", candidate="A", kra="A.kra")
        sample(self.root / "A.kra", _DOC + " ")
        self.assertEqual(self.action("list")["candidates"]["A"]["status"], "changed")
        with self.assertRaises(ValueError):
            self.action("compare")
        self.action("register", candidate="A", kra="A.kra")
        self.assertTrue(self.action("list")["candidates"]["A"]["edited"])

    def test_reregistration_and_cross_directory_reviews_require_new_comparison(self):
        sample(self.root / "new.kra", _DOC + " ")
        prior = self.action("compare")
        self.action("register", candidate="B", kra="new.kra")
        with self.assertRaisesRegex(ValueError, "Stale"):
            self.select(prior)
        current = self.action("compare")
        self.root = self.root.rename(self.root.with_name("moved"))
        with self.assertRaisesRegex(ValueError, "Stale"):
            self.select(current)
        self.assertEqual(Path(self.action("list")["candidates"]["B"]["kra"]), self.root / "new.kra")

    def test_missing_inputs_invalid_labels_and_external_links(self):
        for name in ("../other.kra", "B.kra", str(self.root.parent / "outside.kra")):
            with self.assertRaises(ValueError):
                self.action("register", candidate="A", kra=name)
        sample(self.root / "linked.kra", _DOC.replace("<layers>", '<layers><layer nodetype="filelayer"/>', 1))
        with self.assertRaisesRegex(ValueError, "self-contained"):
            self.action("register", candidate="A", kra="linked.kra")
        for labels in (["A"], ["A", "A"], ["A", "C"]):
            with self.assertRaises(ValueError):
                self.action("compare", candidates=labels)
        (self.root / "B.kra").unlink()
        self.assertEqual(self.action("list")["candidates"]["B"]["status"], "unavailable")
        with self.assertRaises(ValueError):
            self.action("compare")
        self.private.assert_not_called()
        self.select(self.action("compare", candidates=["A", "start"]))

    def test_no_selection_on_failed_record_publication(self):
        original = self.select(self.action("compare"))["current"]
        review = self.action("compare")
        with patch("artlab.recording.branch_review.write_new", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                self.select(review, "B")
        self.assertEqual(self.action("list")["current"], original)
        self.assertEqual(self.select(review, "B")["current"]["number"], 2)
        (self.root / "decisions/00000001.json").unlink()
        with self.assertRaisesRegex(ValueError, "decision log"):
            self.action("list")

    def test_manual_changes_to_selected_master_invalidate_pending_review(self):
        original = self.select(self.action("compare"))["current"]
        review = self.action("compare")
        latest = sample(Path(original["kra"]), _DOC + " ")
        with self.assertRaisesRegex(ValueError, "Stale"):
            self.select(review, "B")
        self.assertEqual(self.action("list")["current"]["disk_sha256"], latest)

    def test_warning_and_unrelated_directories_do_not_create_decisions(self):
        with patch.object(self, "call", return_value={"document": dict(
                width=37, height=19, layers=[{}], mode="paint", load_warning=True)}):
            with self.assertRaisesRegex(ValueError, "Native document"):
                self.action("compare")
        with self.assertRaises(OSError):
            history_branch(self.root.parent, action="register", candidate="A", kra="A.kra")
        self.assertFalse((self.root.parent / ".branch.lock").exists())
        self.assertFalse((self.root / "decisions").exists())

    def test_cli_rejects_overwrites_before_opening_or_selecting(self):
        args = ["history-branch", str(self.root)]
        with self.assertRaisesRegex(ValueError, "already exists"):
            run([*args, "--action", "compare", "--out-image", str(self.root / "start.png")])
        with self.assertRaises(ValueError):
            run([*args, "--action", "select", "--out-image", str(self.root / "new.png")])
        self.private.assert_not_called()
        output = self.root / "board.png"
        reply = run([*args, "--action", "compare", "--candidates", '["B","A"]',
                     "--differences", "--out-image", str(output)])
        self.assertEqual(Path(reply["path"]), output)
        self.assertNotIn("base64", reply)
        self.assertEqual(reply["baseline"], "B")
        self.assertTrue(output.read_bytes().startswith(b"\x89PNG"))

    def test_pinned_history_is_provenance_even_after_another_session(self):
        path = self.root / "local.artlab"
        meta = dict(method="document.create", layers=[], session_id="a"*32)
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""PRAGMA user_version=7; CREATE TABLE status(complete);
                INSERT INTO status VALUES(1); CREATE TABLE event(seq,method,detail);
                CREATE TABLE kra_save(seq,sha256);""")
            db.execute("INSERT INTO event VALUES(0,'document.create',?)", (pack(json.dumps(meta).encode()),))
            db.commit()
            with self.assertRaisesRegex(ValueError, "last saved"):
                self.action("register", candidate="A", kra="A.kra", history=path.name)
            db.execute("INSERT INTO kra_save VALUES(0,?)", (self.base["initial_sha256"],))
            db.commit()
            with patch("artlab.recording.branch_review.frame_at") as restore:
                self.action("register", candidate="A", kra="A.kra", history=path.name)
                restore.assert_called_once_with(path, 0)
            state = self.select(self.action("compare"))
            self.assertEqual(state["current"]["history_status"], "matched")
            db.execute("INSERT INTO event VALUES(1,'layer.create',?)", (b"other",))
            db.commit()
        status = self.action("list")
        self.assertEqual(status["current"]["history_status"], "advanced")
        self.assertEqual(status["candidates"]["A"]["status"], "unavailable")
        path.unlink()
        current = self.action("list")["current"]
        self.assertEqual((current["status"], current["history_status"]), ("ready", "unavailable"))
        self.assertEqual(sha256(Path(current["kra"]).read_bytes()).hexdigest(), self.base["initial_sha256"])
