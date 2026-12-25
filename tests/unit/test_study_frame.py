"""Exercise off-frame landmark planning with no access to artwork or Krita."""

import json
import math
from pathlib import Path
from shutil import copytree
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


SKILL = Path(__file__).resolve().parents[2] / ".agents/skills/figure-structure"


class StudyFrameTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.skill = copytree(SKILL, root / SKILL.name)

    def calculate(self, width, height, *args, error=False):
        process = subprocess.run(
            [sys.executable, "-IB", "scripts/study_frame.py", str(width), str(height),
             "--extend", *map(str, args)],
            cwd=self.skill, capture_output=True, text=True, timeout=10)
        if error:
            self.assertEqual(process.returncode, 2, process.stderr)
            self.assertFalse(process.stdout)
            return
        self.assertEqual(process.returncode, 0, process.stderr)
        return json.loads(process.stdout)

    def test_asymmetric_margins_do_not_clip_off_frame_joints(self):
        result = self.calculate(1200, 1600, 200, 400, 1000, 1200,
                                "--main", 600, 800, "--study", 850, 800, "--main", -250, 0)
        self.assertEqual(result["frame_xywh"], [100, 200, 600, 800])
        self.assertEqual(result["study_crop"], dict(x=100, y=200, width=600, height=800))
        centre, outside, joint = result["landmarks"]
        self.assertEqual(centre["study"], [400, 600])
        self.assertTrue(centre["in_frame"])
        self.assertEqual(outside["study"], [-25, 200])
        self.assertFalse(outside["in_study"])
        self.assertEqual(joint["main"], [1500, 1200])
        self.assertTrue(joint["in_study"])
        self.assertFalse(joint["in_frame"])

    def test_equal_scale_roundtrip_and_outward_view_crop(self):
        for w, h in ((901, 640), (640, 901)):
            with self.subTest(size=(w, h)):
                margins = (150, 97, 250, 303)
                result = self.calculate(w, h, *margins, "--main", 75.25, -96)
                a, b, fw, fh = result["frame_xywh"]
                self.assertAlmostEqual(fw / w, fh / h)
                self.assertAlmostEqual(result["scale"], min(w / (w + 400), h / (h + 400)))
                crop = result["study_crop"]
                self.assertEqual((crop["x"], crop["y"]), (math.floor(a), math.floor(b)))
                self.assertEqual(crop["x"] + crop["width"], math.ceil(a + fw))
                self.assertEqual(crop["y"] + crop["height"], math.ceil(b + fh))
                uv = result["landmarks"][0]["study"]
                back = self.calculate(w, h, *margins, "--study", *uv)["landmarks"][0]
                self.assertAlmostEqual(back["main"][0], 75.25)
                self.assertAlmostEqual(back["main"][1], -96)
                self.assertFalse(back["in_frame"])

    def test_invalid_layouts_fail_without_a_mapping(self):
        self.calculate(0, 100, 1, 0, 0, 0, error=True)
        self.calculate(100, 100, -1, 0, 0, 0, error=True)
        self.calculate(100, 100, 0, 0, 0, 0, "--study", "nan", 1, error=True)

    def test_fractional_scaling_preserves_geometric_edges(self):
        args = (640, 359, 120, 710, 620, 0)
        edge = self.calculate(*args, "--main", 640, 359)["landmarks"][0]
        back = self.calculate(*args, "--study", *edge["study"])["landmarks"][0]
        self.assertEqual(back["main"], [640, 359])
        self.assertTrue(back["in_frame"])
        self.assertTrue(back["in_study"])
