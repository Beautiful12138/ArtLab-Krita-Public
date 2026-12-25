"""Exercise the layer and brush engines in fresh, isolated instances."""

import base64
import contextlib
import io
import os
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from PIL import Image

from artlab.session.config import Config
from artlab.painting.tools import PaintingTools
from tests.unit.support import tempdir


def _decode_png(b64: str) -> Image.Image:
    with Image.open(io.BytesIO(base64.b64decode(b64, validate=True))) as img:
        return img.convert("RGBA")


class DrawingTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ))
        os.environ.pop("KRITA_AGENT_ENDPOINT", None)
        if os.environ.get("ARTLAB_TEST_REFERENCE") != "1":
            os.environ.pop("KRITA_AGENT_EXE", None)
        self.config = Config.load("test-" + uuid4().hex[:12], timeout=30.0)

    def test_layer_ops_import_rulers_export_and_live_inspect(self):
        with tempdir() as directory, contextlib.closing(PaintingTools(self.config)) as tools:
            rec_dir = Path(directory, "rec")
            tools.call("krita_launch", {"record_dir": str(rec_dir)})
            try:
                tools.call("krita_doc_create", {"width": 128, "height": 96, "fill_color": "#FFFFFF"})
                # Group layer + placement inside/below/top/bottom
                grp = tools.call("krita_layer_create", {"name": "PortraitGroup", "layer_type": "group", "placement": "top"})
                self.assertTrue(grp["ok"])
                base = tools.call("krita_layer_create", {"name": "Base", "placement": "inside", "reference_layer": "PortraitGroup"})
                self.assertTrue(base["ok"])
                clip = tools.call("krita_layer_create", {
                    "name": "Clip", "placement": "above", "reference_layer": "Base", "inherit_alpha": True,
                })
                self.assertTrue(clip["ok"])
                layers = tools.call("krita_layer_list", {})["layers"]
                by_name = {item["name"]: item for item in layers}
                self.assertTrue(by_name["PortraitGroup"]["group"])
                self.assertTrue(by_name["Clip"]["inherit_alpha"])

                # Update alpha_locked and verify in layer_list
                tools.call("krita_layer_update", {"name": "Base", "alpha_locked": True})
                by_name = {item["name"]: item for item in tools.call("krita_layer_list", {})["layers"]}
                self.assertTrue(by_name["Base"]["alpha_locked"])
                tools.call("krita_layer_update", {"name": "Base", "alpha_locked": False})

                # Paint on Base then import external PNG image as layer
                tools.call("krita_stroke", {
                    "target_layer": "Base", "color": "#204080", "size": 24,
                    "points": [{"x": 20, "y": 48}, {"x": 100, "y": 48}],
                })
                ext_path = Path(directory, "ref.png")
                Image.new("RGBA", (32, 32), (220, 60, 40, 255)).save(ext_path)
                imp = tools.call("krita_layer_import_image", {
                    "path": str(ext_path), "name": "ImportedRef", "offset_x": 16, "offset_y": 16,
                    "width": 40, "height": 40, "opacity": 0.5, "visible": False,
                })
                self.assertTrue(imp["ok"])

                # Hidden layer subset observation does not alter document visibility
                sub_obs = tools.call("krita_observe_canvas", {
                    "layers": ["ImportedRef"], "crop_rect": {"x": 16, "y": 16, "width": 40, "height": 40},
                    "view_scale": 2, "show_grid": True, "show_rulers": True, "grid_step_px": 16,
                })
                sub_img = _decode_png(sub_obs["base64"])
                self.assertGreater(sub_img.width, 80)
                by_name = {item["name"]: item for item in tools.call("krita_layer_list", {})["layers"]}
                self.assertFalse(by_name["ImportedRef"]["visible"])

                # Duplicate & merge down
                tools.call("krita_layer_duplicate", {"name": "Base", "new_name": "BaseCopy"})
                tools.call("krita_layer_merge_down", {"name": "BaseCopy"})

                # Non-destructive export & copy_only save leave document modified
                exp_png = Path(directory, "export_subset.png")
                exp_kra = Path(directory, "export_copy.kra")
                copy_kra = Path(directory, "save_copy.kra")
                self.assertTrue(tools.call("krita_export", {"path": str(exp_png), "layers": ["Base"]})["ok"])
                self.assertTrue(tools.call("krita_export", {"path": str(exp_kra)})["ok"])
                self.assertTrue(tools.call("krita_doc_save", {"path": str(copy_kra), "copy_only": True})["ok"])
                self.assertTrue(exp_png.is_file() and exp_kra.is_file() and copy_kra.is_file())
                self.assertTrue(tools.call("krita_doc_info", {})["modified"])

                # Live process inspection with at_op reconstruction
                insp = tools.call("krita_inspect_process", {"from_op": 0, "at_op": 0, "return_image": True})
                self.assertTrue(insp["ok"])
                self.assertIn("canvas", insp)
                self.assertEqual(_decode_png(insp["canvas"]["base64"]).size, (128, 96))
            finally:
                tools.call("krita_shutdown", {"force": True})

    def test_round_marker_and_structured_tip_paint_different_corners(self):
        with tempdir() as folder, contextlib.closing(PaintingTools(self.config)) as tools:
            tools.call("krita_launch", {"profile": str(Path(folder) / "profile")})
            try:
                tools.call("krita_doc_create", {"width": 144, "height": 80, "fill_color": "#FFFFFF"})
                presets = tools.call("krita_list_presets", {"paintop_id": "roundmarker"})["presets"]
                self.assertTrue(presets)
                brush = {"preset_name": presets[0]["name"], "size": 32, "opacity": 1.0, "flow": 1.0}
                for x, tip in [(36, {}), (100, {"tip_shape": "square", "ratio": 1, "softness": 0})]:
                    tools.call("krita_set_brush", brush | tip)
                    tools.call("krita_stroke", {"color": "#223344", "dispatch_mode": "engine_stroke",
                                                "points": [{"x": x, "y": 38}, {"x": x, "y": 40}]})
                frame = _decode_png(tools.call("krita_observe_canvas", {})["base64"]).convert("RGB")
                ink = (34, 51, 68)
                self.assertEqual(frame.getpixel((36, 38)), ink)
                self.assertEqual(frame.getpixel((100, 38)), ink)
                self.assertNotEqual(frame.getpixel((24, 26)), ink)
                self.assertEqual(frame.getpixel((88, 26)), ink)
            finally:
                tools.call("krita_shutdown", {"force": True})

    def test_brush_preset_preview_taper_and_radius_sample(self):
        with tempdir() as directory, contextlib.closing(PaintingTools(self.config)) as tools:
            tools.call("krita_launch", {})
            try:
                tools.call("krita_doc_create", {"width": 160, "height": 120, "fill_color": "#FFFFFF"})
                presets = tools.call("krita_list_presets", {"paintop_id": "paintbrush", "limit": 50})["presets"]
                self.assertTrue(presets)
                base_preset = presets[0]["name"]

                # Hard vs soft stroke pixel comparison
                tools.call("krita_set_brush", {"preset_name": base_preset, "size": 28, "opacity": 1.0, "flow": 1.0, "softness": 0.0})
                hard_info = tools.call("krita_get_brush", {})
                self.assertAlmostEqual(hard_info.get("softness", 0.0), 0.0, places=2)
                tools.call("krita_stroke", {"color": "#111111", "points": [{"x": 30, "y": 30}, {"x": 130, "y": 30}]})

                tools.call("krita_set_brush", {"softness": 1.0, "ratio": 0.4, "angle": 30, "scatter_x": 0.2})
                tools.call("krita_stroke", {"color": "#111111", "smooth": True, "taper_start": 0.25, "taper_end": 0.25,
                                            "points": [{"x": 20, "y": 85}, {"x": 80, "y": 65}, {"x": 140, "y": 90}]})

                before_preview = _decode_png(tools.call("krita_observe_canvas", {})["base64"]).tobytes()

                # Save custom preset & render offscreen brush preview (zero side effects on document)
                custom_name = f"T005_Custom_{uuid4().hex[:6]}"
                saved = tools.call("krita_brush_save_preset", {
                    "name": custom_name, "base_preset": base_preset, "size": 22, "softness": 0.65, "activate": True,
                })
                self.assertTrue(saved["ok"])
                found = [p["name"] for p in tools.call("krita_list_presets", {"query": custom_name})["presets"]]
                self.assertIn(custom_name, found)

                swatch_out = Path(directory, "swatch.png")
                swatch = tools.call("krita_brush_preview", {
                    "preset_name": custom_name, "color": "#883322", "width": 320, "height": 140, "output_path": str(swatch_out),
                })
                self.assertEqual(_decode_png(swatch["base64"]).size, (320, 140))
                self.assertTrue(swatch_out.is_file())
                after_preview = _decode_png(tools.call("krita_observe_canvas", {})["base64"]).tobytes()
                self.assertEqual(before_preview, after_preview)

                # Radius sampling & foreground blend
                tools.call("krita_set_color", {"foreground": "#000000"})
                sample = tools.call("krita_sample_color", {"x": 80, "y": 30, "radius": 6, "blend": 0.5, "set_foreground": True})
                self.assertGreater(sample["sampled_pixels"], 1)
            finally:
                tools.call("krita_shutdown", {"force": True})
