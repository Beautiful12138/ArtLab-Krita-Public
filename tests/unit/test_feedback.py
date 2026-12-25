"""Client response choices must not change editing or native inputs."""
from contextlib import nullcontext
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from artlab.adapters.cli import run
from artlab.adapters.mcp import Server
from artlab.painting.tools import PaintingTools
from artlab.protocol.messages import RpcError
from artlab.protocol.models import LAYER_EDITS, METHODS, TOOLS, VIEW_TOOLS
from artlab.session.config import Config
from tests.unit.test_batch import AFTER, BINDING, BOUND, INK, MARKS, OK
from tests.unit.test_sequence import DOC, IDENTITY, PAINT, ROUTE, UID


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        self.server = Server(Config.load("feedback"))
        self.server.initialized = True
        self.tools = self.server.tools
        self.addCleanup(self.tools.close)

    def request(self, name, /, **args):
        return self.server.handle(dict(jsonrpc="2.0", id=1, method="tools/call",
                                       params=dict(name="krita_" + name, arguments=args)))

    def test_only_relevant_clients_offer_modes(self):
        for name, spec in TOOLS.items():
            props = spec.schema["properties"]
            self.assertEqual("response_mode" in props, name in VIEW_TOOLS)
            self.assertEqual("include_layers" in props, name in LAYER_EDITS)
        for spec in METHODS.values():
            self.assertFalse({"response_mode", "include_layers"} & spec.schema["properties"].keys())

    def test_layer_edits_keep_identifiers_and_optional_images(self):
        ink = dict(name="Ink", uuid=UID, visible=False, locked=True, parent_uuid=None)
        copy = dict(name="Ink", uuid="other")
        raw = dict(ok=True, layers=[copy, ink], layer=ink, canvas=AFTER)
        with patch.object(self.tools.sessions, "execute", return_value=raw) as rpc:
            args = dict(binding=BINDING, name="Ink", return_canvas=True)
            result = self.request("layer_create", **args)["result"]
            meta, png = result["content"]
            data = json.loads(meta["text"])
            self.assertEqual((data["layer_count"], data["layer"]), (2, ink))
            self.assertNotIn("layers", data)
            self.assertNotIn("base64", meta["text"])
            self.assertEqual(png["data"], AFTER["base64"])
            self.assertEqual(self.tools.call("krita_layer_create", args | dict(include_layers=True)), raw)
            rpc.assert_called_with("layer.create", args)
            rpc.return_value = dict(ok=True, layers=[copy, ink])
            changed = self.tools.call("krita_layer_update", dict(binding=BINDING, target_uuid=UID.upper(), visible=False))
            self.assertEqual(changed, dict(ok=True, layer_count=2, layer=ink))
            # Never substitute an unrelated same-name layer.
            ambiguous = self.tools.call("krita_layer_update", dict(name="Other", new_name="Ink"))
            self.assertNotIn("layer", ambiguous)
            rpc.return_value = dict(ok=True, layers=[ink])
            renamed = self.tools.call("krita_layer_update", dict(name="Other", new_name="Ink"))
            self.assertEqual(renamed["layer"], ink)
            self.assertEqual(self.tools.call("krita_layer_delete", dict(name="Other")), dict(ok=True, layer_count=1))
            self.assertEqual(self.tools.call("krita_layer_list", {}), rpc.return_value)
            self.assertEqual(self.tools.call("krita_doc_info", {}), rpc.return_value)
            rpc.return_value = dict(ok=False, layers=[copy], reason="paused")
            self.assertEqual(self.tools.call("krita_layer_create", args), rpc.return_value)

    def test_cli_full_and_opt_in_brief(self):
        result = dict(ok=True, layers=[dict(name="Ink", uuid=UID)])
        with patch("artlab.session.manager.SessionManager.execute", return_value=result) as rpc:
            args = ["layer-update", "--name", "Ink", "--visible"]
            self.assertEqual(run(args), result)
            self.assertEqual(run([*args, "--no-include-layers"])["layer_count"], 1)
            rpc.assert_called_with("layer.update", dict(name="Ink", visible=True))

    def test_summary_validation_precedes_edits(self):
        invalid = [
            ("stroke_batch", dict(**INK, strokes=MARKS, response_mode="summary")),
            ("stroke_batch", dict(**INK, strokes=MARKS, response_mode="analysis", study={}, summary_only=True)),
            ("paint_sequence", dict(**ROUTE, operations=[PAINT], response_mode="summary")),
            ("paint_sequence", dict(**ROUTE, operations=[PAINT, dict(op="review")],
                                    response_mode="summary", out_image="refused.png")),
            ("study_canvas", dict(response_mode="visual", summary_only=True)),
            ("review_canvas", dict(reference_path="unused", response_mode="summary", panels=["current"])),
            ("review_canvas", dict(reference_path="unused", response_mode="summary", layer_views=[dict(layers=["Ink"])])),
            ("review_canvas", dict(reference_path="unused", response_mode="quiet")),
        ]
        with patch.object(self.tools.sessions, "stroke_sequence") as stroke, patch.object(self.tools.sessions, "execute") as rpc:
            for name, args in invalid:
                with self.subTest(name=name, args=args):
                    self.assertEqual(self.request(name, **args)["error"]["code"], -32602)
            stroke.assert_not_called()
            rpc.assert_not_called()
        with patch.object(PaintingTools, "call") as submit:
            with self.assertRaises(ValueError):
                run(["stroke-batch", "--target-layer", "Ink", "--strokes", json.dumps(MARKS),
                     "--response-mode", "summary", "--auto-review", "--out-image", "refused.png"])
            submit.assert_not_called()

    def test_sequence_preserves_summary_breakpoint_and_partial_errors(self):
        rpc = Mock(side_effect=[IDENTITY, DOC, dict(active=False), *([OK]*3), AFTER])
        args = dict(**ROUTE, operations=[PAINT, dict(op="review"), dict(op="clear")])
        with patch.object(self.tools.sessions, "stroke_sequence", return_value=nullcontext(rpc)):
            content = self.request("paint_sequence", **args, response_mode="summary")["result"]["content"]
            data = json.loads(content[0]["text"])
            self.assertEqual(len(content), 1)
            self.assertTrue(data["canvas"]["summary_only"] and data["reviewed"])
            self.assertEqual((data["completed"], data["strokes_completed"], data["remaining"]), (3, 3, 1))
            self.assertEqual(rpc.call_args.args[1]["max_side"], 32)
            self.assertEqual(rpc.call_count, 7)
        for mode in ("visual", "analysis", "summary"):
            stop = RpcError(-32004, "paused", dict(takeover_ready=True))
            rpc = Mock(side_effect=[IDENTITY, DOC, dict(active=False), OK, stop])
            with patch.object(self.tools.sessions, "stroke_sequence", return_value=nullcontext(rpc)):
                with self.subTest(mode=mode), self.assertRaises(RpcError) as failure:
                    self.tools.call("krita_paint_sequence", args | dict(response_mode=mode))
                info = failure.exception.data
                self.assertEqual((info["completed"], info["strokes_completed"], info["stroke_index"]), (1, 1, 1))
                self.assertTrue(info["cause"]["takeover_ready"])
                self.assertEqual(rpc.call_count, 5)

    def test_batch_coordinates_and_no_unrequested_panel(self):
        area = dict(x=8, y=5, width=70, height=44)
        zoom = dict(area=area | dict(width=35), rect=area, scale_x=2, scale_y=1, mirror=True)
        canvas = AFTER | dict(area=area, panels=[zoom, zoom | dict(area=area, scale_x=1)],
                              document_generation=3, frame_revision=17)
        rpc = Mock(side_effect=[OK, canvas, OK, canvas, OK])
        with patch.object(self.tools.sessions, "stroke_sequence", return_value=nullcontext(rpc)):
            args = dict(**BOUND, strokes=MARKS[:1])
            data = self.tools.call("krita_stroke_batch", args | dict(study={}))["canvas"]
            self.assertEqual(data["panels"][0]["area"], zoom["area"])
            self.assertEqual(data["panels"][1], dict(rect=area, mirror=True))
            self.assertEqual(data["frame_revision"], 17)
            full = self.tools.call("krita_stroke_batch", args | dict(study={}, response_mode="analysis"))
            self.assertEqual(full["canvas"], canvas)
            self.assertEqual(self.tools.call("krita_stroke_batch", args), dict(ok=True, completed=1))
        with TemporaryDirectory() as folder:
            # A file-only result uses the same mapping as an inline board.
            png = Path(folder) / "out.png"
            with patch.object(self.tools.sessions, "execute", return_value=canvas) as rpc, \
                    patch("artlab.painting.observation.write_preview"):
                view = self.tools.call("krita_study_canvas", dict(out_image=str(png)))
                self.assertEqual(view["panels"], data["panels"])
                self.assertEqual(view["path"], str(png))
                rpc.assert_called_once_with("canvas.study", {})
