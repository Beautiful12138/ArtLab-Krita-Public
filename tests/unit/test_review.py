"""Review through CLI, MCP and an aligned live-frame fixture."""

import base64
from io import BytesIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image, ImageCms

from artlab.adapters.cli import run
from artlab.adapters.images import mcp_content
from artlab.painting import review
from artlab.painting.tools import PaintingTools
from artlab.protocol.messages import ProtocolError, RpcError
from artlab.protocol.validation import validate_params
from artlab.session.config import Config
from tests.test_workspace import discover


BOUND = "a" * 32 + "." + "b" * 32
AREA = dict(x=9, y=13, width=7, height=4)


def native_pair():
    board = Image.new("RGBA", (18, 4), "black")
    board.paste("white", (11, 0, 18, 4))
    buf = BytesIO()
    board.save(buf, "PNG")
    panels = [dict(source=source, area=AREA, mode="color", mirror=False,
                   rect=dict(x=i*11, y=0, width=7, height=4)) for i, source in enumerate(("current", "before"))]
    return dict(mimeType="image/png", base64=base64.b64encode(buf.getvalue()).decode(), panels=panels,
                canvas_width=32, canvas_height=18, document_generation=4, frame_revision=81,
                reference_revision=80, changed_pixels=28, changed_bounds=AREA)


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.ref = self.root / "原图.jpg"
        self.art = self.root / "试画.png"
        Image.new("RGB", (32, 18), "white").save(self.ref)
        Image.new("RGBA", (32, 18), "black").save(self.art)
        self.files = dict(reference_path=str(self.ref), current_path=str(self.art))
        self.tools = PaintingTools(Config.load("review"))
        self.addCleanup(self.tools.close)

    def test_stdio_inline_summary_and_local_file(self):
        png = self.root / "review.png"
        options = self.files | dict(crop_rect=AREA, previous_path=str(self.ref))
        calls = [("krita_review_canvas", options | extra)
                 for extra in ({}, dict(summary_only=True), dict(out_image=str(png)), dict(out_image=str(self.art)))]
        _, replies = discover(calls=calls)
        text, image = replies[3]["result"]["content"]
        self.assertNotIn("base64", text["text"])
        self.assertEqual(image["type"], "image")
        compact, = replies[4]["result"]["content"]
        stats = json.loads(compact["text"])
        self.assertNotIn("base64", compact["text"])
        self.assertEqual(stats["current"]["rgb_mae"], 255)
        self.assertEqual(stats["previous"]["rgb_mae"], 0)
        self.assertEqual(stats["area"], AREA)
        self.assertTrue(stats["regressed"])
        local, = replies[5]["result"]["content"]
        self.assertEqual(json.loads(local["text"])["path"], str(png))
        self.assertEqual(png.read_bytes(), base64.b64decode(image["data"], validate=True))
        self.assertIn("already exists", replies[6]["error"]["message"])
        with Image.open(self.art) as art:
            self.assertEqual(art.getpixel((0, 0)), (0, 0, 0, 255))

    def test_squint_panels_match_on_cli_and_stdio(self):
        names = ["reference_squint", "previous_squint", "current_squint"]
        png = self.root / "squint.png"
        args = self.files | dict(previous_path=str(self.ref), panels=names)
        _, replies = discover(calls=[("krita_review_canvas", args | dict(response_mode="analysis"))])
        text, image = replies[3]["result"]["content"]
        cli = run(["review", "--reference-path", str(self.ref), "--current-path", str(self.art),
                   "--previous-path", str(self.ref), "--panels", json.dumps(names), "--out-image", str(png)])
        self.assertEqual([p["source"] for p in cli["panels"]], names)
        self.assertEqual(json.loads(text["text"])["panels"], cli["panels"])
        self.assertEqual(png.read_bytes(), base64.b64decode(image["data"], validate=True))

    def test_cli_without_krita_and_invalid_output(self):
        args = ["review", "--current-path", str(self.art), "--reference-path", str(self.ref)]
        with patch("artlab.session.manager.SessionManager.execute", side_effect=AssertionError("unexpected RPC")):
            data = run([*args, "--summary-only"])
            self.assertNotIn("base64", data)
            self.assertEqual(data["current"]["median_rgb"], "#000000")
            with self.assertRaises(ValueError):
                run([*args, "--out-image", str(self.art)])
            with self.assertRaises(ValueError):
                run(["stroke-batch", "--strokes", '[{"points":[{"x":1,"y":1}]}]', "--target-layer", "Ink",
                     "--summary-only", "--auto-review", "--out-image", str(self.root / "batch.png")])

    def test_client_options_do_not_leak_to_native_methods(self):
        output = self.root / "detail.png"
        with patch.object(self.tools.sessions, "execute", return_value=native_pair()) as rpc:
            result = self.tools.call("krita_study_canvas", dict(binding=BOUND, remember=True, summary_only=True))
            rpc.assert_called_once_with("canvas.study", dict(binding=BOUND, remember=True, max_side=32))
            self.assertEqual(result["changed_bounds"], AREA)
            self.assertEqual(len(mcp_content({"completed": 5, "canvas": result})), 1)
            self.assertNotIn("base64", result)
            result = self.tools.call("krita_observe_canvas", dict(binding=BOUND, out_image=str(output)))
            rpc.assert_called_with("canvas.observe", dict(binding=BOUND))
            self.assertEqual(len(mcp_content(result)), 1)
            self.assertTrue(output.is_file())
            with self.assertRaises(ValueError):
                self.tools.call("krita_observe_canvas", dict(out_image=str(output)))
        with self.assertRaises(ValueError):
            validate_params("canvas.study", {"summary_only": True})

    def test_batch_export_fault_never_loses_the_confirmed_count(self):
        args = ["stroke-batch", "--strokes", '[{"points":[{"x":1,"y":1}]}]', "--target-layer", "Ink",
                "--auto-review", "--out-image"]
        with patch.object(PaintingTools, "call", return_value={"completed": 1}) as call:
            with self.assertRaises(ValueError):
                run([*args, str(self.root / "missing" / "review.png")])
            call.assert_not_called()
            with patch("artlab.adapters.cli.save_canvas", side_effect=PermissionError("in use")):
                with self.assertRaises(RpcError) as err:
                    run([*args, str(self.root / "busy.png")])
            call.assert_called_once()
            self.assertNotIn("study", call.call_args.args[1])
            self.assertEqual(err.exception.data, dict(phase="output", completed=1, requested=1))

    def test_native_reference_and_current_sampled_in_one_bound_request(self):
        args = dict(reference_path=str(self.ref), binding=BOUND, compare_to="e"*32, crop_rect=AREA,
                    summary_only=True)
        pair = native_pair()
        with patch.object(self.tools.sessions, "execute", return_value=pair) as rpc:
            stats = self.tools.call("krita_review_canvas", args)
            rpc.assert_called_once_with("canvas.study", dict(binding=BOUND, compare_to="e"*32, crop_rect=AREA,
                                        views=[{"source": "current"}, {"source": "before"}], max_side=32))
            self.assertEqual(stats["frame_revision"], 81)
            self.assertEqual(stats["previous"]["median_rgb"], "#FFFFFF")
            self.assertEqual(stats["current"]["median_rgb"], "#000000")
            pair["panels"][0]["rect"]["width"] = 6
            with self.assertRaises(ProtocolError):
                self.tools.call("krita_review_canvas", args)

    def test_live_overrides_share_one_frame_with_subsets_and_preserve_the_real_metrics(self):
        changes = [dict(layer_name="Ink", visible=False), dict(layer_name="Wash", opacity=.5, blend_mode="screen")]
        extra = [dict(layers=["Ink"], mode="alpha"), dict(overrides=changes, mode="impact"),
                 dict(overrides=[dict(layer_name="Ink", opacity=0)])]
        args = dict(reference_path=str(self.ref), binding=BOUND, layer_views=extra, crop_rect=AREA)
        views = [dict(source="current", **choice) for choice in
                 ({}, dict(layers=["Ink"]), dict(overrides=changes), extra[-1])]
        board = Image.new("RGBA", (40, 4))
        for i, color in enumerate(((50, 80, 10, 255), (11, 12, 13, 128), (70, 20, 0, 255), (0, 0, 0, 0))):
            board.paste(color, (i*11, 0, i*11+7, 4))
        buf = BytesIO()
        board.save(buf, "PNG")
        panels = [dict(view, area=AREA, mode="color", mirror=False, rect=AREA | dict(x=i*11, y=0))
                  for i, view in enumerate(views)]
        reply = dict(base64=base64.b64encode(buf.getvalue()).decode(), panels=panels, canvas_width=32, canvas_height=18)
        with patch.object(self.tools.sessions, "execute", return_value=reply) as rpc:
            visual = self.tools.call("krita_review_canvas", args | dict(response_mode="visual"))
            rpc.assert_called_once_with("canvas.study", dict(binding=BOUND, crop_rect=AREA, max_side=32, views=views))
            full = self.tools.call("krita_review_canvas", args | dict(response_mode="analysis"))
            self.assertEqual(full["base64"], visual["base64"])
            self.assertNotIn("current", visual)
            self.assertEqual(full["current"]["median_rgb"], "#32500A")
            for result in (visual, full):
                self.assertEqual([p["source"] for p in result["panels"]],
                                 ["reference", "current", "layers_0", "layers_1", "layers_2"])
                self.assertEqual(result["panels"][2]["layers"], ["Ink"])
                self.assertEqual(result["panels"][3]["overrides"], changes)
                self.assertNotIn("layers", result["panels"][3])
                self.assertEqual(result["panels"][4]["mode"], "color")
            with Image.open(BytesIO(base64.b64decode(full["base64"]))) as image:
                for panel, rgb in zip(full["panels"][2:], ((128, 128, 128), (20, 60, 10), (255, 255, 255)), strict=True):
                    rect = panel["rect"]
                    self.assertEqual(image.getpixel((rect["x"], rect["y"])), (*rgb, 255))
            for conflict in (dict(overrides=[dict(layer_name="Ink", visible=0), changes[1]]),
                             dict(layers=["Ink"]), dict(source="before")):
                with patch.dict(panels[2], conflict), self.assertRaises(ProtocolError):
                    self.tools.call("krita_review_canvas", args)
            panels[2].pop("overrides")
            with self.assertRaises(ProtocolError):
                self.tools.call("krita_review_canvas", args)

    def test_layer_view_choice_checked_before_reference_or_canvas_read(self):
        ink = dict(layer_name="Ink", visible=True)
        args = dict(reference_path="unused", binding=BOUND)
        with patch.object(self.tools._references, "read") as read, patch.object(self.tools.sessions, "execute") as rpc:
            for view in ({}, dict(mode="alpha"), dict(layers=["Ink"], overrides=[ink]), dict(overrides=[]),
                         dict(overrides=[ink, ink]), dict(overrides=[dict(layer_name="Ink")]),
                         dict(overrides=[ink | dict(opacity=2)]), dict(overrides=[ink], source="before")):
                with self.subTest(view=view), self.assertRaises(ValueError):
                    self.tools.call("krita_review_canvas", args | dict(layer_views=[view]))
            read.assert_not_called()
            rpc.assert_not_called()

    def test_reference_cache_and_embedded_profile(self):
        profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        ref = self.root / "ref.png"
        Image.new("RGB", (32, 18), "red").save(ref, icc_profile=profile)
        args = self.files | dict(reference_path=str(ref), summary_only=True)
        with patch.object(review, "_load", wraps=review._load) as load:
            for _ in range(2):
                self.assertEqual(self.tools.call("krita_review_canvas", args)["reference"]["median_rgb"], "#FF0000")
            self.assertEqual(load.call_count, 3)  # one reference, two fresh reads of the painting
            fresh = self.root / "fresh.png"
            Image.new("RGB", (32, 18), "blue").save(fresh)
            os.replace(fresh, ref)
            self.assertEqual(self.tools.call("krita_review_canvas", args)["reference"]["median_rgb"], "#0000FF")
            ref.unlink()
            with self.assertRaises(FileNotFoundError):
                self.tools.call("krita_review_canvas", args)

    def test_misaligned_ambiguous_and_unusable_inputs_are_rejected(self):
        small = self.root / "small.png"
        Image.new("L", (31, 18)).save(small)
        invalid = [dict(binding=BOUND), dict(session_id="other"), dict(compare_to="a"*32),
                   dict(previous_path=str(small)), dict(current_path=str(small)),
                   dict(crop_rect=AREA | {"x": -1}), dict(crop_rect=AREA | {"y": 15}),
                   dict(panels=["previous"]), dict(panels=["previous_squint"]),
                   dict(panels=["edges"], summary_only=True),
                   dict(out_image=str(self.root / "a.txt")), dict(panels=["missing"])]
        with patch.object(self.tools.sessions, "execute") as rpc:
            for extra in invalid:
                with self.subTest(extra=extra), self.assertRaises(ValueError):
                    self.tools.call("krita_review_canvas", self.files | extra)
            rpc.assert_not_called()
