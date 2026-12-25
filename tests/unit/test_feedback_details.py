"""MCP observation summaries must be reversible without executing another command."""
from concurrent.futures import ThreadPoolExecutor
import json
import unittest
from unittest.mock import patch

from artlab.adapters.feedback import ObservationDetails
from artlab.adapters.images import mcp_content
from artlab.adapters.mcp import Server
from artlab.protocol.messages import RpcError
from artlab.recording.replay import _call
from artlab.session.config import Config
from tests.unit.test_batch import AFTER, BINDING



LAYER = "krita_layer_contribution"
REVIEW = "krita_review_canvas"
READ = "krita_feedback_details"
AREA = dict(x=0, y=0, width=32, height=24)
REQUEST = dict(binding=BINDING, layer_name="墨", crop_rect=AREA)
LINE = dict(start=dict(x=0, y=5), end=dict(x=31, y=5))
OPTIONS = dict(reference_path="ref.png", sections=[LINE])
RAW = dict(**AFTER, url="data:image/png;base64,aQ==", target_index=1, stack_truncated=True,
           stack=[dict(name="前景", visible=False), dict(name="墨", opacity=255)],
           samples=[dict(x=10, y=3, mask_alpha=None, selection_alpha=0, changed=False, stack=[0, 255])])


def request(name, args):
    return dict(jsonrpc="2.0", id=1, method="tools/call", params=dict(name=name, arguments=args))


