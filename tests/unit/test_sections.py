"""Directed, subpixel measurements on synthetic crops. No Krita instance needed."""

import json
import math
import unittest
from copy import deepcopy

from PIL import Image

from artlab.painting.sections import measure_sections


def _row(*values):
    image = Image.new("RGBA", (len(values), 1))
    image.putdata([(v, v, v, 255) for v in values])
    return image


def _horizontal(width, **options):
    return dict(start=dict(x=0, y=0), end=dict(x=width-1, y=0), **options)


def _levels(current, **images):
    area = dict(x=0, y=0, width=current.width, height=current.height)
    return measure_sections(dict(current=current, **images), area, [_horizontal(current.width)])[0]["levels"][0]


class SectionTests(unittest.TestCase):
    def test_oblique_and_reversed_offsets_in_absolute_coordinates(self):
        area = dict(x=71, y=109, width=9, height=7)
        section = dict(start=dict(x=71, y=109), end=dict(x=79, y=115))
        sections = [section, dict(start=section["end"], end=section["start"])]
        original = deepcopy(sections)
        current = Image.new("RGBA", (9, 7), "black")
        current.paste("white", (5, 0, 9, 7))
        before = Image.new("RGBA", current.size, "black")
        before.paste("white", (3, 0, 9, 7))
        images = dict(current=current, before=before)
        pixels = {k: im.tobytes() for k, im in images.items()}

        forward, reverse = measure_sections(images, area, sections)
        self.assertEqual(forward["length_px"], 10)
        self.assertEqual(forward["channel"], "luma")
        self.assertEqual(forward["levels"][0]["level"], 128)
        for result, direction, shift in ((forward, "rise", 2.5), (reverse, "fall", -2.5)):
            level = result["levels"][0]
            self.assertEqual(level["current"]["edges"][0]["direction"], direction)
            self.assertEqual(level["current"]["edges"][0]["softness_px"], 1)
            self.assertEqual(level["current"]["runs"], [])
            self.assertEqual(level["vs_before"], dict(status="matched", edge_shifts_px=[shift]))
        a, b = [result["levels"][0]["current"]["edges"][0]["offset_px"] for result in (forward, reverse)]
        self.assertAlmostEqual(a, (4 + 128 / 255) * 1.25, places=3)
        self.assertAlmostEqual(a + b, 10)
        self.assertEqual(original, sections)
        self.assertEqual(pixels, {k: im.tobytes() for k, im in images.items()})
        self.assertEqual(json.loads(json.dumps(forward, allow_nan=False)), forward)

    def test_gap_narrows_then_disappears_despite_smaller_overall_error(self):
        reference = _row(0, 0, 255, 255, 255, 0, 0, 0, 0, 0)
        before = _row(100, 100, 100, 150, 150, 100, 100, 100, 100, 100)
        current = _row(*([0] * 10))
        first = _levels(before, reference=reference)
        self.assertEqual(first["reference"]["runs"][0]["side"], "above")
        self.assertAlmostEqual(first["reference"]["runs"][0]["width_px"], 3, delta=.005)
        self.assertAlmostEqual(first["current"]["runs"][0]["width_px"], 2, delta=.13)
        self.assertEqual(first["vs_reference"]["status"], "matched")
        self.assertAlmostEqual(first["vs_reference"]["width_delta_px"], -1.116, places=3)

        def error(image):
            return sum(abs(a-b) for a, b in zip(image.tobytes(), reference.tobytes()))

        self.assertLess(error(current), error(before))
        last = _levels(current, reference=reference, before=before)
        self.assertEqual(last["current"]["side"], "below")
        self.assertEqual(last["current"]["runs"], [])
        self.assertEqual(last["vs_before"], dict(status="lost"))
        self.assertEqual(last["vs_reference"], dict(status="lost"))

    def test_vertical_dark_band_and_both_baselines(self):
        area = dict(x=8, y=20, width=1, height=7)
        line = dict(start=dict(x=8, y=20), end=dict(x=8, y=26))
        images = dict(reference=_row(255, 0, 0, 255, 255, 255, 255),
                      before=_row(255, 255, 255, 0, 255, 255, 255),
                      current=_row(255, 255, 0, 0, 0, 255, 255))
        vertical = {k: im.transpose(Image.Transpose.TRANSPOSE) for k, im in images.items()}
        level = measure_sections(vertical, area, [line])[0]["levels"][0]
        self.assertEqual(level["current"]["runs"][0]["side"], "below")
        self.assertEqual(level["vs_reference"], dict(status="matched", edge_shifts_px=[1, 2], width_delta_px=1))
        self.assertEqual(level["vs_before"], dict(status="matched", edge_shifts_px=[-1, 1], width_delta_px=2))

    def test_fractional_endpoints_keep_subpixel_peak_and_multiple_levels(self):
        area = dict(x=11, y=12, width=3, height=2)
        line = dict(start=dict(x=11.1, y=12.25), end=dict(x=12.9, y=12.25), levels=[1, 64, 128, 254])
        image = _row(0, 255, 0).resize((3, 2))
        result = measure_sections(dict(current=image), area, [line])[0]
        self.assertEqual([v["level"] for v in result["levels"]], line["levels"])
        self.assertEqual(result["levels"][0]["current"]["side"], "above")
        peak = result["levels"][-1]["current"]
        self.assertEqual(peak["edge_count"], 2)
        self.assertAlmostEqual(peak["runs"][0]["width_px"], 2 / 255, places=3)

    def test_fractional_diagonal_grid_hit_is_one_crossing_in_both_directions(self):
        area = dict(x=0, y=0, width=3, height=3)
        a, b = dict(x=.4, y=.8), dict(x=1.6, y=1.2)
        image = _row(0, 128, 255).resize((3, 3))
        lines = [dict(start=a, end=b), dict(start=b, end=a)]
        for result in measure_sections(dict(current=image), area, lines):
            level = result["levels"][0]["current"]
            self.assertFalse(level["ambiguous"])
            self.assertEqual(level["edge_count"], 1)
            self.assertAlmostEqual(level["edges"][0]["offset_px"], result["length_px"] / 2, places=3)

    def test_two_crossings_inside_a_single_bilinear_cell(self):
        area = dict(x=0, y=0, width=2, height=2)
        image = Image.new("RGBA", (2, 2), "black")
        image.putpixel((0, 1), (255, 255, 255, 255))
        image.putpixel((1, 0), (255, 255, 255, 255))
        line = dict(start=dict(x=.01, y=.01), end=dict(x=.92, y=.92), levels=[127, 128])
        low, high = measure_sections(dict(current=image), area, [line])[0]["levels"]
        # The diagonal is 510*t*(1-t), peaking at 127.5 halfway through the cell.
        self.assertEqual(low["current"]["edge_count"], 2)
        self.assertAlmostEqual(low["current"]["runs"][0]["width_px"], math.sqrt(2 / 255), places=3)
        self.assertEqual(high["current"]["side"], "below")

    def test_visible_channels_and_raw_alpha(self):
        image = Image.new("RGBA", (3, 1))
        image.putdata([(40, 0, 200, 0), (0, 0, 0, 0), (255, 0, 255, 255)])
        area = dict(x=0, y=0, width=3, height=1)
        lines = [_horizontal(3, channel=channel) for channel in ("luma", "red", "green", "blue", "alpha")]
        results = measure_sections(dict(current=image), area, lines)
        luma, red, green, blue, alpha = [r["levels"][0]["current"] for r in results]
        self.assertEqual(red["side"], "above")
        self.assertEqual(blue, red)
        self.assertEqual(green["edges"][0]["direction"], "fall")
        self.assertEqual(alpha["edges"][0]["direction"], "rise")
        self.assertGreater(luma["edges"][0]["offset_px"], green["edges"][0]["offset_px"])
        self.assertEqual(luma["edge_count"], 1)

    def test_monotone_10_to_90_percent_width_uses_local_contrast(self):
        current = _row(40, 40, 80, 120, 160, 200, 200)
        before = _row(40, 40, 40, 200, 200, 200, 200)
        level = _levels(current, before=before)
        self.assertEqual(level["current"]["edges"], [dict(offset_px=3.2, direction="rise", softness_px=3.2)])
        self.assertEqual(level["before"]["edges"][0]["softness_px"], .8)

    def test_equality_on_ramp_vs_plateau_touch_or_endpoint(self):
        ramp = _row(0, 64, 128, 192, 255)
        unique = _levels(ramp)["current"]
        self.assertFalse(unique["ambiguous"])
        self.assertEqual(unique["edges"][0]["offset_px"], 2)
        for values, count in [((0, 128, 128, 128, 255), 1), ((0, 128, 0, 0, 0), 0),
                              ((128, 0, 0, 0, 0), 0), ((128,) * 5, 0)]:
            with self.subTest(values=values):
                level = _levels(_row(*values), before=ramp)
                self.assertEqual(level["current"]["edge_count"], count)
                self.assertTrue(level["current"]["ambiguous"])
                self.assertEqual(level["vs_before"], dict(status="ambiguous"))

    def test_multiple_edges_report_candidates_with_bounded_payload(self):
        for count in (3, 8, 4000):
            with self.subTest(count=count):
                striped = _row(*(i % 2 * 255 for i in range(count+1)))
                level = _levels(striped, before=striped)
                self.assertEqual(level["current"]["edge_count"], count)
                self.assertEqual(len(level["current"]["edges"]), min(8, count))
                self.assertEqual(len(level["current"]["runs"]), min(7, count-1))
                self.assertEqual(level["current"]["truncated"], count > 8)
                self.assertEqual(level["vs_before"], dict(status="ambiguous"))
                self.assertLess(len(json.dumps(level)), 2500)

    def test_changes_never_match_different_directions_or_counts(self):
        flat, rise, fall, band = _row(0, 0, 0), _row(0, 0, 255), _row(255, 0, 0), _row(0, 255, 0)
        for a, b, status in ((flat, flat, "no_edges"), (rise, flat, "appeared"),
                             (rise, fall, "mismatch"), (rise, band, "mismatch")):
            self.assertEqual(_levels(a, before=b)["vs_before"], dict(status=status))

    def test_reject_invalid_sections_and_misaligned_crops(self):
        area = dict(x=0, y=0, width=3, height=1)
        valid = _horizontal(3)
        image = _row(0, 255, 0)
        invalid = [[], [valid]*9, "x", [None], [{}], [valid | dict(name="x")], [valid | dict(channel="L")]]
        for levels in ([], 1, [1, 2, 3, 4, 5], [0], [255], [1.5], [True], [2, 1], [128, 128]):
            invalid.append([valid | dict(levels=levels)])
        for point in ({}, valid["end"], dict(x=1, y=0, z=2), dict(x=0, y=1),
                      *(dict(x=x, y=0) for x in (-.5, 2.1, False, math.inf, math.nan))):
            invalid.append([valid | dict(start=point)])
        for sections in invalid:
            with self.subTest(sections=sections), self.assertRaises(ValueError):
                measure_sections(dict(current=image), area, sections)
        for images in ({}, dict(reference=image), dict(current=image.convert("RGB")),
                       dict(current=image, before=_row(255)), dict(current=image, extra=image)):
            with self.subTest(images=images), self.assertRaises(ValueError):
                measure_sections(images, area, [valid])
        for invalid_area in ({}, area | dict(width=4), area | dict(x=-1)):
            with self.subTest(area=invalid_area), self.assertRaises(ValueError):
                measure_sections(dict(current=image), invalid_area, [valid])
