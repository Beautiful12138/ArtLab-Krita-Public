"""Client controls that must hold even when the native side stops replying."""

from contextlib import contextmanager
from math import dist
import unittest
from unittest.mock import Mock

from artlab.painting.batch import prepare_batch
from artlab.painting.curves import expand_stroke
from artlab.painting.sequence import paint_sequence, prepare_sequence
from artlab.protocol.messages import RpcError
from artlab.protocol.models import PAINT_SEQUENCE
from artlab.protocol.validation import check
from tests.unit.test_batch import AFTER, BINDING, BOUND, MARKS, OK, PING


ROUTE = {"session_id": "example"}
UID = BOUND["target_uuid"]
INK = dict(name="Ink", uuid=UID, type="KisPaintLayer", visible=True, editable=True)
DOC = dict(mode="paint", width=128, height=96, layers=[INK])
IDENTITY = PING | dict(artlab_capabilities=dict(guarded_operations=True, selection_alpha=True, study_layers=True))
STATUS = dict(connected=True, paused=False, artlab_capabilities=IDENTITY["artlab_capabilities"])
PAINT = dict(op="paint", target_layer="Ink", strokes=MARKS)
CURVE = dict(bezier=True, taper_end=.2, points=[
    dict(x=0, y=0, pressure=.1, dt_ms=2), dict(x=0, y=100), dict(x=100, y=100),
    dict(x=100, y=0, pressure=.9, dt_ms=200)])


class Curves(unittest.TestCase):
    def test_adaptive_sampling_keeps_geometry_dynamics_and_time(self):
        strokes, _ = prepare_batch(dict(target_layer="Ink", strokes=[CURVE]))
        stroke, = strokes
        self.assertNotIn("bezier", stroke)
        self.assertEqual(stroke["taper_end"], .2)
        points = stroke["points"]
        self.assertEqual(points[0]["pressure"], .1)
        self.assertEqual(points[-1]["pressure"], .9)
        self.assertAlmostEqual(sum(p["dt_ms"] for p in points), 202)
        peak = max(points, key=lambda p: p["y"])
        self.assertEqual((peak["x"], peak["y"]), (50, 75))
        self.assertAlmostEqual(peak["pressure"], .5)
        coords = [(p["x"], p["y"]) for p in points]
        self.assertTrue(all(dist(a, b) <= 3 for a, b in zip(coords, coords[1:])))
        self.assertIn("bezier", CURVE)

    def test_multiple_cubics_and_closed_reversals(self):
        pts = [dict(x=x, y=4) for x in (0, 100, -100, 0, -5, 10, 20)]
        result = expand_stroke(dict(bezier=True, points=pts))["points"]
        self.assertGreater(max(p["x"] for p in result), 28)
        self.assertLess(min(p["x"] for p in result), -28)
        self.assertEqual(result[-1]["x"], 20)
        self.assertAlmostEqual(sum(p.get("dt_ms", 8) for p in result), 24)

    def test_invalid_cubics_never_become_marks(self):
        for extra in (dict(smooth=True), dict(coord_space="document"), dict(points=MARKS[0]["points"]),
                      dict(points=CURVE["points"][:1] + [dict(x=1, y=2, pressure=.4)] + CURVE["points"][2:]),
                      dict(points=[dict(x=x, y=0) for x in (0, 30000, 60000, 90000)])):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                expand_stroke(CURVE | extra)


