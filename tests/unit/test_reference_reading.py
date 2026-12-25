"""Exercise the portable drawing guides and optional ruler outside the repository."""

import json
from pathlib import Path
import re
from shutil import copytree
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from PIL import Image


SKILL = Path(__file__).resolve().parents[2] / ".agents/skills/jp-illustration-redraw"


class PortableDrawingGuides(unittest.TestCase):
    def test_guides_are_reachable_in_an_isolated_copy(self):
        for skill in (SKILL, SKILL.parent / "figure-structure", SKILL.parent / "reference-study"):
            with self.subTest(skill=skill.name), TemporaryDirectory() as folder:
                root = copytree(skill, Path(folder) / skill.name)
                self.check_guide(root.resolve())

    def check_guide(self, root):
        pending = [root / "SKILL.md"]
        visited = set()
        while pending:
            page = pending.pop()
            if page in visited:
                continue
            visited.add(page)
            for link in re.findall(r"\]\(([^)]+)\)", page.read_text(encoding="utf-8")):
                path = link.partition("#")[0]
                if not path or "://" in path:
                    continue
                target = (page.parent / path).resolve(strict=True)
                self.assertTrue(target.is_relative_to(root), (page, link))
                if target.suffix == ".md":
                    pending.append(target)
        self.assertFalse(set((root / "references").rglob("*.md")) - visited)


class ReferenceReadingTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.skill = copytree(SKILL, root / SKILL.name)
        self.source = root / "原画 样本.png"

    def inspect(self, *args, error=False):
        before = self.source.read_bytes()
        process = subprocess.run(
            [sys.executable, "-IB", "scripts/inspect_reference.py", self.source, *map(str, args)],
            cwd=self.skill, text=True, capture_output=True, timeout=10)
        self.assertEqual(self.source.read_bytes(), before)
        if error:
            self.assertEqual(process.returncode, 2, process.stderr)
            self.assertFalse(process.stdout)
            return
        self.assertEqual(process.returncode, 0, process.stderr)
        return json.loads(process.stdout)

    def test_oriented_landmarks_and_transparency(self):
        image = Image.new("RGBA", (8, 5), (20, 5, 17, 0))
        image.putpixel((0, 0), (20, 55, 88, 255))
        orientation = Image.Exif()
        orientation[274] = 6
        image.save(self.source, exif=orientation)
        result = self.inspect("--area", 4, 0, 1, 1, "--area", 0, 1, 4, 4, "--line", 0, 5, 4, 2)
        self.assertEqual(result["size"], [5, 8])
        self.assertEqual([area["median_rgb"] for area in result["areas"]], ["#143758", "#FFFFFF"])
        self.assertEqual(result["lines"], [dict(xyxy=[0, 5, 4, 2], length=5, angle_deg=-36.9)])
        relative = self.inspect("--relative", "--area", "4/5", 0, "1/5", "1/8",
                                "--area", 0, "1/8", "4/5", "1/2", "--line", 0, "5/8", 0.8, 0.25)
        self.assertEqual(relative, result)

    def test_relative_regions_match_across_preview_sizes(self):
        for scale in (1, 5):
            with self.subTest(scale=scale):
                w, h = 40 * scale, 20 * scale
                image = Image.new("RGB", (w, h), "white")
                image.paste("#335577", (w // 4, 0, 3 * w // 4, h))
                image.save(self.source)
                result = self.inspect("--relative", "--line", "1/4", 0.5, "3/4", 0.5,
                                      "--area", 0.3, 0.4, 0.1, 0.1)
                self.assertEqual(result["lines"][0]["xyxy"], [w // 4, h // 2, 3 * w // 4, h // 2])
                self.assertEqual(result["areas"][0]["xywh"], [12 * scale, 8 * scale, 4 * scale, 2 * scale])
                self.assertEqual(result["areas"][0]["median_rgb"], "#335577")

    def test_relative_endpoints_and_fractional_bounds(self):
        Image.new("L", (9, 7), 100).save(self.source)
        result = self.inspect("--line", 1, 1, 0, 1, "--levels", 140,
                              "--area", 0.7, "1/4", 0.3, "1/2", "--relative")
        self.assertEqual(result["lines"][0]["xyxy"], [8, 6, 0, 6])
        self.assertEqual(result["lines"][0]["runs"], [[0, 9, 0]])
        self.assertEqual(result["areas"][0]["xywh"], [6, 1, 3, 5])

    def test_reversed_section_keeps_offsets_over_discarded_noise(self):
        image = Image.new("L", (5, 12), 25)
        image.paste(145, (0, 4, 5, 6))
        image.paste(239, (0, 6, 5, 12))
        image.putpixel((2, 9), 0)
        image.save(self.source)
        result = self.inspect("--line", 2, 11, 2, 0, "--levels", 100, 200)
        self.assertEqual(result["lines"][0]["runs"], [[0, 6, 2], [8, 4, 0]])

    def test_diagonal_and_reverse_find_the_same_single_pixel(self):
        image = Image.new("L", (9, 5), 255)
        image.putpixel((3, 2), 0)  # y = 1.5 on the line
        image.save(self.source)
        args = ["--line", 0, 0, 8, 4, "--line", 8, 4, 0, 0, "--levels", 128, "--min-run", 1]
        self.assertEqual(self.inspect(*args)["lines"][0]["runs"], [[0, 9, 1]])
        first, second = self.inspect(*args, "--raw")["lines"]
        self.assertEqual(first["runs"], [[0, 3, 1], [3, 1, 0], [4, 5, 1]])
        self.assertEqual(second["runs"], [[0, 5, 1], [5, 1, 0], [6, 3, 1]])
        self.assertAlmostEqual(first["step_px"], 5**.5/2, places=6)

    def test_pairs_measure_continuation_and_off_frame_intersection(self):
        Image.new("RGB", (10, 10)).save(self.source)
        aligned, shifted, crossing = self.inspect(
            "--pair", 1, 1, 2, 2, 4, 4, 8, 8, "--pair", 0, 2, 3, 2, 7, 5, 9, 5,
            "--pair", 0, 1, 9, 1, 1, 5, 3, 7)["pairs"]
        self.assertIsNone(aligned["intersection_xy"])
        self.assertEqual((aligned["gap_px"], aligned["c_to_ab_px"]), (2.83, 0))
        self.assertEqual((shifted["turn_deg"], shifted["b_to_cd_px"]), (0, 3))
        self.assertIsNone(shifted["intersection_xy"])
        self.assertEqual(crossing["intersection_xy"], [-3, 1])
        self.assertEqual(crossing["turn_deg"], 45)
        pair = self.inspect("--relative", "--pair", 0, "1/10", 1, .1, .1, .5, .3, .7)
        self.assertEqual(pair["pairs"], [crossing])

    def test_bad_measurements_do_not_silently_clip(self):
        Image.new("RGB", (9, 9)).save(self.source)
        self.inspect("--area", 6, 1, 4, 2, error=True)
        self.inspect("--pair", 0, 0, 3, 4, 4, 5, 4, 5, error=True)
        self.inspect("--pair", 0, 0, 3, 4, 4, 5, 10, 5, error=True)
        self.inspect("--raw", error=True)
        self.inspect("--line", 0, 3, 8, 3, "--levels", 160, 75, error=True)
        self.inspect("--relative", "--area", 0.7, 0, 0.31, 1, error=True)
        self.inspect("--relative", "--area", "1/2", 0, 0, "1/2", error=True)
        self.inspect("--relative", "--line", 0, 0, 1.01, 0, error=True)
        self.inspect("--relative", "--line", 0, 0, "1/0", 0, error=True)
        self.inspect("--relative", "--line", 0, 0, 0.01, 0.01, error=True)
