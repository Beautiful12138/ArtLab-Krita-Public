"""End-to-end checks with only a portable skill, Pillow and an isolated work folder."""

import hashlib
import json
from pathlib import Path
import re
from shutil import copytree
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from PIL import Image, ImageFilter


SKILL = Path(__file__).resolve().parents[2] / ".agents/skills/jp-illustration-redraw"


class ReferenceAnalysis(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.skill = copytree(SKILL, root / "portable")
        self.work = root / "画稿 一"
        self.source = self.work / "reference" / "原图 样本.png"
        self.source.parent.mkdir(parents=True)
        (self.work / "history").mkdir()
        for file in ("main.kra", "study.md", "history/001.artlab", "preview.png"):
            (self.work / file).write_bytes(b"existing")

    def snapshot(self, directory):
        return {p.relative_to(directory): p.read_bytes() for p in directory.rglob("*") if p.is_file()}

    def invoke(self, *args, error=False):
        proc = subprocess.run([sys.executable, "-IB", self.skill / "scripts/analyze_reference.py",
                               self.source, *map(str, args)], cwd=self.work, capture_output=True,
                              text=True, timeout=20)
        self.assertEqual(proc.returncode, 2 if error else 0, proc.stderr)
        if error:
            self.assertFalse(proc.stdout)
            self.assertNotIn("Traceback", proc.stderr)
            return
        return json.loads(proc.stdout)

    def analyze(self, *args):
        result = self.invoke("--project", self.work, *args)
        dest = Path(result["folder"])
        self.assertEqual(dest.parent, self.work.resolve() / "analysis")
        report = json.loads((dest / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(report["source"]["sha256"], hashlib.sha256(self.source.read_bytes()).hexdigest())
        self.assertEqual(result["regions"], len(report["regions"]))
        for ref in re.findall(r"\]\(([^)]+)\)", (dest / "index.md").read_text(encoding="utf-8")):
            self.assertTrue((dest / ref).resolve(strict=True).is_relative_to(dest))
        for p in dest.rglob("*"):
            if p.is_file():
                self.assertIn(p.suffix, (".png", ".md", ".json"))
                if p.suffix == ".png":
                    with Image.open(p) as im:
                        im.verify()
        return dest, report

    def test_run_isolation_relocation_and_changed_reference(self):
        Image.new("RGB", (50, 40), "#369").save(self.source)
        before = self.snapshot(self.work)
        first, report = self.analyze()
        self.assertFalse(report["regions"])
        initial = self.snapshot(first)
        second, _ = self.analyze()
        self.assertNotEqual(first, second)
        self.assertEqual(self.snapshot(first), initial)
        self.assertEqual(before, {p: data for p, data in self.snapshot(self.work).items()
                                  if p.parts[0] != "analysis"})
        manifest = first / "manifest.json"
        self.source = self.source.rename(self.source.with_name("重命名.png"))
        self.assertTrue(self.invoke("--verify", manifest)["matches"])
        Image.new("RGB", (50, 40), "#379").save(self.source)
        snapshot = self.snapshot(self.work)
        self.invoke("--verify", manifest, error=True)
        self.assertEqual(snapshot, self.snapshot(self.work))

    def test_equiluminant_boundary_survives_without_luma(self):
        im = Image.new("RGB", (160, 120), "red")
        im.paste((0, 76, 0), (80, 0, 160, 120))
        im.save(self.source)
        dest, report = self.analyze("--max-side", 80)
        with Image.open(dest / "edges/contrast.png") as signals:
            r, g, b = signals.getpixel((39, 20))
            self.assertGreater(r, 3*b)
            self.assertEqual(signals.getpixel((1, 20)), (0, 0, 0))
        chroma = [r for r in report["regions"] if r["cue"] == "chroma"]
        self.assertTrue(chroma)
        x, y, w, h = chroma[0]["xywh"]
        self.assertTrue(x < 80 < x+w and 0 <= y < y+h <= 120)
        self.assertAlmostEqual(chroma[0]["axis_deg"], 90, delta=2)
        with Image.open(dest / chroma[0]["detail"]) as detail:
            self.assertEqual(detail.size, (w, h))
            self.assertEqual(detail.tobytes(), im.crop((x, y, x+w, y+h)).tobytes())

    def test_disconnected_patches_axes_and_manual_exclusion(self):
        im = Image.new("L", (240, 160), 255)
        im.paste(0, (80, 0, 120, 160))
        im.save(self.source)
        dest, report = self.analyze("--focus", 66, 0, 28, 160)
        with Image.open(dest / "structure/regions.png") as regions:
            self.assertNotEqual(regions.getpixel((0, 0)), regions.getpixel((239, 0)))
        self.assertEqual(report["regions"][0]["cue"], "manual")
        for lead in report["regions"][1:]:
            x, _, w, _ = lead["xywh"]
            self.assertLessEqual(x, 120)
            self.assertGreater(x+w, 120)
        self.assertTrue(any(r.get("axis_deg") == 90 for r in report["regions"]))

    def test_soft_transition_and_distant_dense_stripes_get_distinct_cues(self):
        im = Image.new("L", (480, 480), 255)
        im.paste(0, (300, 40, 400, 140))
        im = im.filter(ImageFilter.GaussianBlur(8))
        for x in range(20, 170, 6):
            im.paste(0, (x, 300, x+3, 460))
        im.save(self.source)
        _, report = self.analyze()
        broad = next(r["xywh"] for r in report["regions"] if r["cue"] == "broad")
        fine = next(r["xywh"] for r in report["regions"] if r["cue"] == "fine")
        self.assertTrue(broad[0] > 240 and broad[1] < 180)
        self.assertTrue(fine[0] < 200 and fine[1] > 240)

    def test_upright_original_coordinates_survive_crop_rotation_and_zoom(self):
        im = Image.new("RGBA", (12, 8), (20, 33, 44, 0))
        im.putpixel((1, 2), (1, 2, 3, 255))
        exif = Image.Exif()
        exif[274] = 6
        im.save(self.source, exif=exif)
        dest, report = self.analyze("--relative", "--crop", "1/4", 0, "3/4", "2/3",
                                    "--focus", "5/8", "1/12", "1/8", "1/12",
                                    "--focus", "3/4", "1/12", "1/8", "1/12",
                                    "--max-side", 4, "--spots", 0, "--rotate", 90, "--zoom", 2)
        self.assertEqual(report["source"]["size"], [8, 12])
        self.assertEqual(report["frame_xywh"], [2, 0, 6, 8])
        self.assertEqual(report["working_size"], [3, 4])
        first, second = report["regions"]
        self.assertEqual(first["xywh"], [5, 1, 1, 1])
        self.assertEqual(first["working_xywh"], [1, 0, 1, 1])
        self.assertEqual([first["median_rgb"], second["median_rgb"]], ["#010203", "#FFFFFF"])
        with Image.open(dest / first["detail"]) as detail:
            self.assertEqual(detail.getpixel((0, 0)), (1, 2, 3))
        with Image.open(dest / "composition/turned.png") as view:
            self.assertEqual(view.size, (8, 6))

    def test_reject_bad_inputs_before_writing(self):
        Image.new("RGB", (20, 20)).save(self.source)
        for args in (("--crop", -1, 0, 2, 2), ("--spots", -1), ("--zoom", "nan"),
                     ("--crop", 0, 0, 5, 5, "--focus", 4, 4, 3, 3)):
            self.invoke("--project", self.work, *args, error=True)
        for path in (self.source, self.source.parent, self.work / "history"):
            self.invoke("--project", path, error=True)
        self.source.write_bytes(b"not a PNG")
        self.invoke("--project", self.work, error=True)
        self.assertFalse(any(self.work.rglob("analysis")))

    def test_reject_linked_output(self):
        Image.new("RGB", (10, 10)).save(self.source)
        if sys.platform == "win32":
            # A directory junction needs no symlink privilege.
            import _winapi
            _winapi.CreateJunction(str(self.source.parent), str(self.work / "analysis"))
        else:
            (self.work / "analysis").symlink_to(self.source.parent, target_is_directory=True)
        self.invoke("--project", self.work, error=True)
        self.assertEqual(list(self.source.parent.iterdir()), [self.source])
