import json
import math
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from artlab.session.config import Config, _resolve_project_root, default_profile, find_executable, parse_endpoint
from artlab.protocol.validation import check, normalize_key, resample_polyline, validate_params

from tests.unit.support import tempdir


class LassoTests(unittest.TestCase):
    def test_contour_modes_and_targeting(self):
        pts = [dict(x=0, y=0), dict(x=15, y=0), dict(x=15, y=8), dict(x=0, y=12)]
        for m, kw in (("selection.polygon", {}), ("selection.preview", {"view": "overlay"}),
                      ("layer.fill", {"name": "Ink", "color": "#00aacc"})):
            for opts in [dict(curve="bezier"), dict(curve="freehand"), dict(curve="magnetic", snap_radius=24)]:
                self.assertEqual(validate_params(m, dict(kw, points=pts, **opts))["points"], pts)
            for bad in [dict(curve="bezier", points=pts[:3]), dict(curve="magnetic", snap_radius=25, points=pts),
                        dict(points=pts, snap_radius=2), dict(curve="magnetic"), dict(feather=3)]:
                with self.subTest(m=m, params=bad), self.assertRaises(ValueError):
                    validate_params(m, kw | bad)
        for m, kw in (("selection.adjust", dict(action="grow", radius=0)),
                      ("selection.store", dict(action="save", name="Ink", mask_name="  ")),
                      ("selection.store", dict(action="restore", mask_name="x")),
                      ("layer.fill", dict(color="#123456")), ("layer.fill", dict(name="Ink", color="#123456", opacity=0))):
            with self.subTest(m=m), self.assertRaises(ValueError):
                validate_params(m, kw)


