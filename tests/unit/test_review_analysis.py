"""Analytic fixtures for visual review. No running instance or project images needed."""

import unittest
from unittest.mock import patch

from PIL import Image

from artlab.painting.review_analysis import analyze


ORIGINAL_PANELS = ("reference", "current", "previous", "difference", "edges", "heatmap")


class ReviewAnalysisTests(unittest.TestCase):
    def test_visual_matches_analysis_without_measuring(self):
        ref = Image.new("RGBA", (47, 26), (22, 9, 88, 128))
        ref.paste("black", (12, 3, 14, 8))
        cur = ref.copy()
        cur.paste("white", (3, 8, 29, 20))
        prev = Image.new("RGB", ref.size, "red")
        views = [(dict(layers=["ink"], mode=mode), ref) for mode in ("color", "alpha", "impact")]
        cases = [
            (ORIGINAL_PANELS, []),
            (["reference_squint", "previous_squint", "current_squint"], views),
            (["reference", "current"], []),
            (["heatmap"], []),
            (["edges"], []),
        ]
        for panels, extras in cases:
            options = dict(x=71, y=102, panels=panels, max_side=29, layer_views=extras)
            full, board = analyze(ref, cur, prev, **options)
            with self.subTest(panels=panels), patch("artlab.painting.review_analysis._regions") as regions, \
                    patch("artlab.painting.review_analysis.ImageStat.Stat") as stat:
                visual, preview = analyze(ref, cur, prev, visual_only=True, **options)
                regions.assert_not_called()
                stat.assert_not_called()
                self.assertEqual(preview, board)
                self.assertEqual(visual, {k: full[k] for k in ("area", "matte", "width", "height", "panels")})

    def test_visual_color_pair_skips_luma_edges_and_differences(self):
        image = Image.new("RGB", (8, 7))
        with patch("artlab.painting.review_analysis._luma") as luma, \
                patch("artlab.painting.review_analysis.ImageChops.difference") as difference:
            analyze(image, image, image, panels=["reference", "current"], visual_only=True)
            luma.assert_not_called()
            difference.assert_not_called()

    def test_identical_and_summary_avoids_rendering(self):
        image = Image.new("RGBA", (9, 7), "#BBDDEE")
        image.putpixel((6, 1), (9, 230, 57, 255))
        original = image.tobytes()
        with patch("artlab.painting.review_analysis._render") as render:
            meta, board = analyze(image, image, image, panels=[])
            render.assert_not_called()
        self.assertIsNone(board)
        self.assertNotIn("width", meta)
        self.assertEqual(meta["panels"], [])
        for key in ("hotspots", "improved", "regressed"):
            self.assertEqual(meta[key], [])
        self.assertEqual(meta["reference"]["median_rgb"], "#BBDDEE")
        for key in ("rgb_mae", "luma_delta", "edge_mae"):
            self.assertEqual(meta["current"][key], 0)
            self.assertEqual(meta["previous"][key], 0)
        self.assertEqual(image.tobytes(), original)

    def test_color_luma_and_default_panels(self):
        reference = Image.new("RGB", (3, 4), "#282828")
        current = Image.new("RGBA", (3, 4), "#101010")
        meta, board = analyze(reference, current, x=17, y=131)
        self.assertEqual(meta["current"], dict(median_rgb="#101010", mean_luma=16,
                                              rgb_mae=24, luma_delta=-24, edge_mae=0))
        self.assertNotIn("previous", meta)
        self.assertNotIn("regressed", meta)
        self.assertEqual([p["source"] for p in meta["panels"]], ["reference", "current", "difference"])
        self.assertEqual(board.size, (17, 4))
        self.assertEqual(board.getpixel((14, 2)), (24, 24, 24, 255))
        self.assertEqual(meta["panels"][2]["area"], dict(x=17, y=131, width=3, height=4))
        self.assertEqual(meta["panels"][2]["scale_x"], 1)

    def test_white_matte_ignores_hidden_color_and_keeps_visible_translucency(self):
        reference = Image.new("RGBA", (1, 1), (35, 12, 0, 0))
        previous = Image.new("RGBA", (1, 1), (200, 99, 2, 0))
        current = Image.new("RGBA", (1, 1), (255, 0, 0, 128))
        meta, board = analyze(reference, current, previous, panels=ORIGINAL_PANELS)
        self.assertEqual(meta["matte"], "#FFFFFF")
        self.assertEqual(meta["previous"]["rgb_mae"], 0)
        self.assertEqual(meta["current"]["median_rgb"], "#FF7F7F")
        self.assertAlmostEqual(meta["current"]["rgb_mae"], 256 / 3)
        self.assertEqual(board.getpixel((0, 0)), (255, 255, 255, 255))
        self.assertEqual(board.getpixel((5, 0)), (255, 127, 127, 255))
        self.assertEqual(board.getpixel((0, 5)), (0, 128, 128, 255))

    def test_displaced_edges_color_code_and_no_wrapped_gradient(self):
        reference = Image.new("RGB", (12, 4))
        current = reference.copy()
        reference.paste("white", (3, 0, 12, 4))
        current.paste("white", (7, 0, 12, 4))
        meta, board = analyze(reference, current, panels=["edges", "heatmap"])
        self.assertAlmostEqual(meta["current"]["edge_mae"], 255 * 2 / 12)
        self.assertEqual(board.getpixel((2, 1)), (0, 255, 255, 255))
        self.assertEqual(board.getpixel((6, 1)), (255, 0, 0, 255))
        self.assertEqual(board.getpixel((11, 1)), (0, 0, 0, 255))
        self.assertEqual(board.getpixel((16 + 5, 1)), (255, 255, 255, 255))
        self.assertEqual(board.getpixel((16 + 9, 1)), (0, 0, 0, 255))
        _, identical = analyze(reference, reference, panels=["edges"])
        self.assertEqual(identical.getpixel((2, 1)), (255, 255, 255, 255))

    def test_balanced_global_error_exposes_both_local_changes_at_full_resolution(self):
        reference = Image.new("RGB", (48, 24))
        previous = reference.copy()
        current = reference.copy()
        previous.paste("white", (4, 6, 8, 8))
        current.paste("white", (44, 22, 48, 24))
        meta, board = analyze(reference, current, previous, x=77, y=128, panels=ORIGINAL_PANELS, max_side=10)
        self.assertEqual(meta["current"]["rgb_mae"], meta["previous"]["rgb_mae"])
        self.assertEqual(meta["improved"], [dict(area=dict(x=81, y=134, width=4, height=2),
                                                rgb_mae=0, previous_rgb_mae=255)])
        self.assertEqual(meta["regressed"], [dict(area=dict(x=121, y=150, width=4, height=2),
                                                 rgb_mae=255, previous_rgb_mae=0)])
        self.assertEqual(meta["hotspots"], meta["regressed"])
        self.assertEqual(board.size, (38, 14))
        self.assertEqual((meta["width"], meta["height"]), board.size)
        self.assertEqual(meta["panels"][-1]["rect"], dict(x=28, y=9, width=10, height=5))
        self.assertAlmostEqual(meta["panels"][1]["scale_y"], 5 / 24)
        summary, _ = analyze(reference, current, previous, x=77, y=128, panels=[])
        for key in ("improved", "regressed", "hotspots", "current"):
            self.assertEqual(summary[key], meta[key])

    def test_squint_keeps_large_interruption_and_suppresses_detail_without_changing_measurements(self):
        ref = Image.new("RGBA", (360, 64), "white")
        ref.paste("black", (40, 0, 100, 64))
        ref.paste("white", (60, 0, 80, 64))
        ref.paste("black", (210, 0, 211, 64))
        ref.paste((22, 1, 71, 0), (250, 0, 310, 64))
        cur = ref.copy()
        cur.paste("black", (60, 0, 80, 64))
        prev = Image.new("RGB", ref.size, "red")
        names = ["reference", "previous", "current", "reference_squint", "previous_squint", "current_squint"]
        meta, board = analyze(ref, cur, prev, x=80, y=162, panels=names)
        self.assertEqual([p["source"] for p in meta["panels"]], names)
        for raw, soft in zip(meta["panels"][:3], meta["panels"][3:]):
            self.assertEqual(soft["blur_radius"], 2)
            self.assertNotIn("blur_radius", raw)
            self.assertEqual(soft["area"], raw["area"])
            self.assertEqual(soft["rect"]["x"], raw["rect"]["x"])
        self.assertEqual(board.getpixel((70, 90)), (255, 255, 255, 255))
        self.assertEqual(board.getpixel((364 + 70, 90)), (54, 54, 54, 255))
        self.assertEqual(board.getpixel((728 + 70, 90)), (0, 0, 0, 255))
        self.assertGreater(board.getpixel((210, 90))[0], 160)
        self.assertEqual(board.getpixel((210, 10))[0], 0)
        self.assertEqual(board.getpixel((270, 90)), (255, 255, 255, 255))
        small, _ = analyze(ref, cur, prev, x=80, y=162, panels=["reference_squint"], max_side=90)
        self.assertEqual(small["panels"][0]["blur_radius"], 2)
        self.assertEqual(small["panels"][0]["scale_x"], .25)
        summary, _ = analyze(ref, cur, prev, x=80, y=162, panels=[])
        for key in ("current", "previous", "reference", "hotspots", "improved", "regressed"):
            self.assertEqual(meta[key], summary[key])

    def test_validation_avoids_invalid_panels_and_oversized_boards(self):
        image = Image.new("RGB", (8, 7))
        for kwargs in (dict(panels=["unknown"]), dict(panels=["previous"]), dict(panels=["previous_squint"]),
                       dict(panels=[], layer_views=[({"layers": ["ink"]}, image)]),
                       dict(panels=["current"] * 7), dict(previous=Image.new("RGB", (7, 8))),
                       dict(max_side=0)):
            with self.subTest(**kwargs), self.assertRaises(ValueError):
                analyze(image, image, **kwargs)
        big = Image.new("L", (2400, 2400))
        with self.assertRaisesRegex(ValueError, "board too large"):
            analyze(big, big, max_side=2400)
