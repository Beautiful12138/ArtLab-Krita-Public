"""A batch keeps one route and stops at the first unconfirmed command."""
import os
import unittest
from unittest.mock import call, patch

from artlab.painting.tools import PaintingTools
from artlab.protocol.messages import RpcError
from artlab.session.config import Config


RUN = "a" * 32
BINDING = RUN + "." + "b" * 32
BOUND = dict(binding=BINDING, target_uuid="{12345678-abcd-abcd-abcd-123456789abc}")
INK = dict(target_layer="Ink")
MARKS = [dict(points=[dict(x=x, y=2)]) for x in (10, 20, 30)]
OK = {"ok": True}
BEFORE = dict(reference_id="c" * 32, document_generation=5)
AFTER = dict(mimeType="image/png", base64="aQ==", changed_pixels=0, changed_bounds=None)
PING = dict(run_id="55555555-4444-3333-2222-111111111111", document_generation=5,
            artlab_capabilities={"guarded_strokes": True})
DOC = dict(layers=[dict(name="Ink", uuid=BOUND["target_uuid"])])


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, KRITA_AGENT_PROJECT_ROOT="", KRITA_AGENT_PROJECT_NAME=""))
        self.tools = PaintingTools(Config.load("batch-test"))
        self.addCleanup(self.tools.close)
        self.launcher = self.enterContext(patch.object(self.tools.sessions, "_launcher"))
        self.client = self.enterContext(patch("artlab.session.foreground._client"))
        self.rpc = self.client.return_value.call

    def batch(self, **options):
        return self.tools.call("krita_stroke_batch", {"strokes": MARKS} | options)

    def test_invalid_routes_and_late_errors_precede_any_rpc(self):
        invalid = [{}, dict(binding=BINDING), dict(target_uuid=BOUND["target_uuid"]),
                   INK | {"binding": BINDING}, INK | BOUND, BOUND | {"session_id": "other"}]
        for route in (INK, BOUND):
            invalid.extend([
                route | dict(strokes=[*MARKS, dict(points=[dict(x=9, y=3, pressure=2)])]),
                route | dict(strokes=[*MARKS, MARKS[0] | dict(target_layer="Other")]),
                route | dict(study=dict(views=[{}, dict(source="before")])),
                route | dict(study=dict(views=[dict(focus_changes=True)])),
                route | dict(auto_review=True, study={}),
                route | dict(summary_only=True),
                route | dict(summary_only=True, study=dict(max_side=10000)),
            ])
        for options in invalid:
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.batch(**options)
        self.client.assert_not_called()
        self.launcher.assert_not_called()

    def test_expired_reference_aborts_before_painting(self):
        study = dict(compare_to="c" * 32, views=[dict(source="difference")], remember=True, max_side=800)
        self.rpc.side_effect = RpcError(-32003, "Expired reference")
        with self.assertRaises(RpcError) as raised:
            self.batch(**BOUND, study=study)
        self.assertEqual(raised.exception.code, -32003)
        self.assertEqual(raised.exception.data, dict(phase="preflight", completed=0, requested=3))
        self.rpc.assert_called_once_with("canvas.study", study | dict(binding=BINDING, remember=False, max_side=32))
        self.launcher.assert_not_called()

    def test_named_batch_pins_target_and_reports_partial_receipts(self):
        rpc = self.launcher.return_value.client.call
        ping = PING | dict(artlab_capabilities=dict(guarded_strokes=True, history_marks=True))
        receipt = "c"*32
        rpc.side_effect = [ping, DOC | dict(history=dict(enabled=True)), OK | dict(mark_id=receipt),
                           RpcError(-32004, "Document changed")]
        with self.assertRaises(RpcError) as caught:
            self.batch(**INK, part="ear", session_id="study")
        self.assertEqual(caught.exception.data["marks"], [dict(stroke_index=0, mark_id=receipt)])
        for sent in rpc.call_args_list[-2:]:
            self.assertEqual(sent.args[1]["expected_layer_uuid"], BOUND["target_uuid"])
            self.assertEqual(sent.args[1]["expected_document_generation"], 5)
        self.rpc.side_effect = [dict(paused=True, artlab_capabilities=ping["artlab_capabilities"])]
        with self.assertRaisesRegex(RpcError, "paused"):
            self.batch(**BOUND, part="ear")
        self.assertEqual(self.rpc.call_count, 1)

    def test_invalid_part_names_reject_the_whole_batch(self):
        for name in ("", "眼\n", "\u3000眼", "左\x7f眼", "眼"*97):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.batch(**BOUND, strokes=[MARKS[0], MARKS[1] | dict(part=name)])
        self.rpc.assert_not_called()

    def test_override_probe_must_be_acknowledged_before_the_first_stroke(self):
        view = dict(overrides=[dict(layer_name="Ink", visible=False)])
        study = dict(views=[{}, view], remember=True)
        for reply in (RpcError(-32602, "Unknown field"), dict(panels=[{}, {}])):
            self.rpc.reset_mock()
            self.rpc.side_effect = [reply]
            with self.assertRaises(RpcError) as raised:
                self.batch(**BOUND, study=study)
            self.assertEqual(raised.exception.data, dict(phase="preflight", completed=0, requested=3))
            self.rpc.assert_called_once_with("canvas.study", study | dict(binding=BINDING, remember=False, max_side=32))
        preview = AFTER | dict(panels=[{}, view])
        self.rpc.side_effect = [preview, OK, OK, OK, preview]
        result = self.batch(**BOUND, study=study)
        self.assertEqual(result["canvas"], preview)
        self.rpc.assert_called_with("canvas.study", study | dict(binding=BINDING))

    def test_offscreen_overrides_guard_the_probe_each_stroke_and_the_final_study(self):
        view = dict(overrides=[dict(layer_name="Ink", opacity=.25)])
        study = dict(views=[view], remember=True)
        ping = PING | dict(artlab_capabilities=dict(guarded_strokes=True, guarded_operations=True,
                                                   study_overrides=True, stroke_feedback=True))
        preview = AFTER | dict(panels=[view], document_generation=5)
        rpc = self.launcher.return_value.client.call
        for replies in ([PING], [ping, DOC, preview | dict(document_generation=6)]):
            rpc.reset_mock()
            rpc.side_effect = replies
            with self.assertRaises(RpcError) as error:
                self.batch(**INK, session_id="study", study=study)
            self.assertEqual(error.exception.data, dict(phase="preflight", completed=0, requested=3))
            self.assertNotIn("input.stroke", [c.args[0] for c in rpc.call_args_list])

        guard = dict(expected_run_id=PING["run_id"], expected_document_generation=5, session_id="study")
        rpc.reset_mock()
        rpc.side_effect = [ping, DOC, preview, OK, OK, OK, preview]
        self.batch(**INK, session_id="study", study=study, strokes=[MARKS[0] | dict(feedback=True), *MARKS[1:]])
        calls = rpc.call_args_list
        self.assertEqual(calls[2], call("canvas.study", study | guard | dict(remember=False, max_side=32)))
        self.assertEqual(calls[-1], call("canvas.study", study | guard))
        for c in calls[3:-1]:
            method, params = c.args
            self.assertEqual(method, "input.stroke")
            self.assertEqual({k: params[k] for k in guard}, guard)
            self.assertEqual(params["expected_layer_uuid"], BOUND["target_uuid"])

        # The service can reject a concurrent document switch after a successful probe.
        rpc.reset_mock()
        rpc.side_effect = [ping, DOC, preview, RpcError(-32004, "Document changed")]
        with self.assertRaises(RpcError) as error:
            self.batch(**INK, session_id="study", study=study)
        self.assertEqual(error.exception.data, dict(phase="stroke", completed=0, requested=3))
        self.assertEqual(rpc.call_count, 4)

    def test_paused_or_timed_out_stroke_stops_without_retry_or_undo(self):
        for failure in (RpcError(-32004, "Paused"), TimeoutError("No acknowledgment")):
            with self.subTest(failure=failure):
                self.client.reset_mock()
                self.rpc.side_effect = [{"ok": True}, failure]
                with self.assertRaises(RpcError) as raised:
                    self.batch(**BOUND, study={})
                self.assertEqual(raised.exception.code, -32004)
                self.assertEqual(raised.exception.data, dict(phase="stroke", completed=1, requested=3))
                self.assertEqual(self.client.call_args_list, [call(RUN, self.tools.sessions.config.timeout)] * 2)
                self.assertEqual([args[0] for args, _ in self.rpc.call_args_list], ["input.stroke"] * 2)
                for x, (args, _) in zip((10, 20), self.rpc.call_args_list, strict=True):
                    self.assertEqual(args[1]["points"][0]["x"], x)
                    self.assertEqual(args[1]["target_uuid"], BOUND["target_uuid"])
                self.launcher.assert_not_called()

    def test_study_failure_reports_all_acknowledged_strokes(self):
        cause = dict(reason="Expired binding")
        self.rpc.side_effect = [OK, OK, OK, RpcError(-32004, "Stopped", cause)]
        with self.assertRaises(RpcError) as raised:
            self.batch(**BOUND, study=dict(views=[dict(mode="values")]))
        self.assertEqual(raised.exception.data, dict(phase="study", completed=3, requested=3, cause=cause))
        self.assertEqual([args[0] for args, _ in self.rpc.call_args_list], ["input.stroke"] * 3 + ["canvas.study"])
        self.launcher.assert_not_called()

    def test_offscreen_preflight_strokes_and_feedback_use_one_launcher(self):
        self.tools.sessions._active_sessions.add("study")
        launcher = self.launcher.return_value
        preview = dict(mimeType="image/png", base64="aQ==")
        launcher.client.call.side_effect = [{}, OK, OK, OK, preview]
        study = dict(layer_name="Ink", remember=True)
        result = self.batch(**INK, study=study)
        self.assertEqual(result, dict(ok=True, completed=3, canvas=preview))
        self.client.assert_not_called()
        self.launcher.assert_called_once_with("study")
        launcher.operation_lock.__enter__.assert_called_once()
        launcher.operation_lock.__exit__.assert_called_once()
        sent = launcher.client.call.call_args_list
        self.assertEqual([args[0] for args, _ in sent], ["canvas.study"] + ["input.stroke"] * 3 + ["canvas.study"])
        for args, _ in sent:
            self.assertEqual(args[1]["session_id"], "study")
        for args, _ in sent[1:-1]:
            self.assertEqual(args[1]["target_layer"], "Ink")
            self.assertEqual(args[1]["dispatch_mode"], "engine_stroke")
        self.assertEqual(sent[-1], call("canvas.study", study | {"session_id": "study"}))

    def test_no_observation_by_default(self):
        self.rpc.return_value = OK
        self.assertEqual(self.batch(**BOUND), dict(ok=True, completed=3))
        self.assertEqual([args[0] for args, _ in self.rpc.call_args_list], ["input.stroke"] * 3)

    def test_auto_review_bound_composite_and_focused_panels(self):
        bounds = dict(x=8, y=0, width=24, height=5)
        self.rpc.side_effect = [BEFORE, OK, OK, OK, AFTER | dict(changed_pixels=30, changed_bounds=bounds)]
        canvas = self.batch(**BOUND, auto_review=True)["canvas"]
        self.assertEqual(canvas["changed_bounds"], bounds)
        self.assertEqual(canvas["compare_to"], BEFORE["reference_id"])
        self.assertIn("base64", canvas)
        sent = self.rpc.call_args_list
        self.assertEqual(sent[0], call("canvas.study", dict(binding=BINDING, remember=True, max_side=32)))
        self.assertEqual([args[0] for args, _ in sent], ["canvas.study"] + ["input.stroke"] * 3 + ["canvas.study"])
        for args, _ in sent:
            self.assertEqual(args[1]["binding"], BINDING)
        after = sent[-1].args[1]
        self.assertNotIn("layer_name", after)
        self.assertEqual(after["compare_to"], BEFORE["reference_id"])
        self.assertEqual(after["columns"], 2)
        self.assertEqual([(v["source"], v.get("focus_changes", False)) for v in after["views"]],
                         [("current", False), ("before", True), ("current", True), ("difference", True)])

    def test_auto_review_stops_on_missing_reference_pause_or_failed_final_study(self):
        for replies, phase, completed in (
            ([{}], "preflight", 0),
            ([dict(reference_id="bad")], "preflight", 0),
            ([BEFORE, OK, RpcError(-32004, "Paused")], "stroke", 1),
            ([BEFORE, OK, {"ok": False}], "stroke", 1),
            ([BEFORE, OK, OK, OK, RpcError(-32004, "Expired binding")], "study", 3),
            ([BEFORE, OK, OK, OK, {}], "study", 3),
        ):
            with self.subTest(phase=phase, replies=replies):
                self.rpc.reset_mock()
                self.rpc.side_effect = replies
                with self.assertRaises(RpcError) as raised:
                    self.batch(**BOUND, auto_review=True)
                self.assertEqual(raised.exception.data, dict(phase=phase, completed=completed, requested=3))
                self.assertEqual(self.rpc.call_count, len(replies))
                self.launcher.assert_not_called()

    def test_auto_review_offscreen_pins_target_and_keeps_zero_change_summary(self):
        rpc = self.launcher.return_value.client.call
        rpc.side_effect = [PING, DOC, BEFORE, OK, OK, OK, AFTER.copy()]
        canvas = self.batch(**INK, session_id="study", auto_review=True, summary_only=True)["canvas"]
        self.client.assert_not_called()
        self.launcher.assert_called_once_with("study")
        self.assertTrue(canvas["summary_only"])
        self.assertEqual(canvas["changed_pixels"], 0)
        self.assertIsNone(canvas["changed_bounds"])
        self.assertEqual(canvas["compare_to"], BEFORE["reference_id"])
        self.assertNotIn("base64", canvas)
        self.assertNotIn("mimeType", canvas)
        for args, _ in rpc.call_args_list:
            method, p = args
            self.assertEqual(p["session_id"], "study")
            if method == "input.stroke":
                self.assertEqual(p["expected_document_generation"], 5)
                self.assertEqual(p["expected_run_id"], PING["run_id"])
                self.assertEqual(p["expected_layer_uuid"], BOUND["target_uuid"])
            if method == "canvas.study":
                self.assertEqual(p["max_side"], 32)

    def test_auto_review_offscreen_preflight_detects_document_switch(self):
        rpc = self.launcher.return_value.client.call
        rpc.side_effect = [PING, DOC, BEFORE | dict(document_generation=6)]
        with self.assertRaises(RpcError) as raised:
            self.batch(**INK, session_id="study", auto_review=True)
        self.assertEqual(raised.exception.data, dict(phase="preflight", completed=0, requested=3))
        self.assertNotIn("input.stroke", [args[0] for args, _ in rpc.call_args_list])

    def test_explicit_study_summary_still_remembers_and_hides_image(self):
        self.rpc.side_effect = [OK, OK, OK, BEFORE | AFTER]
        result = self.batch(**BOUND, study=dict(max_side=1024, remember=True), summary_only=True)
        self.assertEqual(result["canvas"]["reference_id"], BEFORE["reference_id"])
        self.assertNotIn("base64", result["canvas"])
        self.rpc.assert_called_with("canvas.study", dict(binding=BINDING, remember=True, max_side=32))