class DetailTests(unittest.TestCase):
    def server(self):
        server = Server(Config.load("details"))
        server.initialized = True
        self.addCleanup(server.tools.close)
        self.addCleanup(server.details.close)
        return server

    def setUp(self):
        self.mcp = self.server()

    def call(self, name, args):
        return self.mcp.handle(request(name, args))["result"]["content"]

    def test_exact_text_no_reexecution_or_image_in_cache(self):
        expected, image = mcp_content(RAW)
        with patch.object(self.mcp.tools, "call", return_value=RAW) as dispatch:
            args = dict(REQUEST, include_details=False)
            meta, png = self.call(LAYER, args)
            self.assertEqual(png, image)
            self.assertIn("include_details", args)
            data = json.loads(meta["text"])
            self.assertEqual((data["stack_count"], data["stack_truncated"]), (2, True))
            self.assertEqual(data["samples"], [dict(x=10, y=3, mask_alpha=None, selection_alpha=0, changed=False)])
            query = dict(detail_id=data["detail_id"])
            self.assertEqual(self.call(READ, query), [expected])
            self.assertNotIn("base64", expected["text"])
            self.assertNotIn("aQ==", expected["text"])
            dispatch.assert_called_once_with(LAYER, REQUEST)
            self.assertEqual(self.call(LAYER, dict(REQUEST, include_details=True)), [expected, image])
            dispatch.assert_called_with(LAYER, REQUEST)
            self.assertIsNone(_call("mcp__krita_artlab__krita_feedback_details", query))

    def test_default_analysis_and_ambiguous_measurements(self):
        a = dict(direction="fall", offset_px=1.125, softness_px=0.625)
        b = dict(direction="rise", offset_px=2.5)
        run = dict(side="below", width_px=1.375)
        one = dict(edge_count=1, edges=[a], runs=[], truncated=False, ambiguous=False)
        two = dict(one, edge_count=2, edges=[a, b], runs=[run])
        many = dict(two, edge_count=10, ambiguous=True, truncated=True, edges=[a, b] * 4)
        none = dict(one, edge_count=0, edges=[], side="equal")
        levels = [dict(level=32, reference=one, current=two, before=many,
                       vs_reference=dict(status="mismatch"), vs_before=dict(status="ambiguous")),
                  dict(level=128, reference=none, current=one, vs_reference=dict(status="appeared"))]
        overrides = [dict(layer_name="Ink", opacity=.5)]
        raw = dict(**AFTER, sections=[dict(LINE, levels=levels)], panels=[dict(overrides=overrides)])
        full = mcp_content(raw)
        with patch.object(self.mcp.tools, "call", return_value=raw) as dispatch:
            for args in (dict(OPTIONS, include_details=True), dict(OPTIONS, response_mode="analysis"),
                         dict(reference_path="ref.png")):
                self.assertEqual(self.call(REVIEW, args), full)
            meta, png = self.call(REVIEW, OPTIONS)
            self.assertEqual(png, full[1])
            dispatch.assert_called_with(REVIEW, OPTIONS)
            report = json.loads(meta["text"])
            self.assertEqual(report["panels"][0]["overrides"], overrides)
            self.assertEqual(self.call(READ, dict(detail_id=report["detail_id"])), full[:1])
            first, second = report["sections"][0]["levels"]
            self.assertEqual(first["reference"], dict(a, edge_count=1, ambiguous=False, truncated=False))
            self.assertEqual(first["current"], dict(run, edge_count=2, ambiguous=False, truncated=False))
            self.assertEqual(first["before"], dict(edge_count=10, ambiguous=True, truncated=True))
            self.assertEqual(second["reference"]["side"], "equal")
            self.assertEqual(first["vs_before"]["status"], "ambiguous")

    def test_unknown_or_expired_ids_do_not_touch_canvas(self):
        key = json.loads(self.mcp.details.compact(LAYER, mcp_content(RAW)[0]["text"]))["detail_id"]
        for server in (self.server(), self.mcp):
            with patch.object(server.tools, "call") as dispatch:
                for name, args in ((READ, {}), (READ, dict(detail_id="!")),
                                   (READ, dict(detail_id=key, binding=BINDING)),
                                   (LAYER, dict(REQUEST, include_details=1)),
                                   (REVIEW, dict(OPTIONS, include_details="true"))):
                    self.assertEqual(server.handle(request(name, args))["error"]["code"], -32602)
                if server is self.mcp:
                    server.details.close()
                stale = server.handle(request(READ, dict(detail_id=key)))
                self.assertIn("Unknown detail_id", stale["error"]["message"])
                dispatch.assert_not_called()

    def test_capacity_and_compression_failure_never_discard_a_report(self):
        text = mcp_content(RAW)[0]["text"]
        cache = ObservationDetails(budget=600)
        first = json.loads(cache.compact(LAYER, text))["detail_id"]
        self.assertEqual(cache.compact(LAYER, text), text)
        self.assertEqual(cache.read(first), text)
        with patch("artlab.adapters.feedback.zlib.compress", side_effect=MemoryError):
            self.assertEqual(self.mcp.details.compact(LAYER, text), text)
        for raw in ('{"stack":[]}', '{"new_field":3}', '{"stack":[],"samples":[null]}'):
            self.assertEqual(self.mcp.details.compact(LAYER, raw), raw)

    def test_parallel_requests_and_reads(self):
        cache = self.mcp.details
        texts = [mcp_content(dict(RAW, frame_revision=i))[0]["text"] for i in range(64)]
        with ThreadPoolExecutor(max_workers=8) as pool:
            keys = list(pool.map(lambda text: json.loads(cache.compact(LAYER, text))["detail_id"], texts))
            self.assertEqual(len(set(keys)), len(texts))
            self.assertEqual(list(pool.map(cache.read, keys[::-1])), texts[::-1])

    def test_rpc_failure_and_paint_results_bypass_summary(self):
        with patch.object(self.mcp.details, "compact") as compact, patch.object(self.mcp.tools, "call") as dispatch:
            dispatch.side_effect = RpcError(-32000, "paused")
            error = self.mcp.handle(request(LAYER, REQUEST))["result"]
            self.assertTrue(error["isError"])
            self.assertIn("paused", error["content"][0]["text"])
            dispatch.side_effect = None
            raw = dict(completed=1, impacts=[dict(stroke_index=0, sections={"middle": {"width_px": 1}})],
                       canvas=AFTER, failed_index=1)
            dispatch.return_value = raw
            for name in ("krita_stroke", "krita_stroke_batch", "krita_paint_sequence"):
                self.assertEqual(self.call(name, {}), mcp_content(raw))
            compact.assert_not_called()