class ConfigurationTests(unittest.TestCase):
    def test_instance_selection_and_local_endpoint_precedence(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(str(Config.load().endpoint), "pipe://krita-agent-default")
            os.environ.update(KRITA_AGENT_ENDPOINT="tcp://127.0.0.1:1234", KRITA_AGENT_INSTANCE_ID="my-2_A")
            self.assertEqual(Config.load().instance_id, "my-2_A")
            self.assertEqual(Config.load().endpoint.port, 1234)
            self.assertEqual(Config.load("x", "pipe://test").endpoint.path, r"\\.\pipe\test")
            self.assertEqual(parse_endpoint("pipe://画布 1").name, "画布 1")
            self.assertEqual(default_profile("my-2_A").parts[-3:], ("build", "agent-profiles", "my-2_A"))
        for name in ("", "../x", "x" * 97, "a.b", "空"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                Config.load(name)

    def test_session_derivation_limits_and_explicit_endpoints(self):
        with patch.dict(os.environ, {}, clear=True):
            base = Config.load("a" * 63, timeout=3.5)
            self.assertFalse(base.explicit_endpoint)
            self.assertIs(base.for_session("default"), base)
            child = base.for_session("b" * 32)
            self.assertEqual(child.instance_id, "a" * 63 + "-" + "b" * 32)
            self.assertEqual((child.endpoint.name, child.timeout, child.explicit_endpoint),
                             ("krita-agent-" + child.instance_id, 3.5, False))
            with self.assertRaisesRegex(ValueError, "instance_id"):
                Config.load("a" * 96).for_session("s1")
            os.environ["KRITA_AGENT_ENDPOINT"] = str(base.endpoint)
            for pinned in (Config.load(base.instance_id), Config.load(endpoint="tcp://127.0.0.1:5032")):
                self.assertTrue(pinned.explicit_endpoint)
                self.assertIs(pinned.for_session("2A"), pinned)
            for sid in ("", None, 1, "a/b", "日", "a" * 33, "s1\n"):
                for cfg in (base, pinned):
                    with self.subTest(sid=sid), self.assertRaises(ValueError):
                        cfg.for_session(sid)
                for method in ("agent.ping", "brush.derive"):
                    with self.subTest(method=method, sid=sid), self.assertRaises(ValueError):
                        validate_params(method, {"session_id": sid})

    def test_nonlocal_or_malformed_addresses_rejected(self):
        for value in ("tcp://localhost:99", "tcp://127.0.0.1:0", "tcp://127.0.0.1:65536", "pipe://",
                      "tcp://10.0.0.1:3000", "pipe://server/remote", "tcp://127.0.0.1:1/path"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_endpoint(value)

    def test_discovery_uses_an_isolated_fixture(self):
        with tempdir() as directory, patch.dict(os.environ, {}, clear=True):
            root = Path(directory)
            active = root / "runtime" / "active.json"
            packaged = active.parent / "local" / "bin" / "krita.exe"
            override = root / "build" / "prefix" / "bin" / "krita.exe"
            for path in (packaged, override):
                path.parent.mkdir(parents=True)
                path.touch()
            with self.assertRaises(FileNotFoundError):
                find_executable(root=root)
            active.write_text('{"name":"local"}')
            self.assertEqual(find_executable(root=root), packaged)
            os.environ["KRITA_AGENT_EXE"] = str(override)
            self.assertEqual(find_executable(root=root), override)
            self.assertEqual(find_executable(packaged, root), packaged)
            del os.environ["KRITA_AGENT_EXE"]
            packaged.unlink()
            with self.assertRaises(FileNotFoundError):
                find_executable(root=root)

    def test_portable_project_root_resolution(self):
        with tempdir() as directory:
            root = Path(directory)
            checkout = root / "repo"
            module = checkout / "src" / "artlab" / "session" / "config.py"
            module.parent.mkdir(parents=True)
            module.touch()
            (checkout / "pyproject.toml").touch()
            self.assertEqual(_resolve_project_root(module, {}), checkout.resolve())
            site_pkg = root / "Lib" / "site-packages" / "artlab" / "session" / "config.py"
            site_pkg.parent.mkdir(parents=True)
            site_pkg.touch()
            appdata = root / "AppData" / "Local"
            self.assertEqual(_resolve_project_root(site_pkg, {"LOCALAPPDATA": str(appdata)}),
                             (appdata / "artlab-krita").resolve())
            override = root / "custom-home"
            self.assertEqual(_resolve_project_root(module, {"KRITA_AGENT_HOME": str(override)}),
                             override.resolve())


class ValidationTests(unittest.TestCase):
    def test_open_requires_an_explicit_step_only_for_history(self):
        archive = {"path": "画稿.ARTLAB"}
        for params in ({"path": "drawing.kra"}, {"path": "grid.PNG", "mode": "true_pixel", "pixel_scale": 2},
                       archive | {"history_step": 0}, archive | {"history_step": 2147483647}):
            self.assertEqual(validate_params("document.open", params), params)
        for step in (-1, 2147483648, False, None, 0.5, "0"):
            with self.subTest(step=step), self.assertRaises(ValueError):
                validate_params("document.open", archive | {"history_step": step})
        for params in (archive, {"path": "drawing.kra", "history_step": 0},
                       {"path": "image.png", "history_step": 1}, {"path": "archive.artlab.bak", "history_step": 1}):
            with self.subTest(params=params), self.assertRaises(ValueError):
                validate_params("document.open", params)
        for option in ({"mode": "paint"}, {"mode": "true_pixel"}, {"pixel_scale": 1},
                       {"indexed_palette": False}, {"max_colors": None}):
            with self.subTest(option=option), self.assertRaises(ValueError):
                validate_params("document.open", archive | {"history_step": 0} | option)
        for method in ("document.save", "document.export"):
            with self.subTest(method=method), self.assertRaises(ValueError):
                validate_params(method, archive)

    def test_layer_export_observe_inspect_and_brush_validation(self):
        valid_cases = [
            ("layer.create", {"name": "Portrait", "layer_type": "group", "placement": "top"}),
            ("layer.create", {"name": "Shadow", "placement": "inside", "reference_layer": "Portrait",
                              "alpha_locked": True, "inherit_alpha": True}),
            ("layer.create", {"name": "Legacy", "above_layer": "Layer 1"}),
            ("layer.update", {"name": "Shadow", "alpha_locked": False, "inherit_alpha": True}),
            ("layer.reorder", {"name": "Shadow", "placement": "inside", "reference_layer": "Portrait"}),
            ("layer.import_image", {"path": "ref.png", "placement": "below", "reference_layer": "Layer 1",
                                    "offset_x": -10, "offset_y": 20, "width": 256, "height": 256, "opacity": 0.4}),
            ("layer.import_image", {"path": "ref.jpg", "fit_canvas": True, "alpha_locked": True}),
            ("layer.duplicate", {"name": "Layer 1", "new_name": "Layer 1 copy"}),
            ("layer.merge_down", {"name": "Shadow"}),
            ("document.save", {"path": "out.kra", "copy_only": True}),
            ("document.export", {"path": "subset.png", "layers": ["Base", "Lineart"],
                                 "crop_rect": {"x": 0, "y": 0, "width": 32, "height": 32}}),
            ("document.export", {"path": "backup.kra"}),
            ("canvas.observe", {"layers": ["Base", "Lineart"], "grid_step_px": 64, "show_grid": True, "show_rulers": True}),
            ("recording.inspect", {"from_op": 0, "to_op": 10, "limit": 50, "at_op": 5,
                                   "crop_rect": {"x": 0, "y": 0, "width": 20, "height": 20},
                                   "output_path": "frame5.png", "return_image": True}),
            ("brush.set", {"preset_name": "Basic", "tip_shape": "circle", "softness": 0.8, "spacing": 0.05,
                           "auto_spacing": False, "ratio": 0.4, "angle": 135, "follow_drawing_angle": True,
                           "pressure_size": True, "pressure_opacity": False, "smudge_mode": "dulling",
                           "smudge_length": 0.7, "color_rate": 0.0, "scatter_x": 0.5, "scatter_y": 1.2}),
            ("brush.save_preset", {"name": "My_Oil_Blender", "base_preset": "Bristles", "overwrite": True,
                                   "activate": True, "softness": 0.6, "color_rate": 0.0, "smudge_length": 0.85}),
            ("brush.preview", {"preset_name": "My_Oil_Blender", "color": "#AA4422", "width": 480, "height": 200,
                               "softness": 0.5, "output_path": "swatch.png"}),
            ("color.sample", {"x": 10, "y": 12, "radius": 8, "blend": 0.5, "set_foreground": True}),
        ]
        for method, params in valid_cases:
            with self.subTest(valid=method, params=params):
                self.assertEqual(validate_params(method, params), params)

        stroke = validate_params("input.stroke", {
            "points": [{"x": 1, "y": 2}, {"x": 20, "y": 30}],
            "smooth": True, "taper_start": 0.25, "taper_end": 0.2,
            "softness": 0.9, "ratio": 0.5, "angle": 45, "color_rate": 0.0, "scatter_x": 0.4,
        })
        self.assertTrue(stroke["smooth"])
        self.assertEqual(stroke["taper_start"], 0.25)

        invalid_cases = [
            ("layer.create", {"name": "A", "above_layer": "B", "reference_layer": "C"}),
            ("layer.create", {"name": "A", "above_layer": "B", "placement": "below"}),
            ("layer.create", {"name": "A", "placement": "inside"}),
            ("layer.create", {"name": "A", "placement": "top", "reference_layer": "B"}),
            ("layer.reorder", {"name": "A", "placement": "inside"}),
            ("layer.import_image", {"path": "ref.png", "fit_canvas": True, "width": 100}),
            ("layer.import_image", {"path": "ref.png", "placement": "inside"}),
            ("document.export", {"path": "out.jpg"}),
            ("document.export", {"path": "out.png", "layer_name": "A", "layers": ["A"]}),
            ("document.export", {"path": "out.kra", "layers": ["A"]}),
            ("document.export", {"path": "out.kra", "crop_rect": {"x": 0, "y": 0, "width": 4, "height": 4}}),
            ("canvas.observe", {"layer_name": "A", "layers": ["A"]}),
            ("canvas.observe", {"layers": []}),
            ("canvas.observe", {"grid_step_px": 3}),
            ("canvas.observe", {"grid_step_px": 1001}),
            ("recording.inspect", {"from_op": 5, "to_op": 2}),
            ("recording.inspect", {"output_path": "frame.png"}),
            ("recording.inspect", {"at_op": 2, "output_path": "frame.jpg"}),
            ("recording.inspect", {"crop_rect": {"x": 0, "y": 0, "width": 4, "height": 4}}),
            ("brush.set", {"softness": 1.1}),
            ("brush.set", {"spacing": 0.005}),
            ("brush.set", {"ratio": 0.01}),
            ("brush.set", {"angle": 361}),
            ("brush.set", {"scatter_x": 5.5}),
            ("brush.save_preset", {"name": "x" * 65}),
            ("brush.preview", {"width": 100}),
            ("brush.preview", {"height": 601}),
            ("brush.preview", {"output_path": "swatch.jpg"}),
            ("input.stroke", {"points": [{"x": 0, "y": 0}], "taper_start": 0.5}),
            ("input.stroke", {"points": [{"x": 0, "y": 0}], "taper_end": -0.1}),
            ("color.sample", {"x": 1, "y": 2, "radius": 65}),
            ("color.sample", {"x": 1, "y": 2, "blend": 1.2}),
        ]
        for method, params in invalid_cases:
            with self.subTest(invalid=method, params=params), self.assertRaises(ValueError):
                validate_params(method, params)

    def test_point_defaults_and_no_input_mutation(self):
        point = {"x": 4, "y": 6}
        args = validate_params("input.stroke", {"points": [point]})
        self.assertEqual(args["dispatch_mode"], "gui_tablet")
        self.assertEqual(args["points"], [{"x": 4, "y": 6, "pressure": 1, "x_tilt": 0, "y_tilt": 0, "dt_ms": 8}])
        self.assertEqual(point, {"x": 4, "y": 6})

    def test_invalid_samples_and_modes(self):
        for sample in ({"pressure": -0.001}, {"pressure": 1.001}, {"x_tilt": -60.1}, {"y_tilt": 61},
                       {"dt_ms": -1}, {"dt_ms": math.nan}, {"x": True}, {"y": math.inf}, {"sensor": 3}):
            with self.subTest(sample=sample), self.assertRaises(ValueError):
                validate_params("input.stroke", {"points": [{"x": 0, "y": 1, **sample}]})
        for args in ({"points": []}, {"points": [{}]}, {"points": [{"x": 1, "y": 2}], "dispatch_mode": "host"}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                validate_params("input.stroke", args)

    def test_flat_contracts_match_native_validation_table(self):
        from artlab.protocol.models import METHODS
        path = Path(__file__).resolve().parents[2] / "src/artlab/native/service/KisAgentMethodSchemas.inc"
        data = json.loads(path.read_text().split('R"schema(', 1)[1].split(')schema"', 1)[0])
        self.assertEqual(data["methods"].keys(), METHODS.keys())
        for name, spec in METHODS.items():
            native = data["methods"][name]
            self.assertEqual(native["required"], spec.schema["required"])
            fields = {k: data["types"][v] for k, v in native["fields"].items()}
            expected = {k: {a: b for a, b in v.items() if a not in ("default", "description")}
                        for k, v in spec.schema["properties"].items()}
            self.assertEqual(fields, expected, name)

    def test_study_panels_and_references(self):
        reference = "a" * 32
        crop = dict(x=-3, y=8, width=24, height=12)
        views = [{}, dict(mode="grayscale", crop_rect=crop, view_scale=16),
                 dict(source="before", mirror=True), dict(source="difference", focus_changes=True)]
        args = dict(compare_to=reference, max_side=4096, padding=0, columns=2, views=views,
                    layer_name="Ink", remember=True, crop_rect=crop)
        self.assertEqual(validate_params("canvas.study", {}), {})
        self.assertEqual(validate_params("canvas.study", args), args)
        for mode in ("color", "grayscale", "values", "saturation", "alpha", "edges", "blur", "red", "green", "blue"):
            validate_params("canvas.study", dict(max_side=32, padding=2048, columns=3, views=[dict(mode=mode)] * 6))
        invalid = [
            dict(max_side=31), dict(max_side=4097), dict(max_side=320.5), dict(padding=-1), dict(padding=2049),
            dict(views=[]), dict(views=[{}] * 7), dict(columns=0), dict(columns=4), dict(remember=1),
            dict(layer_name=""), dict(compare_to="A" * 32), dict(compare_to="a" * 31), dict(crop_rect=None),
            dict(views=[dict(source="before")]), dict(views=[dict(source="difference")]),
            dict(views=[{}, dict(focus_changes=True)]),
            dict(views=[dict(layers=["Ink"])], layer_name="Ink"),
            dict(binding=reference + "." + reference, session_id="other"),
        ]
        for view in (dict(crop_rect=crop, focus_changes=True), dict(source="after"), dict(mode="overlay"),
                     dict(view_scale=0), dict(view_scale=17), dict(crop_rect=crop | {"width": 0}),
                     dict(layer_name="Other"), dict(mirror="yes"), dict(layers=["A", "A"]),
                     dict(layers=[]), dict(layers=["A"], source="difference"), dict(layers=["A"], focus_changes=True)):
            invalid.append(dict(compare_to=reference, views=[view]))
        for fields in invalid:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                validate_params("canvas.study", fields)

    def test_study_override_contract(self):
        ink = dict(layer_name="Ink", visible=False)
        wash = dict(layer_name="Wash", visible=True, opacity=0, blend_mode="multiply")
        view = dict(overrides=[ink, wash])
        limit = [dict(layer_name=str(i), opacity=1) for i in range(64)]
        valid = dict(views=[{}, dict(layers=["Ink"]), view, dict(overrides=limit),
                            dict(overrides=[ink | dict(visible=True)], mirror=True, mode="alpha")], remember=True)
        self.assertEqual(validate_params("canvas.study", valid), valid)
        for items in ([], limit + [ink], [ink, ink | dict(visible=True)], [dict(layer_name="Ink")],
                      [dict(opacity=.8)], [dict(layer_name="", visible=True)], [ink | dict(visible=1)],
                      [ink | dict(locked=True)], [ink | dict(blend_mode="")], [ink | dict(opacity=False)],
                      [ink | dict(opacity=-.1)], [ink | dict(opacity=1.1)], [ink | dict(opacity=float("nan"))]):
            with self.subTest(items=items), self.assertRaises(ValueError):
                validate_params("canvas.study", dict(views=[dict(overrides=items)]))
        for other in (dict(layers=["Wash"]), dict(source="before"), dict(source="difference"),
                      dict(focus_changes=True)):
            with self.subTest(other=other), self.assertRaises(ValueError):
                validate_params("canvas.study", dict(views=[view | other], compare_to="a" * 32))
        with self.assertRaises(ValueError):
            validate_params("canvas.study", dict(views=[view], layer_name="Ink"))

    def test_batch_schema_pins_routing_and_reuses_stroke_parameters(self):
        from artlab.protocol.models import METHODS, RPC_BY_TOOL, STROKE_BATCH
        self.assertNotIn(STROKE_BATCH.tool, RPC_BY_TOOL)
        fields = STROKE_BATCH.schema["properties"]
        excluded = {"session_id", "binding", "target_layer", "target_node", "target_uuid", "return_canvas",
                    "dispatch_mode", "expected_run_id", "expected_document_generation", "expected_layer_uuid"}
        stroke = METHODS["input.stroke"].schema["properties"]
        batch = fields["strokes"]["items"]["properties"].copy()
        self.assertFalse(batch.pop("bezier")["default"])
        self.assertEqual(batch, {k: v for k, v in stroke.items() if k not in excluded})
        self.assertEqual(fields["study"]["properties"],
                         {k: v for k, v in METHODS["canvas.study"].schema["properties"].items()
                          if k not in ("session_id", "binding") and not k.startswith("expected_")})
        item = dict(points=[dict(x=1, y=2, pressure=0.5)], size=12, color="#405080")
        check(STROKE_BATCH.schema, dict(target_layer="Ink", strokes=[item] * 128, study=dict(views=[{}])))
        invalid = [dict(), dict(strokes=[]), dict(strokes=[item] * 129), dict(strokes=[{}]),
                   dict(strokes=[item, dict(points=[])]), dict(strokes=[item], study=dict(binding="a" * 32 + "." + "b" * 32))]
        for key in excluded:
            invalid.append(dict(strokes=[item | {key: "other"}]))
        for fields in invalid:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                check(STROKE_BATCH.schema, fields)

    def test_histogram_arguments(self):
        method = "canvas.histogram"
        self.assertEqual(validate_params(method, {}), {})
        for bins in (16, 64, 256):
            args = dict(bins=bins, layer_name="Ink", crop_rect=dict(x=0, y=8, width=10, height=20))
            self.assertEqual(validate_params(method, args), args)
        for args in (dict(bins=32), dict(bins="64"), dict(bins=True), dict(bins=64.5), dict(bins=0),
                     dict(layer_name=""), dict(crop_rect=None), dict(return_canvas=False),
                     dict(crop_rect=dict(x=0, y=0, width=0, height=8)), dict(binding="a" * 32 + "." + "b" * 32, session_id="s")):
            with self.subTest(args=args), self.assertRaises(ValueError):
                validate_params(method, args)

    def test_only_explicit_history_restore_takes_incomplete_option(self):
        args = dict(path="draft.artlab", history_step=1, history_allow_incomplete=True)
        self.assertEqual(validate_params("document.open", args), args)
        for bad in (args | dict(history_allow_incomplete=1), dict(path="draft.kra", history_allow_incomplete=False),
                    dict(path="draft.artlab", history_allow_incomplete=True)):
            with self.subTest(params=bad), self.assertRaises(ValueError):
                validate_params("document.open", bad)

    def test_editable_filter_mask_action_contracts(self):
        target = dict(name="Ink", mask_uuid="{12345678-1234-1234-1234-123456789abc}")
        settings = dict(effect="gaussian_blur", radius=5.0)
        create = dict(name="Ink", action="create", scope="selection", mask_name="Mist", **settings)
        update = target | dict(action="update", **settings)
        show = target | dict(action="visibility", visible=True)
        remove = target | dict(action="remove")
        for args in (create, update, show, remove):
            self.assertEqual(validate_params("layer.filter_mask", args), args)
        for bad in (create | target, create | dict(mix=.3), create | dict(visible=True),
                    update | dict(scope="layer"), update | dict(hue=5), show | settings,
                    remove | dict(radius=2), target | dict(action="visibility"), target | dict(action="update")):
            with self.subTest(params=bad), self.assertRaises(ValueError):
                validate_params("layer.filter_mask", bad)

    def test_filter_and_preview_share_effect_parameters(self):
        base = dict(name="Ink", scope="selection", mix=0.01)
        points = [dict(x=0, y=0), dict(x=0.2, y=0.4), dict(x=0.20001, y=0.8), dict(x=1, y=1)]
        effects = [
            dict(effect="curves", channel="red", points=points),
            dict(effect="levels", channel="blue", input_black=0.05, input_white=0.8,
                 gamma=10, output_black=0.1, output_white=0.95),
            dict(effect="hsv", hue=-180, saturation=100, value=-100),
            dict(effect="color_balance", tone="shadows", cyan_red=34, magenta_green=-100, yellow_blue=55,
                 preserve_luminosity=False),
            dict(effect="gaussian_blur", radius=0.1),
            dict(effect="unsharp", radius=64, strength=5, threshold=255, lightness_only=False),
            dict(effect="dodge", tone="midtones", exposure=1), dict(effect="burn", tone="highlights", exposure=0.01),
        ]
        for effect in effects:
            args = base | effect
            self.assertEqual(validate_params("layer.filter_preview", args), args)
            self.assertEqual(validate_params("layer.filter", args), args)
            self.assertEqual(validate_params("layer.filter", args | dict(return_canvas=True)), args | dict(return_canvas=True))
            with self.assertRaises(ValueError):
                validate_params("layer.filter_preview", args | dict(return_canvas=False))

    def test_filter_rejects_wrong_effect_fields_and_ranges(self):
        base = dict(name="Ink", scope="layer")
        curve = [dict(x=0, y=0.1), dict(x=0.5, y=0.4), dict(x=1, y=1)]
        invalid = [
            {}, dict(effect="unknown"), dict(effect="curves"), dict(effect="curves", points=curve, gamma=1),
            dict(effect="curves", points=curve, channel="alpha"), dict(effect="curves", points=curve, scope="group"),
            dict(effect="levels"), dict(effect="levels", channel="red", gamma=1), dict(effect="levels", gamma=0.09),
            dict(effect="levels", gamma=11), dict(effect="levels", gamma=2, points=curve),
            dict(effect="levels", input_black=0.5, input_white=0.5), dict(effect="levels", output_white=0),
            dict(effect="levels", input_black=1), dict(effect="levels", output_black=0.8, output_white=0.2),
            dict(effect="hsv", hue=0), dict(effect="hsv", hue=181), dict(effect="hsv", value=-101),
            dict(effect="hsv", saturation=0.5), dict(effect="hsv", hue=90, tone="midtones"),
            dict(effect="color_balance", tone="shadows", preserve_luminosity=False),
            dict(effect="color_balance", cyan_red=-30), dict(effect="color_balance", tone="midtones", yellow_blue=101),
            dict(effect="color_balance", tone="midtones", cyan_red=20, exposure=1),
            dict(effect="gaussian_blur"), dict(effect="gaussian_blur", radius=0.09),
            dict(effect="gaussian_blur", radius=64.01), dict(effect="gaussian_blur", radius=3, strength=0.5),
            dict(effect="unsharp", strength=2), dict(effect="unsharp", radius=3, strength=0),
            dict(effect="unsharp", radius=1, threshold=256), dict(effect="unsharp", radius=1, threshold=1.5),
            dict(effect="unsharp", radius=1, channel="rgb"), dict(effect="dodge", exposure=0.2),
            dict(effect="dodge", tone="lights", exposure=1), dict(effect="dodge", tone="midtones", exposure=0),
            dict(effect="burn", tone="highlights"), dict(effect="burn", tone="midtones", exposure=1.01),
            dict(effect="burn", tone="midtones", exposure=1, mix=0), dict(effect="levels", gamma=2, mix=1.1),
        ]
        for points in (curve[:1], curve[1:], curve[:2], curve[::-1], [dict(x=0, y=-0.1), *curve[1:]],
                       [*curve[:2], dict(x=0.500001, y=0.5), curve[2]], [*curve[:2], *curve[1:]],
                       [dict(x=i / 32, y=i / 32) for i in range(33)]):
            invalid.append(dict(effect="curves", points=points))
        for method in ("layer.filter", "layer.filter_preview"):
            for options in invalid:
                with self.subTest(method=method, options=options), self.assertRaises(ValueError):
                    validate_params(method, base | options)

    def test_blend_modes_and_clipping_parameters(self):
        self.assertEqual(validate_params("layer.blend_modes", {"session_id": "paint"}), {"session_id": "paint"})
        with self.assertRaises(ValueError):
            validate_params("layer.blend_modes", {"name": "Ink"})
        clip = dict(name="Ink", group_name="Stack", new_name="Glow")
        validate_params("layer.clip", clip | dict(opacity=0.5, blend_mode="screen", return_canvas=True))
        for extra in (dict(group_name="Glow"), dict(new_name=""), dict(opacity=1.1), dict(blend_mode="")):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                validate_params("layer.clip", clip | extra)

    def test_transform_geometry_and_exclusive_modes(self):
        args = dict(name="Ink", scope="selection")
        quad = [dict(x=-8, y=-1), dict(x=8, y=0), dict(x=9.5, y=5), dict(x=-7, y=9)]
        for extra in (dict(dx=-0.25), dict(dy=1), dict(scale_x=-1), dict(scale_y=1.2), dict(angle=-90),
                      dict(angle=90, pivot=quad[0], dx=4, scale_x=2, scale_y=-1, interpolation="nearest"),
                      dict(scope="layer", corners=quad, interpolation="bilinear")):
            self.assertEqual(validate_params("layer.transform", args | extra), args | extra)
        for extra in ({}, dict(dx=0, dy=0, scale_x=1, scale_y=1, angle=0), dict(pivot=quad[0]),
                      dict(scope="group", dx=2), dict(dx=3, interpolation="other"), dict(dy=1000001),
                      dict(dx=True), dict(scale_x=0, angle=45), dict(scale_y=0), dict(scale_y=-65),
                      dict(angle=361), dict(angle=1, pivot={"x": 2}), dict(angle=1, pivot=dict(x=-1000001, y=0)),
                      dict(corners=quad[:3]), dict(corners=quad + [quad[0]]), dict(corners=quad[:3] + [dict(x=0)])):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                validate_params("layer.transform", args | extra)
        for extra in (dict(dx=0), dict(dy=0), dict(angle=0), dict(scale_x=1), dict(scale_y=1), dict(pivot=quad[0])):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                validate_params("layer.transform", args | dict(corners=quad) | extra)

    def test_selection_geometry_and_coverage_ranges(self):
        points = [dict(x=0, y=0), dict(x=4.5, y=0), dict(x=2, y=7)]
        rect = dict(x=0, y=0, width=4, height=8)
        for mode in ("replace", "add", "subtract", "intersect"):
            for method, shape in (("selection.rectangle", rect),
                                  ("selection.polygon", dict(points=points, antialias=False))):
                args = shape | dict(mode=mode, feather=128)
                self.assertEqual(validate_params(method, args), args)
        validate_params("selection.polygon", dict(points=points + [points[0]] * 4093))
        validate_params("selection.info", dict(samples=[points[0]] * 256))
        for vertices in (points[:2], [points[0]] * 4097, points + [dict(x=-1, y=0)],
                         points + [dict(x=0, y=0, pressure=1)], points + [dict(x=1)]):
            with self.subTest(count=len(vertices)), self.assertRaises(ValueError):
                validate_params("selection.polygon", dict(points=vertices))
        for samples in ([], [points[0]] * 257, points, [dict(x=1, y=-1)]):
            with self.subTest(count=len(samples)), self.assertRaises(ValueError):
                validate_params("selection.info", dict(samples=samples))
        for extra in (dict(mode="other"), dict(feather=-1), dict(feather=129), dict(antialias=True)):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                validate_params("selection.rectangle", rect | extra)
        for radius in (0, 129, 1.5, True):
            with self.subTest(radius=radius), self.assertRaises(ValueError):
                validate_params("selection.feather", dict(radius=radius))

    def test_grid_dimension_forms(self):
        for extra in ({"width": 128, "height": 64}, {"grid_width": 32, "grid_height": 16},
                      {"width": 128, "height": 64, "grid_width": 32, "grid_height": 16}):
            params = {"mode": "true_pixel", "pixel_scale": 4, **extra}
            self.assertEqual(validate_params("document.create", params), params)
        for extra in ({"width": 3}, {"width": 7, "height": 8}, {"grid_width": 3},
                      {"width": 8, "height": 8, "grid_width": 1, "grid_height": 2}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                validate_params("document.create", {"mode": "true_pixel", "pixel_scale": 4, **extra})

    def test_conditional_fields(self):
        rect = {"x": 0, "y": 0, "width": 1, "height": 1}
        invalid = [("document.create", {"width": 1, "height": 1, "palette": []}),
                   ("canvas.observe", {"crop_rect": rect, "crop_grid_rect": {"gx": 0, "gy": 0, "gwidth": 1, "gheight": 1}}),
                   ("color.sample", {"x": 1, "y": 2, "gx": 0}), ("color.sample", {"gx": 1, "gy": 2, "source": "layer"}),
                   ("color.set", {}), ("color.set", {"foreground": "#112233", "palette_index": 0}),
                   ("layer.reorder", {"name": "A", "placement": "above"}),
                   ("pixel.palette", {"action": "set_slot", "index": 0}),
                   ("pixel.palette", {"action": "get", "index": 0}),
                   ("pixel.fill", {"gx": 0, "gy": 0, "color": "#112233", "eraser": True})]
        for method, params in invalid:
            with self.subTest(method=method, params=params), self.assertRaises(ValueError):
                validate_params(method, params)

    def test_modifiers_and_keysyms(self):
        for alias, expected in {"Ctrl+Z": "Control_L+z", "Control_L+Shift_L+z": "Control_L+Shift_L+z",
                                "esc": "Escape", "Spacebar": "space", "enter": "Return", "Tab": "Tab",
                                "b": "b", "e": "e", "kp_0": "KP_0", "Ctrl++": "Control_L+plus",
                                "F12": "F12", "XF86AudioMute": "XF86AudioMute", "Ctrl_R+z": "Control_R+z"}.items():
            self.assertEqual(normalize_key(alias), expected)
        for bad in ("", "Ctrl+", "typo+z", "Ctrl+Ctrl+z", "Control_L+bad key"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                normalize_key(bad)

    def test_extra_fields_ranges_and_session_type(self):
        for method, args in [("document.create", {"width": 0, "height": 2}), ("pixel.fill", {"gx": True, "gy": 0}),
                             ("document.save", {"path": ""}), ("document.info", {"session_id": 2}),
                             ("canvas.observe", {"crop_rect": {"x": 0, "y": 0, "width": 0, "height": 1}}),
                             ("agent.shutdown", {"force": 1}), ("agent.ping", {"return_state": True})]:
            with self.subTest(method=method), self.assertRaises(ValueError):
                validate_params(method, args)
        future = {"session_id": "parallel", "curve": [0, {"parameter": None}]}
        self.assertEqual(validate_params("brush.derive", future), future)

    def test_uniform_polyline_interpolates_pressure_and_elapsed_time(self):
        points = [{"x": 0, "y": 0, "pressure": 0, "dt_ms": 0}, {"x": 6, "y": 0, "pressure": 0.6, "dt_ms": 12},
                  {"x": 6, "y": 2, "pressure": 1, "dt_ms": 4}]
        sampled = resample_polyline(points, 5)
        self.assertEqual([(p["x"], p["y"]) for p in sampled], [(0, 0), (2, 0), (4, 0), (6, 0), (6, 2)])
        self.assertEqual([p["dt_ms"] for p in sampled], [0, 4, 4, 4, 4])
        self.assertAlmostEqual(sampled[1]["pressure"], 0.2)
        stationary = resample_polyline([{"x": 0, "y": 0}, {"x": 0, "y": 0}], 3)
        self.assertEqual([p["dt_ms"] for p in stationary], [8, 4, 4])
        self.assertEqual(resample_polyline([{"x": 1, "y": 2}], 1)[0]["dt_ms"], 8)
