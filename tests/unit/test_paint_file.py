"""Data-only paint files must not cross documents or replay partial writes."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from artlab.painting.paint_file import paint_file
from artlab.painting.tools import PaintingTools
from artlab.protocol.messages import RpcError
from artlab.protocol.models import STROKE_BATCH
from artlab.protocol.validation import check, validate_params
from artlab.session.config import Config


BINDING = "a" * 32 + "." + "b" * 32
UUID = "{aa000000-bbbb-cccc-dddd-eeeeeeeeeeee}"
RUN = "55555555-4444-3333-2222-111111111111"
MARK = dict(points=[dict(x=12, y=19, pressure=.6)])
INK = dict(name="Ink", uuid=UUID, type="KisPaintLayer", visible=True, editable=True)
PAPER = INK | dict(name="Paper", uuid=UUID.replace("aa", "bb"))
DOC = dict(mode="paint", layers=[INK, PAPER])
SESSION = dict(session_id="test")
PIN = dict(expected_run_id=RUN, expected_document_generation=11)
PING = dict(run_id=RUN, document_generation=11, artlab_capabilities={"guarded_strokes": True})


def marks(count, name="Ink"):
    return dict(target_layer=name, strokes=[MARK] * count)


class PaintFileTests(unittest.TestCase):
    def setUp(self):
        self.file = Path(self.enterContext(TemporaryDirectory())) / "paint.json"
        self.tools = PaintingTools(Config.load("paint-test"))
        self.addCleanup(self.tools.close)
        self.launcher = self.enterContext(patch.object(self.tools.sessions, "_launcher"))
        self.client = self.enterContext(patch("artlab.session.foreground._client"))
        self.rpc = self.launcher.return_value.client.call
        self.rpc.side_effect = lambda method, params: {
            "agent.ping": PING,
            "document.info": DOC, "input.stroke": dict(ok=True),
        }[method]

    def write(self, *operations):
        self.file.write_text(json.dumps(dict(version=1, operations=operations)), encoding="utf-8-sig")

    def test_many_layers_single_pinned_sequence(self):
        self.write(marks(129), marks(512, "Paper"), marks(360))
        progress = []
        result = paint_file(self.tools, self.file, **SESSION, progress=progress.append)
        self.assertEqual(result, dict(ok=True, requested=1001, completed=1001, batches=9, operations=3))
        self.assertEqual([p["completed"] for p in progress], [128, 129, 257, 385, 513, 641, 769, 897, 1001])
        self.launcher.assert_called_once_with("test")
        self.launcher.return_value.operation_lock.__enter__.assert_called_once()
        self.launcher.return_value.operation_lock.__exit__.assert_called_once()
        self.client.assert_not_called()
        self.assertEqual(self.rpc.call_args_list[0].args, ("agent.ping", SESSION))
        self.assertEqual(self.rpc.call_args_list[1].args, ("document.info", SESSION))
        for c, layer in zip(self.rpc.call_args_list[2:], ["Ink"] * 129 + ["Paper"] * 512 + ["Ink"] * 360, strict=True):
            self.assertEqual(c.args, ("input.stroke", SESSION | PIN | MARK |
                                      dict(target_layer=layer, dispatch_mode="engine_stroke",
                                           expected_layer_uuid=UUID if layer == "Ink" else PAPER["uuid"])))

    def test_invalid_file_or_route_does_not_connect(self):
        self.write(marks(1))
        for route in ({}, dict(binding=BINDING, **SESSION), dict(session_id=""), dict(binding="unknown")):
            with self.subTest(route=route), self.assertRaises(RpcError):
                paint_file(self.tools, self.file, **route)
        for source in ('[]', '{}', '{"version":1,"operations":[]}',
                       '{"version":true,"operations":[{}]}', '{"version":1,"version":2}',
                       '{"version":1,"operations":[{"method":"agent.shutdown"}]}'):
            self.file.write_text(source, encoding="utf8")
            with self.subTest(source=source), self.assertRaises(RpcError):
                paint_file(self.tools, self.file, **SESSION)
        for op in (marks(0), dict(target_uuid=UUID, strokes=[MARK]), marks(1) | dict(session_id="other")):
            self.write(marks(1), op)
            with self.assertRaises(RpcError):
                paint_file(self.tools, self.file, **SESSION)
        self.client.assert_not_called()
        self.launcher.assert_not_called()

    def test_requested_feedback_does_not_duplicate_data_in_progress(self):
        self.write(dict(target_layer="Ink", strokes=[MARK, MARK | {"feedback": True}]))
        with self.assertRaises(RpcError) as error:
            paint_file(self.tools, self.file, **SESSION)
        self.assertEqual(error.exception.data["completed"], 0)
        self.rpc.side_effect = [PING | dict(artlab_capabilities={"guarded_strokes": True, "stroke_feedback": True}),
                                DOC, dict(ok=True), dict(ok=True, impact=dict(available=True))]
        progress = []
        result = paint_file(self.tools, self.file, **SESSION, progress=progress.append)
        self.assertEqual(result["impacts"], [dict(operation_index=0, stroke_index=1, impact=dict(available=True))])
        self.assertNotIn("impacts", progress[0])

    def test_invalid_late_stroke_never_submits_the_first(self):
        for bad in ({"pressure": 2}, {"size": 0}, {"size": float("inf")}, {"target_layer": "X"}, PIN,
                    {"binding": BINDING}, {"expected_layer_uuid": UUID}, {"dispatch_mode": "gui_tablet"}, {"points": []}):
            self.write(marks(129), dict(target_layer="Paper", strokes=[MARK, MARK | bad]))
            with self.subTest(bad=bad), self.assertRaises(RpcError) as caught:
                paint_file(self.tools, self.file, **SESSION)
            self.assertEqual(caught.exception.code, -32602)
            self.assertEqual(caught.exception.data, dict(phase="preflight", requested=131, completed=0,
                                                        batches=0, operation_index=1, stroke_index=1))
        self.launcher.assert_not_called()
        self.client.assert_not_called()

    def test_all_layers_checked_before_writing(self):
        self.write(marks(129), marks(2, "Paper"))
        for layers in ([INK], [INK, PAPER, PAPER], [INK, PAPER | dict(type="KisGroupLayer")],
                       [INK, PAPER | dict(editable=False)], [INK, PAPER | dict(visible=False)]):
            self.rpc.side_effect = [PING, dict(mode="paint", layers=layers)]
            with self.assertRaises(RpcError) as caught:
                paint_file(self.tools, self.file, **SESSION)
            self.assertEqual(caught.exception.data["operation_index"], 1)
            self.assertEqual(caught.exception.data["completed"], 0)

    def test_foreground_pause_or_timeout_does_not_replay(self):
        self.write(dict(target_uuid=UUID.upper(), strokes=[MARK] * 129),
                   dict(target_uuid=PAPER["uuid"], strokes=[MARK] * 50))
        for failure in (RpcError(-32004, "Stopped"), TimeoutError("Late stroke"), {"ok": False}):
            self.client.reset_mock()
            rpc = self.client.return_value.call
            rpc.side_effect = [DOC] + [dict(ok=True)] * 130 + [failure]
            with self.assertRaises(RpcError) as caught:
                paint_file(self.tools, self.file, binding=BINDING)
            self.assertEqual(caught.exception.data, dict(phase="stroke", completed=130, requested=179,
                                                        batches=2, operation_index=1, stroke_index=1))
            self.assertEqual(rpc.call_count, 132)
            self.assertEqual(rpc.call_args.args[1]["target_uuid"], PAPER["uuid"])
            self.assertNotIn("expected_run_id", rpc.call_args.args[1])
            self.assertNotIn("expected_layer_uuid", rpc.call_args.args[1])
        self.launcher.assert_not_called()

    def test_generation_guard_in_stroke_contract_only(self):
        validate_params("input.stroke", MARK | PIN)
        validate_params("input.stroke", MARK | PIN | dict(target_layer="Ink", expected_layer_uuid=UUID))
        for params in (MARK | dict(expected_run_id=RUN), MARK | dict(expected_document_generation=3),
                       MARK | dict(target_layer="Ink", expected_layer_uuid=UUID),
                       MARK | PIN | dict(expected_layer_uuid=UUID),
                       MARK | PIN | dict(expected_run_id=""), MARK | PIN | dict(binding=BINDING, target_uuid=UUID)):
            with self.assertRaises(ValueError):
                validate_params("input.stroke", params)
        with self.assertRaises(ValueError):
            check(STROKE_BATCH.schema, dict(strokes=[MARK | PIN], target_layer="Ink"))

    def test_changed_instance_or_document_stops_before_another_batch(self):
        self.write(marks(520))
        self.rpc.side_effect = [PING, DOC] + [dict(ok=True)] * 128 + [
            RpcError(-32004, "Different document", dict(reason="switched"))]
        with self.assertRaises(RpcError) as caught:
            paint_file(self.tools, self.file, **SESSION)
        self.assertEqual(caught.exception.data, dict(phase="stroke", completed=128, requested=520,
                                                    batches=1, operation_index=0, stroke_index=128,
                                                    cause=dict(reason="switched")))
        self.assertEqual(self.rpc.call_count, 131)

    def test_old_runtime_cannot_disable_the_document_guard(self):
        self.write(marks(1))
        self.rpc.side_effect = [dict(run_id=RUN, document_generation=11)]
        with self.assertRaisesRegex(RpcError, "guarded strokes"):
            paint_file(self.tools, self.file, **SESSION)
        self.assertEqual(self.rpc.call_count, 1)
