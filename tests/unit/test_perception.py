"""Per-stroke measurements and focus checks must follow confirmed edits."""

from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, call, patch

from artlab.adapters.cli import run as cli
from artlab.painting.batch import stroke_batch
from artlab.painting.sequence import paint_sequence
from artlab.protocol.messages import RpcError
from artlab.protocol.models import PAINT_SEQUENCE, STROKE_BATCH
from artlab.protocol.validation import check, validate_params
from tests.unit.test_batch import AFTER, BINDING, BOUND, MARKS, OK, PING
from tests.unit.test_sequence import DOC, IDENTITY, PAINT, ROUTE, STATUS, UID


FOCUS = "e" * 32
LOOK = dict(action="look", focus_id=FOCUS)
BASELINE = dict(focus_id=FOCUS, document_generation=5, reference_revision=10, summary_only=True)
BOUND_ROUTE = dict(binding=BINDING)
OFFSCREEN = ROUTE | dict(target_layer="Ink")
MEASURE = MARKS[1] | dict(feedback=True)
IMPACT = dict(available=True, target=dict(changed_pixels=9), visible=dict(changed_pixels=3), hidden_pixels=6)
MEASURED = OK | dict(impact=IMPACT)


def with_feedback(status):
    return status | dict(artlab_capabilities=status["artlab_capabilities"] | dict(stroke_feedback=True))


