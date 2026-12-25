"""Plan and coordinate safety for the animation artwork skill. No models or Krita required."""
import importlib.util
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

SCRIPTS = Path(__file__).resolve().parents[2] / ".agents/skills/animation-artwork/scripts"


def load(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    with patch.object(sys, "path", [str(SCRIPTS), *sys.path]):
        spec.loader.exec_module(module)
    return module


art = load("artwork")
sam = load("segment")


class AnimationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.layers = [dict(name=n, group=False, locked=False, visible=True, parent_uuid=None, inherit_alpha=False,
                            blend_mode="normal", type="KisPaintLayer") for n in ("风", "眼", "底")]
        self.plan = dict(parts=[dict(name="发", layers=["风"])])
        self.size = (16, 12)

    def validate(self):
        art.validate(self.plan, self.layers, self.size, self.base)

    def test_plan_order_dependency_and_source(self):
        self.validate()
        for sequence in (["风", "底"], ["眼", "风"], ["旧名"], ["风", "风"]):
            self.plan["parts"][0]["layers"] = sequence
            with self.assertRaises(ValueError):
                self.validate()
        self.plan["parts"][0]["layers"] = ["眼"]
        self.layers[0]["inherit_alpha"] = True
        with self.assertRaises(ValueError):
            self.validate()
        self.layers[0]["inherit_alpha"] = False
        self.layers[1]["blend_mode"] = "screen"
        with self.assertRaises(ValueError):
            self.validate()

    def test_cuts_must_be_disjoint_in_bounds_and_binary(self):
        raw = Image.new("RGBA", self.size)
        raw.paste((88, 22, 45, 255), (1, 0, 5, 3))
        file = self.base / "mask.png"
        raw.save(file)
        cuts = [dict(name="发梢", alpha="mask.png"), dict(name="前发", rect=[6, 3, 8, 5])]
        self.plan["parts"][0]["cuts"] = cuts
        self.validate()
        for rect in ([4, 2, 9, 4], [-1, 3, 4, 5], [13, 4, 7, 3]):
            cuts[1]["rect"] = rect
            with self.assertRaises(ValueError):
                self.validate()
        cuts.pop()
        raw.putpixel((0, 0), (33, 22, 55, 128))
        raw.save(file)
        with self.assertRaises(ValueError):
            self.validate()
        Image.new("RGBA", (4, 8)).save(file)
        with self.assertRaises(ValueError):
            self.validate()

    def test_no_writes_on_stale_source_or_reused_destination(self):
        file = self.base / "source.png"
        Image.new("RGBA", self.size).save(file)
        orig = file.read_bytes()
        recipe = self.base / "plan.json"
        art.record(recipe, dict(sha256="stale"))
        with patch.object(art, "session") as mock:
            with self.assertRaises(ValueError):
                art.run(file, self.base / "new", recipe)
            self.assertFalse((self.base / "new").exists())
            with self.assertRaises(FileExistsError):
                art.run(file, self.base)
            mock.assert_not_called()
        self.assertEqual(file.read_bytes(), orig)

    def test_crop_offsets_and_labels(self):
        crop, opts = sam.prompts(self.size, (4, 2, 16, 12), (6, 2, 16, 9), [(6, 7)], [(7, 4)])
        self.assertEqual(crop, (4, 2, 16, 12))
        self.assertEqual(opts, dict(input_boxes=[[[2, 0, 12, 7]]], input_points=[[[[2, 5], [3, 2]]]],
                                    input_labels=[[[1, 0]]]))
        for pt in ([], [(3, 2)], [(16, 5)]):
            with self.assertRaises(ValueError):
                sam.prompts(self.size, crop, None, pt, [])

    def test_comparison_ignores_only_hidden_color(self):
        a, b = self.base / "a.png", self.base / "b.png"
        Image.new("RGBA", self.size, (45, 50, 55, 0)).save(a)
        other = Image.new("RGBA", self.size, (97, 97, 123, 0))
        other.save(b)
        self.assertEqual(art.compare(a, b)["peak"], 0)
        other.putpixel((2, 1), (0, 0, 0, 255))
        other.save(b)
        self.assertEqual(art.compare(a, b), dict(peak=255, changed=1, bounds=(2, 1, 3, 2)))

    def test_hidden_draft_is_not_exported_by_accident(self):
        group = dict(self.layers[0], uuid="1", group=True, type="KisGroupLayer")
        nested = dict(self.layers[1], uuid="2", parent_uuid="1", group=True, type="KisGroupLayer")
        draft = dict(self.layers[2], uuid="3", parent_uuid="2", visible=False)
        with self.assertRaises(ValueError):
            art.selected_groups([group, nested, draft], ["风"])
        draft["parent_uuid"] = None
        self.assertEqual(art.selected_groups([group, nested, draft], ["风"]), [group])