class Sequences(unittest.TestCase):
    def setUp(self):
        self.call = Mock()

    @contextmanager
    def stroke_sequence(self, route):
        yield self.call

    def run_ops(self, operations, route=ROUTE, **options):
        args = route | dict(operations=operations) | options
        check(PAINT_SEQUENCE.schema, args)
        return paint_sequence(self, args)

    def test_late_errors_and_routing_do_not_send_edits(self):
        invalid = [dict(op="alpha"), dict(op="alpha", created="Unknown"),
                   dict(op="clear", name="Ink"), dict(op="paint", target_uuid=UID, strokes=MARKS),
                   dict(op="update", target_layer="Ink"), dict(op="rectangle"), dict(op="polygon"),
                   dict(op="review", study=dict(views=[dict(layers=["Ink", "Ink"])])),
                   dict(op="paint", target_layer="Ink", strokes=[CURVE | dict(smooth=True)]),
                   dict(op="paint", target_layer="Ink", strokes=MARKS * 42)]
        for item in invalid:
            with self.subTest(item=item), self.assertRaises(ValueError):
                self.run_ops([PAINT, dict(op="review"), item])
        for route in ({}, ROUTE | {"binding": BINDING}):
            with self.assertRaises(ValueError):
                self.run_ops([PAINT], route)
        self.call.assert_not_called()

    def test_new_layer_pinned_and_tail_discarded(self):
        self.call.side_effect = [IDENTITY, DOC, dict(active=False), dict(ok=True, layer=dict(name="A", uuid=UID)),
                                 OK, dict(active=True), AFTER]
        result = self.run_ops([dict(op="create", name="A"), dict(op="paint", created="A", strokes=[CURVE]),
                               dict(op="alpha", target_layer="Ink"), dict(op="review"), dict(op="clear")])
        self.assertEqual((result["next_index"], result["completed"], result["remaining"]), (4, 3, 1))
        self.assertEqual(result["created"]["A"], UID)
        sent = [c.args for c in self.call.call_args_list[3:]]
        self.assertEqual([name for name, _ in sent], ["layer.create", "input.stroke", "selection.alpha", "canvas.study"])
        for method, args in sent:
            self.assertEqual(args["expected_run_id"], IDENTITY["run_id"])
            self.assertEqual(args["expected_document_generation"], 5)
            if method in ("input.stroke", "selection.alpha"):
                self.assertEqual(args["expected_layer_uuid"], UID)

    def test_review_reference_failure_precedes_edits(self):
        self.call.side_effect = [IDENTITY, DOC, RpcError(-32003, "Expired")]
        with self.assertRaises(RpcError) as failure:
            self.run_ops([PAINT, dict(op="review", study=dict(compare_to="c"*32, remember=True))])
        self.assertEqual(failure.exception.data["completed"], 0)
        self.assertFalse(self.call.call_args.args[1]["remember"])

    def test_override_preflight_with_existing_group_and_future_layer(self):
        current = IDENTITY | dict(artlab_capabilities=IDENTITY["artlab_capabilities"] | {"study_overrides": True})
        doc = DOC | dict(layers=[INK, dict(name="Group", type="KisGroupLayer")])
        group = dict(layer_name="Group", visible=False)
        future = dict(layer_name="New", opacity=0, blend_mode="screen")
        view = dict(overrides=[group, future])
        ops = [dict(op="create", name="New"), dict(op="review", study=dict(views=[view], remember=True))]
        probe = AFTER | dict(panels=[dict(overrides=[group])])
        for replies in ([IDENTITY, doc], [current, DOC], [current, doc, RpcError(-32003, "Unsupported tree")],
                        [current, doc, probe, dict(modes=[])]):
            self.call.reset_mock()
            self.call.side_effect = replies
            with self.assertRaises(RpcError) as failure:
                self.run_ops(ops)
            self.assertEqual(failure.exception.data["completed"], 0)
            self.assertNotIn("layer.create", [c.args[0] for c in self.call.call_args_list])
        self.call.reset_mock()
        self.call.side_effect = [current, doc, probe, dict(modes=[dict(id="screen")]),
                                 dict(ok=True, layer=dict(name="New", uuid=UID)), AFTER | dict(panels=[view])]
        result = self.run_ops(ops)
        self.assertEqual(result["canvas"]["panels"], [view])
        first = self.call.call_args_list[2].args[1]
        self.assertEqual(first["views"], [dict(overrides=[group])])
        self.assertFalse(first["remember"])
        self.assertTrue(self.call.call_args.args[1]["remember"])
        self.assertEqual(self.call.call_args.args[1]["views"], [view])

    def test_future_only_panels_probe_native_budgets_before_edits_when_possible(self):
        current = IDENTITY | dict(artlab_capabilities=IDENTITY["artlab_capabilities"] | {"study_overrides": True})
        crop = dict(x=3, y=5, width=14, height=16)
        views = [dict(overrides=[dict(layer_name="New", opacity=0)]),
                 dict(overrides=[dict(layer_name="New", visible=True)], crop_rect=crop)]
        ops = [dict(op="create", name="New"), dict(op="review", study=dict(views=views, remember=True))]
        other = dict(name="Duplicate", type="KisGroupLayer", visible=False)
        doc = DOC | dict(layers=[other, other, dict(name="Mask", type="KisTransparencyMask", visible=True), INK])
        self.call.side_effect = [current, doc, RpcError(-32003, "Document copy too large")]
        with self.assertRaises(RpcError) as failure:
            self.run_ops([dict(op="update", target_layer="Ink", visible=False), *ops])
        self.assertEqual(failure.exception.data["completed"], 0)
        method, probe = self.call.call_args.args
        self.assertEqual(method, "canvas.study")
        unchanged = dict(overrides=[dict(layer_name="Ink", visible=True)])
        self.assertEqual(probe["views"], [unchanged, unchanged | dict(crop_rect=crop)])
        self.assertFalse(probe["remember"])

        # Duplicate names do not invalidate a review targeting only the future layer.
        self.call.side_effect = [current, DOC | dict(layers=[other, other]), AFTER,
                                 dict(ok=True, layer=dict(name="New", uuid=UID)), AFTER | dict(panels=views)]
        self.assertEqual(self.run_ops(ops)["canvas"]["panels"], views)
        self.assertEqual(self.call.call_args.args[1]["views"], views)

    def test_override_node_budget_counts_future_layers_and_duplicate_names(self):
        current = IDENTITY | dict(artlab_capabilities=IDENTITY["artlab_capabilities"] | {"study_overrides": True})
        view = dict(overrides=[dict(layer_name="New", opacity=.5)])
        ops = [dict(op="create", name="New"), dict(op="review", study=dict(views=[view]))]
        self.call.side_effect = [current, DOC | dict(layers=[INK] * 512)]
        with self.assertRaisesRegex(RpcError, "512") as failure:
            self.run_ops(ops)
        self.assertEqual(failure.exception.data["completed"], 0)
        self.assertEqual(self.call.call_count, 2)
        self.call.side_effect = [current, DOC | dict(layers=[INK] * 511),
                                 dict(ok=True, layer=dict(name="New", uuid=UID)), AFTER | dict(panels=[view])]
        self.assertEqual(self.run_ops(ops)["completed"], 1)

    def test_no_implicit_clear_or_retry_on_stop(self):
        self.call.side_effect = [STATUS, DOC, dict(active=False), dict(active=True), OK, RpcError(-32004, "Paused")]
        with self.assertRaises(RpcError) as failure:
            self.run_ops([dict(op="alpha", target_uuid=UID), dict(op="paint", target_uuid=UID, strokes=MARKS),
                          dict(op="clear")], dict(binding=BINDING))
        state = failure.exception.data
        self.assertEqual((state["completed"], state["operation_index"], state["stroke_index"]), (2, 1, 1))
        self.assertTrue(state["selection_active"])
        self.assertEqual(self.call.call_count, 6)
        self.assertTrue(all(c.args[1]["binding"] == BINDING for c in self.call.call_args_list))

    def test_no_writes_on_old_binary_hidden_layer_or_preexisting_selection(self):
        for replies, actions in (([PING], [PAINT]),
                                 ([IDENTITY, DOC], [dict(op="update", target_layer="Ink", visible=False), PAINT]),
                                 ([IDENTITY, DOC, dict(active=False)], [PAINT, dict(op="alpha", target_layer="Ink", mode="intersect")]),
                                 ([IDENTITY, DOC, dict(active=True)], [PAINT, dict(op="clear")])):
            self.call.side_effect = replies
            with self.assertRaises(RpcError) as failure:
                self.run_ops(actions)
            self.assertEqual(failure.exception.data["completed"], 0)

    def test_lasso_fill_preflight_and_existing_clip(self):
        fill = dict(op="fill", target_layer="Ink", color="#C02055")
        current = IDENTITY | dict(artlab_capabilities=IDENTITY["artlab_capabilities"] | {"lasso": True})
        for identity, active in ((IDENTITY, True), (current, False)):
            self.call.side_effect = [identity, DOC, dict(active=active)]
            with self.assertRaises(RpcError) as failure:
                self.run_ops([PAINT, fill])
            self.assertEqual(failure.exception.data["completed"], 0)
        self.call.side_effect = [current, DOC, dict(active=True), dict(ok=True)]
        result = self.run_ops([fill])
        self.assertEqual((result["completed"], result["strokes_completed"]), (1, 0))
        method, params = self.call.call_args.args
        self.assertEqual((method, params["name"], params["expected_layer_uuid"]), ("layer.fill", "Ink", UID))

    def test_replay_uses_offscreen_names_for_aliases(self):
        commands = prepare_sequence([dict(op="create", name="A"), dict(op="paint", created="A", strokes=[CURVE]),
                                     dict(op="alpha", created="A")], {})
        self.assertEqual(commands[1].params["target_layer"], "A")
        self.assertEqual(commands[2].params["name"], "A")
        self.assertNotIn("bezier", commands[1].params)
