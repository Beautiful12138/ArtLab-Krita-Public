"""Pixel statistics use the source crop even if the review board is reduced."""
import base64
from io import BytesIO
import struct
import unittest
from zlib import crc32

from PIL import Image

from artlab.recording.branch_compare import compare_images


def png(image):
    stream = BytesIO()
    image.save(stream, format="PNG")
    return stream.getvalue()


def sheet(result):
    data = base64.b64decode(result["base64"], validate=True)
    with Image.open(BytesIO(data)) as image:
        return image.convert("RGBA")


class BranchComparisonTests(unittest.TestCase):
    def test_exact_crop_rgb_alpha_and_order(self):
        reference = Image.new("RGB", (120, 80), (25, 30, 40))
        variant = reference.convert("RGBA")
        variant.putpixel((1, 6), (0, 0, 0, 0))  # outside the crop
        variant.putpixel((5, 7), (26, 30, 40, 255))
        variant.putpixel((36, 24), (25, 30, 40, 80))
        crop = dict(x=5, y=7, width=32, height=18)
        images = {"B": png(reference), "A": png(variant), "start": png(reference.convert("RGBA"))}
        result = compare_images(images, crop_rect=crop, differences=True, columns=3)
        self.assertEqual(result["mimeType"], "image/png")
        self.assertEqual(result["crop_rect"], crop)
        self.assertEqual(result["changes"], {
            "A": dict(changed_pixels=2, changed_bounds=crop),
            "start": dict(changed_pixels=0, changed_bounds=None),
        })
        panels = result["panels"]
        self.assertEqual([(p["label"], p["source"]) for p in panels],
                         [("B", "image"), ("A", "image"), ("start", "image"),
                          ("A", "difference"), ("start", "difference")])
        board = sheet(result)
        self.assertEqual(board.size, (result["width"], result["height"]))
        self.assertEqual(panels[1]["rect"]["x"], panels[3]["rect"]["x"])
        self.assertEqual(panels[2]["rect"]["x"], panels[4]["rect"]["x"])
        for index, panel in enumerate(panels):
            rect = panel["rect"]
            left, top = rect["x"], rect["y"]
            self.assertEqual((rect["width"], rect["height"]), (32, 18))
            self.assertLessEqual(left + 32, board.width)
            self.assertLessEqual(top + 18, board.height)
            if index == 1:
                self.assertEqual(board.getpixel((left+31, top+17)), (25, 30, 40, 80))
            elif index >= 3:
                self.assertEqual(board.getpixel((left, top)) == board.getpixel((left+1, top)), index == 4)

    def test_single_level_edit_stays_visible_after_reduction(self):
        large = Image.new("RGBA", (2048, 1024))
        images = {"start": png(large)}
        large.putpixel((2047, 1023), (0, 0, 0, 1))
        images["F"] = png(large)
        result = compare_images(images, max_side=32, differences=True)
        self.assertEqual(result["changes"]["F"], dict(
            changed_pixels=1, changed_bounds=dict(x=2047, y=1023, width=1, height=1)))
        board = sheet(result)
        rect = result["panels"][-1]["rect"]
        self.assertEqual((rect["width"], rect["height"]), (32, 16))
        x, y = rect["x"], rect["y"]
        self.assertNotEqual(board.getpixel((x+31, y+15)), board.getpixel((x, y)))

    def test_full_resolution_invisible_rgb_and_single_column(self):
        image = Image.new("RGBA", (3, 2), (0, 0, 0, 0))
        images = {"start": png(image)}
        image.putpixel((2, 1), (0, 3, 0, 0))
        images["C"] = png(image)
        result = compare_images(images, columns=1)
        self.assertEqual(result["crop_rect"], dict(x=0, y=0, width=3, height=2))
        self.assertEqual(result["changes"]["C"]["changed_pixels"], 1)
        first, second = [panel["rect"] for panel in result["panels"]]
        self.assertLess(first["y"] + first["height"], second["y"])

    def test_invalid_parameters_and_inputs(self):
        data = png(Image.new("RGB", (16, 12)))
        images = {"A": data, "B": data}
        crop = dict(x=0, y=0, width=16, height=12)
        for options in (dict(columns=False), dict(columns=0), dict(columns=8), dict(differences=1),
                        dict(max_side=31), dict(max_side=1025), dict(max_side=512.0),
                        dict(crop_rect={}), dict(crop_rect=crop | {"x": -1}),
                        dict(crop_rect=crop | {"height": True}), dict(crop_rect=crop | {"width": 0}),
                        dict(crop_rect=crop | {"y": 1}), dict(crop_rect=crop | {"extra": 1})):
            with self.subTest(options=options), self.assertRaises(ValueError):
                compare_images(images, **options)
        for invalid in ({}, {"A": data}, {"G": data, "A": data}, {"A": data, "B": b"no"},
                        {"A": data, "B": data[:-4]},
                        {"A": data, "B": png(Image.new("RGB", (16, 13)))}):
            with self.subTest(keys=invalid.keys()), self.assertRaises(ValueError):
                compare_images(invalid)

    def test_source_and_sheet_budgets(self):
        # Forge oversized IHDR without allocating a large source.
        data = png(Image.new("RGB", (1024, 1024)))
        header = b"IHDR" + struct.pack(">II", 8192, 4097) + data[24:29]
        large = data[:12] + header + struct.pack(">I", crc32(header)) + data[33:]
        with self.assertRaisesRegex(ValueError, "32 Mi"):
            compare_images({"A": large, "B": data})
        with self.assertRaisesRegex(ValueError, "sheet"):
            compare_images(dict.fromkeys(["start", *"ABCDEF"], data), max_side=1024, differences=True)