class PerceptionTests(unittest.TestCase):
    def setUp(self):
        self.rpc = Mock()

    @contextmanager
    def stroke_sequence(self, first):
        yield self.rpc

    def batch(self, route=BOUND, **options):
        args = route | dict(strokes=MARKS) | options
        check(STROKE_BATCH.schema, args)
        return stroke_batch(self, args)

    def sequence(self, operations, route=ROUTE):
        args = route | dict(operations=operations)
        check(PAINT_SEQUENCE.schema, args)
        return paint_sequence(self, args)

    def test_invalid_requests_do_not_reach_krita(self):
        self.assertEqual(validate_params("input.stroke", MEASURE)["dispatch_mode"], "engine_stroke")
        with self.assertRaises(ValueError):
            validate_params("input.stroke", MEASURE | dict(dispatch_mode="gui_tablet"))
        for invalid in (dict(focus_id="bad"), dict(focus_id=FOCUS, auto_review=True),
                        dict(focus_id=FOCUS, study={}), dict(strokes=[*MARKS, MEASURE | dict(feedback=1)])):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.batch(**invalid)
        self.rpc.assert_not_called()

    def test_late_feedback_requires_support_before_any_edit(self):
        for route, status in ((BOUND, STATUS), (OFFSCREEN, PING)):
            with self.subTest(route=route), self.assertRaises(RpcError) as error:
                self.rpc.reset_mock()
                self.rpc.side_effect = [status]
                self.batch(route, strokes=[MARKS[0], MEASURE])
            self.assertEqual(error.exception.data, dict(phase="preflight", completed=0, requested=2))
            self.assertEqual(self.rpc.call_count, 1)
        self.rpc.reset_mock()
        self.rpc.side_effect = [IDENTITY, DOC]
        with self.assertRaises(RpcError) as error:
            self.sequence([dict(op="create", name="Scratch"), PAINT | dict(strokes=[MEASURE])])
        self.assertEqual(error.exception.data["completed"], 0)
        self.assertEqual(self.rpc.call_args_list, [call("agent.ping", ROUTE), call("document.info", ROUTE)])

    def test_batch_only_reports_requested_strokes_and_keeps_missing_measurement(self):
        self.rpc.side_effect = [with_feedback(STATUS), OK, MEASURED, OK]
        result = self.batch(strokes=[MARKS[0], MEASURE, MARKS[2] | dict(feedback=True)])
        self.assertEqual(result, dict(ok=True, completed=3, impacts=[
            dict(stroke_index=1, impact=IMPACT), dict(stroke_index=2, impact=dict(available=False))]))
        self.assertEqual(self.rpc.call_args_list[0], call("foreground.control", BOUND_ROUTE | dict(action="status")))
        expected = validate_params("input.stroke", BOUND | MEASURE | dict(dispatch_mode="engine_stroke"))
        self.assertEqual(self.rpc.call_args_list[2], call("input.stroke", expected))

    def test_batch_stops_at_missing_ack_and_keeps_earlier_impact(self):
        for failure in (TimeoutError(), dict(ok=False, impact=IMPACT)):
            with self.subTest(failure=failure), self.assertRaises(RpcError) as error:
                self.rpc.reset_mock()
                self.rpc.side_effect = [with_feedback(PING), MEASURED, failure]
                self.batch(OFFSCREEN, strokes=[MEASURE, MEASURE, MARKS[2]])
            self.assertEqual(error.exception.data, dict(phase="stroke", completed=1, requested=3,
                                                        impacts=[dict(stroke_index=0, impact=IMPACT)]))
            self.assertEqual(self.rpc.call_count, 3)

    def test_sequence_indexes_feedback_per_operation_until_review(self):
        unavailable = dict(available=False, reason="Read failed")
        self.rpc.side_effect = [with_feedback(IDENTITY), DOC, OK, MEASURED, OK, OK | dict(impact=unavailable), AFTER]
        paint = PAINT | dict(strokes=[MEASURE])
        result = self.sequence([PAINT | dict(strokes=[MARKS[0], MEASURE]),
                                dict(op="update", target_layer="Ink", opacity=.5), paint, dict(op="review"), paint])
        self.assertEqual((result["completed"], result["strokes_completed"], result["remaining"]), (4, 3, 1))
        self.assertEqual(result["impacts"], [dict(operation_index=0, stroke_index=1, impact=IMPACT),
                                             dict(operation_index=2, stroke_index=0, impact=unavailable)])
        self.assertEqual(self.rpc.call_args.args[0], "canvas.study")

    def test_sequence_pause_preserves_previous_measurements(self):
        cause = dict(paused=True)
        self.rpc.side_effect = [with_feedback(STATUS), DOC, MEASURED, RpcError(-32004, "Paused", cause)]
        with self.assertRaises(RpcError) as error:
            self.sequence([dict(op="paint", target_uuid=UID, strokes=[MEASURE, MEASURE, MEASURE])], BOUND_ROUTE)
        data = error.exception.data
        self.assertEqual((data["phase"], data["operation_index"], data["stroke_index"]), ("input.stroke", 0, 1))
        self.assertEqual((data["completed"], data["strokes_completed"], data["cause"]), (1, 1, cause))
        self.assertEqual(data["impacts"], [dict(operation_index=0, stroke_index=0, impact=IMPACT)])
        self.assertEqual(self.rpc.call_count, 4)

    def test_focus_look_pins_offscreen_document_and_does_not_rebase(self):
        for summary in (False, True):
            with self.subTest(summary=summary):
                self.rpc.reset_mock()
                after = BASELINE | ({} if summary else AFTER | dict(summary_only=False))
                self.rpc.side_effect = [PING, DOC, BASELINE, OK, OK, OK, after]
                result = self.batch(OFFSCREEN, focus_id=FOCUS, summary_only=summary)
                self.assertEqual(result["canvas"], after)
                sent = self.rpc.call_args_list
                self.assertEqual(sent[2], call("canvas.focus", ROUTE | LOOK | dict(summary_only=True)))
                self.assertEqual(sent[-1], call("canvas.focus", ROUTE | LOOK | dict(summary_only=summary)))
                pin = dict(expected_run_id=PING["run_id"], expected_document_generation=5, expected_layer_uuid=UID)
                target = OFFSCREEN | pin | dict(dispatch_mode="engine_stroke")
                self.assertEqual(sent[3:-1], [call("input.stroke", validate_params("input.stroke", target | mark))
                                               for mark in MARKS])

    def test_stale_focus_or_document_switch_prevents_first_stroke(self):
        for route, replies in ((BOUND, [RpcError(-32003, "Expired focus")]), (BOUND, [{}]), (BOUND, [None]),
                               (OFFSCREEN, [PING, DOC, BASELINE | dict(focus_id="b" * 32)]),
                               (OFFSCREEN, [PING, DOC, BASELINE | dict(document_generation=6)])):
            with self.subTest(route=route, response=replies[-1]), self.assertRaises(RpcError) as error:
                self.rpc.reset_mock()
                self.rpc.side_effect = replies
                self.batch(route, focus_id=FOCUS)
            self.assertEqual(error.exception.data, dict(phase="preflight", completed=0, requested=3))
            self.assertEqual(self.rpc.call_args.args[0], "canvas.focus")

    def test_focus_expiry_after_edit_keeps_confirmed_impact(self):
        for response in (RpcError(-32003, "Expired focus"), {}, BASELINE | dict(focus_id="a" * 32)):
            self.rpc.side_effect = [with_feedback(STATUS), BASELINE, MEASURED, response]
            with self.assertRaises(RpcError) as error:
                self.batch(strokes=[MEASURE], focus_id=FOCUS)
            self.assertEqual(error.exception.data, dict(phase="focus", completed=1, requested=1,
                                                        impacts=[dict(stroke_index=0, impact=IMPACT)]))
            self.assertEqual(self.rpc.call_args, call("canvas.focus", BOUND_ROUTE | LOOK | dict(summary_only=False)))

    def test_cli_never_overwrites_reference_or_work(self):
        rect = '{"x":0,"y":0,"width":8,"height":8}'
        with TemporaryDirectory() as directory, patch("artlab.adapters.cli.PaintingTools") as service:
            existing = Path(directory) / "reference.png"
            existing.write_bytes(b"untouched")
            for command in (["focus", "--action", "set", "--regions", "[" + rect + "]"],
                            ["layer-contribution", "--crop-rect", rect, "--layer-name", "Ink"]):
                for path in (existing, existing.with_suffix(".kra")):
                    with self.assertRaisesRegex(ValueError, "already exists|new .png"):
                        cli([*command, "--out-image", str(path)])
            self.assertEqual(existing.read_bytes(), b"untouched")
            service.assert_not_called()
