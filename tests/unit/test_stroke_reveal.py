import math
import unittest

from PIL import Image

from artlab.recording.stroke_reveal import plan_stroke, reveal


class StrokeRevealTests(unittest.TestCase):
    def test_dots_and_unknown_geometry_never_acquire_a_path(self):
        tap = dict(x=8, y=12)
        for params in (None, {}, dict(points=[]), dict(points=[tap]), dict(points=[tap, tap]),
                       dict(points=[tap, {}]), dict(points=[tap, dict(x=math.nan, y=0)]),
                       dict(points=[tap, dict(x=100, y=0)], coord_space="document")):
            with self.subTest(params=params):
                plan = plan_stroke(params)
                self.assertEqual((plan.length, plan.parts), (0., 1))
                self.assertEqual(list(reveal(None, None, None, plan, [.5])), [])

    def test_bend_eraser_and_cropped_coordinates(self):
        plan = plan_stroke(dict(points=[dict(x=12, y=30), dict(x=92, y=30), dict(x=92, y=70)],
                                pointer_type="eraser", size=6))
        self.assertEqual(plan.length, 120)
        box = 10, 25, 100, 75
        before = Image.new("RGBA", (90, 50), (80, 50, 100, 240))
        after = Image.new("RGBA", before.size, (70, 200, 100, 0))
        # This region is unchanged, even though the tip passes directly over it.
        after.putpixel((10, 5), before.getpixel((10, 5)))
        frames = list(reveal(before, after, box, plan, [.25, .5, .75]))
        self.assertEqual([tip for _, tip in frames], [(42, 30), (72, 30), (92, 40)])
        first, middle, last = [frame for frame, _ in frames]
        self.assertEqual(first.getpixel((10, 5)), (80, 50, 100, 240))
        self.assertEqual(first.getpixel((20, 5)), (70, 200, 100, 0))
        self.assertEqual(first.getpixel((55, 5)), before.getpixel((55, 5)))
        self.assertEqual(middle.getpixel((55, 5)), after.getpixel((55, 5)))
        self.assertEqual(last.getpixel((82, 12)), after.getpixel((82, 12)))
        self.assertEqual(last.getpixel((82, 35)), before.getpixel((82, 35)))
        for p in ((x, y) for x in range(90) for y in range(50)):
            values = [frame.getpixel(p) for frame in (before, first, middle, last, after)]
            self.assertLessEqual(sum(a != b for a, b in zip(values, values[1:])), 1)

    def test_smoothing_keeps_anchors_and_bounds_substeps(self):
        raw = [dict(x=0, y=0), dict(x=300, y=0), dict(x=300, y=300)]
        plan = plan_stroke(dict(points=raw, smooth=True))
        self.assertEqual(plan.parts, 12)
        self.assertEqual(plan.points[50], (300, 0))
        self.assertAlmostEqual(plan.points[25][0], 168.75)
        self.assertAlmostEqual(plan.points[25][1], -18.75)

    def test_pressure_and_independent_size_control_reveal_extent_only(self):
        raw = [dict(x=0, y=20, pressure=.1), dict(x=50, y=20), dict(x=100, y=20)]
        base = dict(points=raw, size=30)
        before = Image.new("RGBA", (101, 41), "white")
        after = Image.new("RGBA", before.size, "black")
        for options, left, middle in (({}, 255, 0), (dict(pressure_size=False), 0, 0),
                                      (dict(dynamics=dict(size=[1, .1, 1])), 0, 255)):
            with self.subTest(options=options):
                plan = plan_stroke(base | options)
                frame, _ = next(reveal(before, after, (0, 0, 101, 41), plan, [.75]))
                self.assertEqual(frame.getpixel((0, 33))[0], left)
                self.assertEqual(frame.getpixel((50, 33))[0], middle)
