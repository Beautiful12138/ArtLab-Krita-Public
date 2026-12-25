"""Check native integration without invoking the compiler or launching Krita."""

from pathlib import Path
import tempfile
import unittest

from tools.native.scripts.native_overlay import HOOKS, SOURCE, TARGETS, materialize


class NativeIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.out = self.root / "build"

    def test_real_hooks_cover_the_expected_targets(self):
        owners = materialize(SOURCE, HOOKS, self.out)
        self.assertEqual(set(owners.values()), TARGETS)
        self.assertEqual({p.relative_to(self.out).as_posix() for p in self.out.rglob("*") if p.is_file()},
                         set(owners))
        for name in owners:
            with self.subTest(source=name):
                self.assertNotEqual((SOURCE / name).read_bytes(), (self.out / name).read_bytes())

    def fixture(self):
        source = self.root / "source"
        hooks = self.root / "hooks"
        source.mkdir()
        hooks.mkdir()
        for name in ("brush", "ui"):
            (source / f"{name}.cpp").write_text("top\nline1\nold\nline3\n", newline="\n")
            (hooks / f"{name}.patch").write_text(
                f"diff --git a/{name}.cpp b/{name}.cpp\n--- a/{name}.cpp\n+++ b/{name}.cpp\n"
                "@@ -2,3 +2,3 @@\n line1\n-old\n+new\n line3\n", newline="\n")
        return source, hooks

    def test_source_upgrade_and_incremental_reconfigure(self):
        source, hooks = self.fixture()
        materialize(source, hooks, self.out)
        stamp = (self.out / "ui.cpp").stat().st_mtime_ns
        updated = b"extra\ntop\nline1\nold\nline3\n"
        (source / "brush.cpp").write_bytes(updated)
        materialize(source, hooks, self.out)
        self.assertEqual((source / "brush.cpp").read_bytes(), updated)
        self.assertEqual((self.out / "brush.cpp").read_bytes(), updated.replace(b"old", b"new"))
        self.assertEqual((self.out / "ui.cpp").stat().st_mtime_ns, stamp)

    def test_conflict_does_not_publish_a_partial_update(self):
        source, hooks = self.fixture()
        materialize(source, hooks, self.out)
        (source / "brush.cpp").write_bytes(b"extra\ntop\nline1\nold\nline3\n")
        (source / "ui.cpp").write_bytes(b"context changed\n")
        with self.assertRaisesRegex(ValueError, "ui[.]patch"):
            materialize(source, hooks, self.out)
        self.assertEqual((self.out / "brush.cpp").read_bytes(), b"top\nline1\nnew\nline3\n")
        self.assertEqual((source / "ui.cpp").read_bytes(), b"context changed\n")

    def test_generated_files_stay_outside_krita(self):
        source, hooks = self.fixture()
        for dest in (source, source / "tmp", self.root):
            with self.subTest(dest=dest), self.assertRaises(ValueError):
                materialize(source, hooks, dest)
