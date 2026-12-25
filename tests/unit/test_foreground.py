"""Foreground routing must never allocate an offscreen fallback."""
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from artlab.adapters.cli import run
from artlab.adapters.mcp import Server
from artlab.painting.tools import PaintingTools
from artlab.protocol.messages import ProtocolError, RpcError
from artlab.protocol.models import METHODS
from artlab.protocol.validation import validate_params
from artlab.session.config import Config
from artlab.session.foreground import _discover
from tests.unit.support import tempdir


RUN = "1" * 32
WINDOW = "2" * 32
VIEW = "3" * 32
OTHER = "4" * 32
BINDING = RUN + "." + "5" * 32
LAYER = "{12345678-abcd-abcd-abcd-123456789abc}"
REFERENCE = "{98765432-DCBA-DCBA-DCBA-123456789ABC}"
STROKE = dict(binding=BINDING, target_uuid=LAYER, points=[dict(x=10, y=10)])


class ForegroundTests(unittest.TestCase):
    def setUp(self):
        self.tools = PaintingTools(Config.load("isolated"))
        self.addCleanup(self.tools.close)
        self.enterContext(patch.object(self.tools.sessions, "_launcher", side_effect=AssertionError("offscreen route")))
        self.client = self.enterContext(patch("artlab.session.foreground._client"))
        self.rpc = self.client.return_value.call

    def test_discover_only_ordinary_instances_and_verify_identity(self):
        with patch("artlab.session.foreground.os.listdir", return_value=[
                "krita-agent-default", "artlab-foreground-abc", "artlab-foreground-" + RUN]):
            self.rpc.return_value = {"run_id": OTHER, "protocol_version": "3.2"}
            with self.assertRaises(ProtocolError):
                _discover(None, 2)
            self.client.assert_called_once_with(RUN, 2)

    def test_foreground_notes_require_binding_and_exact_acknowledgment(self):
        note = "a" * 32
        for invalid in [dict(action="notes"), dict(action="note_done", binding=BINDING),
                        dict(action="status", binding=BINDING, note_id=note),
                        dict(action="note_done", binding=BINDING, note_id="invalid")]:
            with self.assertRaises(ValueError):
                self.tools.call("krita_foreground", invalid)
        self.client.assert_not_called()
        self.rpc.return_value = {"notes": []}
        args = dict(binding=BINDING, action="note_done", note_id=note)
        self.assertEqual(self.tools.call("krita_foreground", args), {"notes": []})
        self.rpc.assert_called_once_with("foreground.control", args)

    def test_history_continuation_requires_matching_tool_and_build(self):
        args = dict(path="session.kra", continue_history="timeline.artlab")
        self.assertEqual(validate_params("document.open", args), args)
        for conflict in (dict(history_step=1), dict(history_allow_incomplete=True), dict(mode="paint"),
                         dict(pixel_scale=1), dict(path="session.png"), dict(continue_history="wrong.kra")):
            with self.subTest(conflict=conflict), self.assertRaises(ValueError):
                validate_params("document.open", args | conflict)
        with self.assertRaises(ValueError):
            validate_params("foreground.control", dict(action="attach", continue_history="a.artlab"))
        caps = dict(foreground_projects=True)
        target = dict(run_id=RUN, window_id=WINDOW)
        instance = dict(run_id=RUN, windows=[dict(window_id=WINDOW, views=[])], artlab_capabilities=caps)
        with patch("artlab.session.foreground._discover", return_value=[instance]):
            with self.assertRaises(RpcError):
                self.tools.call("krita_foreground", dict(action="open", **args))
            self.client.assert_not_called()
            caps["history_continuation"] = True
            self.rpc.return_value = dict(binding=BINDING, **target)
            self.tools.call("krita_foreground", dict(action="open", **args))
            self.rpc.assert_called_once_with("foreground.control", dict(action="open", **target) |
                                             {key: str(Path(path).absolute()) for key, path in args.items()})

    def test_explicit_view_and_default(self):
        instance = {"run_id": RUN, "windows": [{"window_id": WINDOW, "views": [
            {"view_id": VIEW, "active": True}, {"view_id": OTHER, "active": False}]}]}
        with patch("artlab.session.foreground._discover", return_value=[instance]):
            for args, expected in [({}, VIEW), ({"view_id": OTHER}, OTHER)]:
                target = dict(run_id=RUN, window_id=WINDOW, view_id=expected)
                self.rpc.return_value = target | {"binding": BINDING}
                bound = self.tools.call("krita_foreground", dict(action="attach", **args))
                self.assertEqual(bound["binding"], BINDING)
                self.rpc.assert_called_with("foreground.control", dict(action="attach", **target))
            self.rpc.return_value = {"run_id": RUN, "window_id": WINDOW, "view_id": OTHER, "binding": BINDING}
            with self.assertRaises(ProtocolError):
                self.tools.call("krita_foreground", {"action": "attach"})

    def test_ambiguous_or_missing_window_never_launches(self):
        windows = [{"window_id": name, "views": []} for name in (WINDOW, OTHER)]
        for choices in ([], windows):
            with patch("artlab.session.foreground._discover", return_value=[{"run_id": RUN, "windows": choices}]):
                with self.assertRaises(RpcError):
                    self.tools.call("krita_foreground", {"action": "new", "width": 5, "height": 6})
        self.rpc.assert_not_called()

    def test_start_is_explicit_and_never_creates_a_duplicate(self):
        instances = [{"pid": 11, "windows": []}]
        with patch("artlab.session.foreground._discover", return_value=instances), \
                patch("artlab.session.foreground.subprocess.Popen") as spawn:
            self.assertEqual(self.tools.call("krita_foreground", {"action": "start"}),
                             {"launched": False, "instances": instances})
            with self.assertRaises(ValueError):
                self.tools.call("krita_foreground", {"action": "start", "run_id": RUN})
            spawn.assert_not_called()
        gui = {"pid": 12, "windows": [{"window_id": WINDOW}]}
        with patch("artlab.session.foreground._discover", side_effect=[[], [gui]]), \
                patch("artlab.session.foreground.find_executable", return_value=Path("bin/krita.exe")), \
                patch("artlab.session.foreground.subprocess.Popen") as spawn:
            spawn.return_value.pid = 12
            spawn.return_value.poll.return_value = None
            self.assertEqual(self.tools.call("krita_foreground", {"action": "start"}),
                             {"launched": True, "instances": [gui]})
            self.assertEqual(spawn.call_args.args[0], [Path("bin/krita.exe"), "--nosplash"])

    def test_foreground_project_routing_and_recovery(self):
        path = str(Path("草稿.kra").absolute())
        target = dict(run_id=RUN, window_id=WINDOW, view_id=VIEW)
        instance = {"run_id": RUN, "artlab_capabilities": {"foreground_projects": True, "foreground_recovery": True},
                    "windows": [{"window_id": WINDOW, "views": [{"view_id": VIEW, "path": path, "active": True}]},
                                {"window_id": OTHER, "views": []}]}
        self.rpc.return_value = target | {"binding": BINDING}
        with patch("artlab.session.foreground._discover", return_value=[instance]), \
                patch("artlab.session.foreground._owner", return_value=OTHER):
            self.tools.call("krita_foreground", dict(action="open", path="草稿.kra"))
            self.rpc.assert_called_with("foreground.control", dict(action="open", run_id=RUN, window_id=WINDOW,
                                                                   path=path, owner_id=OTHER))
            for action in ("resume", "reconnect"):
                args = dict(action=action, run_id=RUN, view_id=VIEW, connection_id=OTHER)
                self.tools.call("krita_foreground", args)
                self.rpc.assert_called_with("foreground.control", dict(**args, window_id=WINDOW, owner_id=OTHER))
                for key in ("view_id", "connection_id", "run_id"):
                    with self.assertRaises(ValueError):
                        self.tools.call("krita_foreground", {k: v for k, v in args.items() if k != key})
            with self.assertRaises(ValueError):
                self.tools.call("krita_foreground", dict(action="attach", owner_id=OTHER))
            instance["artlab_capabilities"] = {}
            with self.assertRaisesRegex(RpcError, "running build"):
                self.tools.call("krita_foreground", dict(action="open", path=path))
        self.assertEqual(self.rpc.call_count, 3)

    def test_foreground_file_constraints(self):
        for fields in (dict(action="open"), dict(action="open", path="x.png"), dict(action="attach", path="x.kra"),
                       dict(action="new", width=2, height=2, path="x.kra"), dict(action="list", connection_id=VIEW)):
            with self.assertRaises(ValueError):
                validate_params("foreground.control", fields)
        for fields in (dict(path="x.kra", update_current=True), dict(binding=BINDING, path="x.png"),
                       dict(binding=BINDING, path="x.kra", copy_only=True, update_current=True)):
            with self.assertRaises(ValueError):
                validate_params("document.save", fields)
        self.tools.call("krita_doc_save", dict(binding=BINDING, path="draft.kra", update_current=True))
        self.rpc.assert_called_once_with("document.save", dict(binding=BINDING, path=str(Path("draft.kra").absolute()),
                                                               update_current=True))

    def test_bound_calls_are_stateless_and_never_retried(self):
        self.rpc.side_effect = RpcError(-32004, "paused")
        with self.assertRaisesRegex(RpcError, "paused"):
            self.tools.call("krita_stroke", STROKE)
        self.client.assert_called_once_with(RUN, self.tools.sessions.config.timeout)
        self.rpc.assert_called_once()
        self.assertEqual(self.rpc.call_args.args[1]["dispatch_mode"], "engine_stroke")

    def test_foreground_preview_returns_the_swatch_without_server_output(self):
        output = dict(output_path="preview.png")
        self.assertEqual(validate_params("brush.preview", output), output)
        for extra in (output, {"session_id": "other"}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                self.tools.call("krita_brush_preview", dict(binding=BINDING, **extra))
        self.client.assert_not_called()
        self.rpc.return_value = {"brush": {"size": 18}, "mimeType": "image/png", "base64": "YQ=="}
        with patch("artlab.adapters.cli.PaintingTools", return_value=self.tools):
            result = run(["brush-preview", "--binding", BINDING, "--preset-name", "b) Basic-2 Opacity", "--size", "18"])
        self.assertEqual(result, self.rpc.return_value)
        self.rpc.assert_called_once_with("brush.preview", dict(binding=BINDING, preset_name="b) Basic-2 Opacity", size=18))

    def test_foreground_edits_and_previews_stop_after_one_rpc(self):
        cases = [
            ("brush.preview", dict(preset_name="b) Basic-2 Opacity")),
            ("layer.create", dict(name="Ink", placement="inside", reference_uuid=REFERENCE)),
            ("layer.select", dict(target_uuid=LAYER)),
            ("layer.update", dict(target_uuid=LAYER, visible=False)),
            ("layer.reorder", dict(target_uuid=LAYER, placement="above", reference_uuid=REFERENCE)),
            ("layer.delete", dict(target_uuid=LAYER)),
            ("layer.duplicate", dict(target_uuid=LAYER, new_name="Copy")),
            ("layer.merge_down", dict(target_uuid=LAYER, reference_uuid=REFERENCE)),
            ("layer.clip", dict(target_uuid=LAYER, group_name="Stack", new_name="Glow")),
            ("layer.transform", dict(target_uuid=LAYER, scope="selection", angle=15)),
            ("layer.filter", dict(target_uuid=LAYER, scope="layer", effect="levels", gamma=1.5)),
            ("layer.filter_preview", dict(target_uuid=LAYER, scope="selection", effect="hsv", hue=12)),
            ("layer.mask", dict(target_uuid=LAYER, action="create", mask_name="Contour")),
            ("layer.mask", dict(target_uuid=LAYER, action="replace", mask_uuid=REFERENCE)),
            ("layer.mask", dict(target_uuid=LAYER, action="remove", mask_uuid=REFERENCE)),
            ("selection.rectangle", dict(x=0, y=0, width=10, height=20)),
            ("selection.alpha", dict(target_uuid=LAYER, mode="add")),
            ("selection.polygon", dict(points=[dict(x=0, y=0), dict(x=1.5, y=10), dict(x=10, y=0)])),
            ("selection.feather", dict(radius=2)),
            ("selection.invert", {}),
            ("selection.clear", {}),
            ("history.undo", {}),
            ("history.redo", dict(steps=1)),
        ]
        for method, fields in cases:
            args = dict(binding=BINDING, **fields)
            for reason in ("paused", "binding expired"):
                with self.subTest(method=method, reason=reason):
                    self.client.reset_mock()
                    self.rpc.side_effect = RpcError(-32004, reason)
                    with self.assertRaisesRegex(RpcError, reason):
                        self.tools.call(METHODS[method].tool, args)
                    self.client.assert_called_once_with(RUN, self.tools.sessions.config.timeout)
                    self.rpc.assert_called_once_with(method, args)

    def test_layer_target_depends_on_route(self):
        for method in ("layer.select", "layer.update", "layer.reorder", "layer.delete", "layer.duplicate",
                       "layer.merge_down", "layer.mask", "layer.clip", "layer.transform", "layer.filter", "layer.filter_preview"):
            offscreen = {
                "layer.reorder": dict(placement="top"),
                "layer.mask": dict(action="create", mask_name="Contour"),
                "layer.clip": dict(group_name="Stack", new_name="Glow"),
                "layer.transform": dict(scope="layer", dx=4),
                "layer.filter": dict(scope="layer", effect="gaussian_blur", radius=3.25),
                "layer.filter_preview": dict(scope="selection", effect="burn", tone="midtones", exposure=0.15),
            }.get(method, {})
            bound = offscreen | {"binding": BINDING}
            if method == "layer.merge_down":
                bound["reference_uuid"] = REFERENCE
            named = offscreen | {"name": "Ink"}
            self.assertEqual(validate_params(method, named), named)
            for args in (offscreen, offscreen | {"target_uuid": LAYER}, named | {"target_uuid": LAYER},
                         bound, bound | {"name": "Ink"}, bound | {"name": "Ink", "target_uuid": LAYER},
                         bound | {"target_uuid": "bad"}, bound | {"target_uuid": LAYER, "session_id": "other"}):
                with self.subTest(method=method, args=args), self.assertRaises(ValueError):
                    validate_params(method, args)

    def test_cli_study_and_batch_input_files(self):
        views = [dict(mode="values"), dict(source="before", mirror=True)]
        strokes = [dict(points=[dict(x=1, y=2)], size=2.5)]
        with tempdir() as directory, patch("artlab.adapters.cli.PaintingTools", return_value=self.tools):
            path = Path(directory)
            self.rpc.return_value = dict(mimeType="image/png", base64="iVBORw0KGgo=")
            run(["study", "--binding", BINDING, "--max-side", "320", "--compare-to", RUN,
                 "--views", json.dumps(views), "--out-image", str(path / "study.png")])
            self.rpc.assert_called_once_with("canvas.study", dict(binding=BINDING, max_side=320, compare_to=RUN, views=views))
            self.assertTrue((path / "study.png").is_file())
            source = path / "strokes.json"
            source.write_text(json.dumps(strokes), encoding="utf-8-sig")
            batch = ["stroke-batch", "--binding", BINDING, "--target-uuid", LAYER]
            with patch.object(self.tools, "call", return_value=self.rpc.return_value) as call:
                run([*batch, "--strokes-file", str(source), "--out-image", str(path / "batch.png")])
                call.assert_called_once_with("krita_stroke_batch", dict(binding=BINDING, target_uuid=LAYER,
                                                                       strokes=strokes, study={}))
                self.assertTrue((path / "batch.png").is_file())
                run([*batch, "--strokes", json.dumps(strokes), "--study", '{"max_side":320}'])
                call.assert_called_with("krita_stroke_batch", dict(binding=BINDING, target_uuid=LAYER,
                                                                  strokes=strokes, study=dict(max_side=320)))
                for args in (batch, [*batch, "--strokes", "[]", "--strokes-file", str(source)],
                             ["stroke"], ["pixel-stroke"], ["selection-polygon"]):
                    with self.subTest(args=args), self.assertRaises(ValueError):
                        run(args)
                self.assertEqual(call.call_count, 2)

    def test_cli_histogram_and_filters(self):
        self.rpc.return_value = {"ok": True}
        target = dict(binding=BINDING, target_uuid=LAYER)
        with patch("artlab.adapters.cli.PaintingTools", return_value=self.tools):
            run(["canvas-histogram", "--binding", BINDING, "--bins", "64", "--layer-name", "Ink",
                 "--crop-rect", '{"x":1,"y":2,"width":80,"height":96}'])
            self.rpc.assert_called_once_with("canvas.histogram", dict(
                binding=BINDING, bins=64, layer_name="Ink", crop_rect=dict(x=1, y=2, width=80, height=96)))
            self.rpc.reset_mock()
            run(["layer-filter-preview", "--binding", BINDING, "--target-uuid", LAYER, "--scope", "selection",
                 "--effect", "curves", "--channel", "red", "--points", '[{"x":0,"y":0.25},{"x":1,"y":1}]'])
            self.rpc.assert_called_once_with("layer.filter_preview", dict(
                **target, scope="selection", effect="curves", channel="red", points=[dict(x=0, y=0.25), dict(x=1, y=1)]))
            self.rpc.reset_mock()
            run(["layer-filter", "--binding", BINDING, "--target-uuid", LAYER, "--scope", "layer",
                 "--effect", "color_balance", "--tone", "shadows", "--cyan-red", "-25", "--mix", "0.65",
                 "--no-preserve-luminosity", "--return-canvas"])
            self.rpc.assert_called_once_with("layer.filter", dict(
                **target, scope="layer", effect="color_balance", tone="shadows", cyan_red=-25, mix=0.65,
                preserve_luminosity=False, return_canvas=True))

    def test_cli_blend_modes_clip_and_transform(self):
        self.rpc.return_value = {"ok": True}
        target = dict(binding=BINDING, target_uuid=LAYER)
        with patch("artlab.adapters.cli.PaintingTools", return_value=self.tools):
            run(["layer-blend-modes", "--binding", BINDING])
            self.rpc.assert_called_once_with("layer.blend_modes", dict(binding=BINDING))
            self.rpc.reset_mock()
            run(["layer-clip", "--binding", BINDING, "--target-uuid", LAYER, "--group-name", "Stack",
                 "--new-name", "Glow", "--opacity", "0.4", "--blend-mode", "screen"])
            self.rpc.assert_called_once_with("layer.clip", dict(
                **target, group_name="Stack", new_name="Glow", opacity=0.4, blend_mode="screen"))
            self.rpc.reset_mock()
            run(["layer-transform", "--binding", BINDING, "--target-uuid", LAYER, "--scope", "selection",
                 "--angle", "-15", "--scale-y", "1.2", "--pivot", '{"x":-2,"y":4.5}'])
            self.rpc.assert_called_once_with("layer.transform", dict(
                **target, scope="selection", angle=-15, scale_y=1.2, pivot=dict(x=-2, y=4.5)))
            self.rpc.reset_mock()
            run(["layer-transform", "--binding", BINDING, "--target-uuid", LAYER, "--scope", "layer",
                 "--corners", '[{"x":1,"y":2},{"x":12,"y":3},{"x":9,"y":8},{"x":0,"y":7}]'])
            self.rpc.assert_called_once_with("layer.transform", dict(**target, scope="layer", corners=[
                dict(x=1, y=2), dict(x=12, y=3), dict(x=9, y=8), dict(x=0, y=7)]))

    def test_mask_action_requires_exactly_one_identifier(self):
        for parent in (dict(name="Ink"), dict(binding=BINDING, target_uuid=LAYER)):
            for action in ("create", "replace", "remove"):
                fields = parent | dict(action=action)
                by_name, by_id = dict(mask_name="Contour"), dict(mask_uuid=REFERENCE)
                expected, invalid = (by_name, by_id) if action == "create" else (by_id, by_name)
                self.assertEqual(validate_params("layer.mask", fields | expected), fields | expected)
                for extra in ({}, invalid, by_name | by_id, dict(mask_uuid="bad"), dict(mask_name="")):
                    with self.subTest(fields=fields, extra=extra), self.assertRaises(ValueError):
                        validate_params("layer.mask", fields | extra)

    def test_cli_polygon_and_mask_keep_identity_and_vertex_fields(self):
        self.rpc.return_value = {"ok": True}
        with patch("artlab.adapters.cli.PaintingTools", return_value=self.tools):
            run(["selection-polygon", "--binding", BINDING, "--points", '[{"x":1.5,"y":0},{"x":9,"y":4},{"x":0,"y":8}]',
                 "--no-antialias", "--mode", "add", "--feather", "3"])
            self.rpc.assert_called_once_with("selection.polygon", dict(
                binding=BINDING, antialias=False, mode="add", feather=3,
                points=[dict(x=1.5, y=0), dict(x=9, y=4), dict(x=0, y=8)]))
            self.rpc.reset_mock()
            run(["layer-mask", "--binding", BINDING, "--target-uuid", LAYER, "--action", "replace", "--mask-uuid", REFERENCE])
            self.rpc.assert_called_once_with("layer.mask", dict(
                binding=BINDING, target_uuid=LAYER, action="replace", mask_uuid=REFERENCE))

    def test_layer_placement_uses_route_specific_references(self):
        create = dict(binding=BINDING, name="Ink")
        move = dict(binding=BINDING, target_uuid=LAYER)
        ref = dict(reference_uuid=REFERENCE)
        self.assertEqual(validate_params("layer.create", create | ref), create | ref)
        for placement in ("above", "below", "inside", "top", "bottom", "up", "down"):
            for method, fields in (("layer.create", create), ("layer.reorder", move)):
                if method == "layer.create" and placement in ("up", "down"):
                    continue
                relative = placement in ("above", "below", "inside")
                required = placement == "inside" or (method == "layer.reorder" and relative)
                for reference in ({}, ref):
                    args = fields | {"placement": placement} | reference
                    with self.subTest(method=method, args=args):
                        if (required and not reference) or (reference and not relative):
                            with self.assertRaises(ValueError):
                                validate_params(method, args)
                        else:
                            self.assertEqual(validate_params(method, args), args)
        for method, args in [
            ("layer.create", {"binding": BINDING}), ("layer.create", create | {"above_layer": "A"}),
            ("layer.create", create | {"reference_layer": "A"}), ("layer.create", create | {"reference_uuid": "bad"}),
            ("layer.create", {"name": "Ink"} | ref), ("layer.merge_down", move),
            ("layer.merge_down", {"name": "Ink"} | ref),
            ("layer.reorder", move | ref | {"placement": "above", "reference_layer": "A"}),
            ("layer.reorder", {"name": "Ink", "placement": "above", "reference_layer": "A"} | ref),
            ("layer.import_image", {"path": "image.png", "binding": BINDING}),
            ("layer.import_image", {"path": "image.png"} | ref),
        ]:
            with self.subTest(method=method, args=args), self.assertRaises(ValueError):
                validate_params(method, args)

    def test_only_foreground_history_is_limited_to_one_step(self):
        for method in ("history.undo", "history.redo"):
            for args in ({"steps": 2}, {"binding": BINDING}, {"binding": BINDING, "steps": 1}):
                self.assertEqual(validate_params(method, args), args)
            with self.assertRaises(ValueError):
                self.tools.call(METHODS[method].tool, {"binding": BINDING, "steps": 2})
        self.client.assert_not_called()

    def test_cli_and_mcp_forward_uuids_without_names(self):
        self.rpc.return_value = {"ok": True}
        with patch("artlab.adapters.cli.PaintingTools", return_value=self.tools):
            run(["layer-merge-down", "--binding", BINDING, "--target-uuid", LAYER, "--reference-uuid", REFERENCE])
        self.rpc.assert_called_once_with("layer.merge_down", dict(binding=BINDING, target_uuid=LAYER, reference_uuid=REFERENCE))
        self.rpc.reset_mock()
        server = Server(self.tools.sessions.config)
        self.addCleanup(server.tools.close)
        server.initialized = True
        args = dict(binding=BINDING, target_uuid=LAYER, opacity=0.5)
        request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                   "params": {"name": "krita_layer_update", "arguments": args}}
        self.assertFalse(server.handle(request)["result"]["isError"])
        args["name"] = "Ink"
        self.assertEqual(server.handle(request)["error"]["code"], -32602)
        self.rpc.assert_called_once_with("layer.update", dict(binding=BINDING, target_uuid=LAYER, opacity=0.5))

    def test_invalid_mixed_routes_and_targets(self):
        for extra in ({"dispatch_mode": "gui_tablet"}, {"session_id": "other"}, {"target_layer": "A"},
                      {"binding": "invalid"}, {"target_uuid": "not-a-uuid"}):
            with self.assertRaises(ValueError):
                validate_params("input.stroke", STROKE | extra)
        with self.assertRaises(ValueError):
            validate_params("input.stroke", {"points": STROKE["points"], "binding": BINDING})
        for args in ({"action": "new", "width": 2}, {"action": "attach", "binding": BINDING},
                     {"action": "pause"}, {"action": "list", "view_id": VIEW},
                     {"action": "resume", "binding": BINDING}, {"action": "status", "run_id": RUN}):
            with self.assertRaises(ValueError):
                validate_params("foreground.control", args)
