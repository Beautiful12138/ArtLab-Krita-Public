"""Safety checks for append-only branch files. No Krita process required."""

from hashlib import sha256
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile, ZIP_DEFLATED

from artlab.recording import branch_files
from artlab.recording.branch_files import branch_lock, kra_info, local_path, snapshot_kra, write_new


_DTD = ('<!DOCTYPE DOC PUBLIC "-//KDE//DTD krita 2.0//EN" '
        '"http://www.calligra.org/DTD/krita-2.0.dtd">')
_DOC = ('<DOC xmlns="http://www.calligra.org/DTD/krita"><IMAGE name="Study" width="37" height="19">'
        '<layers><layer nodetype="grouplayer"><layers>'
        '<layer nodetype="paintlayer" filename="layer2"><layers><layer nodetype="transparencymask"/>'
        '</layers></layer></layers></layer></layers></IMAGE></DOC>')


def sample(path, xml=_DTD + _DOC, *, layer=True):
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as z:
        z.writestr("mimetype", "application/x-krita")
        z.writestr("maindoc.xml", xml)
        if layer:
            z.writestr("Study/layers/layer2", b"VERSION 2\nTILEWIDTH 64\nTILEHEIGHT 64\nPIXELSIZE 4\nDATA 0\n")
    return sha256(path.read_bytes()).hexdigest()


class BranchFileTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.src, self.out = self.root / "source.kra", self.root / "choice.kra"
        self.digest = sample(self.src)

    def test_verified_copy_and_no_overwrite(self):
        expected = dict(sha256=self.digest, width=37, height=19, bytes=self.src.stat().st_size)
        self.assertEqual(kra_info(self.src), expected)
        self.assertEqual(snapshot_kra(self.src, self.out, self.digest), expected)
        self.assertEqual(self.out.read_bytes(), self.src.read_bytes())
        self.assertFalse(self.out.samefile(self.src))
        for target in (self.src, self.out):
            with self.assertRaises(FileExistsError):
                snapshot_kra(self.src, target, self.digest)
        self.assertEqual(kra_info(self.src), expected)

    def test_changed_or_invalid_candidates_never_publish(self):
        with self.assertRaises(ValueError):
            snapshot_kra(self.src, self.out, "0" * 64)
        for xml in ('<!DOCTYPE DOC [<!ENTITY a "unsafe">]>' + _DOC,
                    '<!DOCTYPE DOC SYSTEM "file:///dummy">' + _DOC,
                    _DOC.replace('width="37"', 'width="0"'), "<DOC/>"):
            with self.subTest(xml=xml[:30]), self.assertRaises(ValueError):
                snapshot_kra(self.src, self.out, sample(self.src, xml))
        with self.assertRaises(ValueError):
            snapshot_kra(self.src, self.out, sample(self.src, layer=False))
        self.src.write_bytes(b"broken")
        with self.assertRaises(ValueError):
            kra_info(self.src)
        self.assertEqual(list(self.root.iterdir()), [self.src])

    def test_competing_publication_and_io_failure(self):
        # The competing file appears after our temporary file was written.
        with patch.object(os, "fsync", side_effect=lambda _: self.out.write_bytes(b"winner")):
            with self.assertRaises(FileExistsError):
                snapshot_kra(self.src, self.out, self.digest)
        self.assertEqual(self.out.read_bytes(), b"winner")
        version = self.root / "v1.json"
        with patch.object(os, "fsync", side_effect=OSError("full")), self.assertRaises(OSError):
            write_new(version, b"not committed")
        self.assertEqual(set(self.root.iterdir()), {self.src, self.out})
        write_new(version, b"one")
        with self.assertRaises(FileExistsError):
            write_new(version, b"two")
        self.assertEqual(version.read_bytes(), b"one")

    def test_hard_links_are_not_candidates(self):
        alias = self.root / "other.kra"
        alias.hardlink_to(self.src)
        with self.assertRaises(ValueError):
            kra_info(alias)
        with self.assertRaises(ValueError):
            snapshot_kra(self.src, self.out, self.digest)
        self.assertFalse(self.out.exists())

    def test_linked_parent(self):
        real = self.root / "real"
        real.mkdir()
        (real / self.src.name).write_bytes(self.src.read_bytes())
        folder = self.root / "linked"
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(real), str(folder))
        else:
            folder.symlink_to(real, target_is_directory=True)
        with self.assertRaises(ValueError):
            local_path(folder / self.src.name)
        with self.assertRaises(ValueError):
            write_new(folder / self.out.name, b"unsafe")
        self.assertFalse((real / self.out.name).exists())
        if os.name == "nt":
            return
        self.out.symlink_to(self.root / "absent")
        with self.assertRaises(FileExistsError):
            snapshot_kra(self.src, self.out, self.digest)
        self.assertTrue(self.out.is_symlink())

    def test_lock_conflict_and_process_exit(self):
        child = """
import os, runpy, sys
from pathlib import Path
lock = runpy.run_path(sys.argv[1])["branch_lock"]
try:
    with lock(Path(sys.argv[2])):
        os._exit(0)
except ValueError:
    os._exit(2)
"""
        def attempt():
            return subprocess.run([sys.executable, "-B", "-c", child, branch_files.__file__, str(self.root)],
                                  timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode

        with branch_lock(self.root):
            self.assertEqual(attempt(), 2)
            with self.assertRaisesRegex(ValueError, "busy"):
                with branch_lock(self.root):
                    self.fail("An overlapping lock succeeded")
            self.assertEqual(attempt(), 2)
        self.assertEqual(attempt(), 0)
        with branch_lock(self.root):
            self.assertEqual(attempt(), 2)
