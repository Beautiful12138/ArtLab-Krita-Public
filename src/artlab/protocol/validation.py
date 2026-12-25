"""Request validation and optional polyline sampling."""

import math
import re
from bisect import bisect_right
from itertools import accumulate, pairwise

from .models import FILTER_COMMON, FILTER_OPTIONS, LAYER_TARGET, METHODS, PIXEL_CONFIG, POINT, POINTS, SESSION


def check(schema, value, path="params"):
    """Validate the property types and bounds used in the published tool schemas."""
    expected = schema["type"]
    types = expected if isinstance(expected, list) else [expected]
    actual = {dict: "object", list: "array", str: "string", bool: "boolean",
              int: "integer", float: "number", type(None): "null"}.get(type(value))
    if actual not in types and not (actual == "integer" and "number" in types):
        raise ValueError(f"{path} must have type {' or '.join(types)}")
    if value is None:
        return
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError(f"{path} must be one of {', '.join(map(str, schema['enum']))}")
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for key in schema.get("required", ()):
            if key not in value:
                raise ValueError(f"{path}.{key} is required")
        for key, item in value.items():
            if key in props:
                check(props[key], item, f"{path}.{key}")
            elif not schema.get("additionalProperties", True):
                raise ValueError(f"{path}.{key} is not a recognized field")
    elif isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            raise ValueError(f"{path} requires at least {schema['minItems']} item(s)")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            raise ValueError(f"{path} must contain at most {schema['maxItems']} item(s)")
        for index, item in enumerate(value):
            check(schema["items"], item, f"{path}[{index}]")
    elif isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            raise ValueError(f"{path} must contain at least {schema['minLength']} character(s)")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            raise ValueError(f"{path} must contain at most {schema['maxLength']} character(s)")
        if "pattern" in schema and not re.fullmatch(schema["pattern"], value):
            raise ValueError(f"{path} must match {schema['pattern']}")
    elif type(value) in (float, int):
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError(f"{path} must be finite")
        if "minimum" in schema and value < schema["minimum"]:
            raise ValueError(f"{path} must be at least {schema['minimum']}")
        if "exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]:
            raise ValueError(f"{path} must exceed {schema['exclusiveMinimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            raise ValueError(f"{path} must be at most {schema['maximum']}")


_MODIFIERS = {}
for _name in ("Control", "Shift", "Alt", "Meta", "Super", "Hyper"):
    _MODIFIERS[_name.lower()] = _name + "_L"
    for _side in ("L", "R"):
        _MODIFIERS[f"{_name}_{_side}".lower()] = f"{_name}_{_side}"
_MODIFIERS.update(ctrl="Control_L", ctrl_l="Control_L", ctrl_r="Control_R", win="Super_L",
                  windows="Super_L", cmd="Meta_L", option="Alt_L")
_KEY_ALIASES = {"enter": "Return", "esc": "Escape", "del": "Delete", "ins": "Insert", "spacebar": "space",
                " ": "space", "+": "plus", "-": "minus", "pgup": "Page_Up", "pgdn": "Page_Down"}
for _key in ("Return", "Escape", "Tab", "BackSpace", "Delete", "Insert", "Home", "End", "Left", "Right",
             "Up", "Down", "Page_Up", "Page_Down", "space", "KP_Enter", "ISO_Left_Tab"):
    _KEY_ALIASES[_key.lower()] = _key


def normalize_modifier(value: str) -> str:
    try:
        return _MODIFIERS[value.strip().lower()]
    except KeyError:
        raise ValueError(f"Unknown key modifier {value!r}") from None


def normalize_key(value: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("key must contain a keysym")
    if value == " ":
        return "space"
    value = value.strip()
    if value == "+" or value.endswith("++"):
        value = value[:-1] + "plus"
    *prefix, main = (part.strip() for part in value.split("+"))
    modifiers = [normalize_modifier(part) for part in prefix]
    if not main or len(set(modifiers)) != len(modifiers):
        raise ValueError("key requires one main keysym and distinct modifiers")
    lower = main.lower()
    if lower in _MODIFIERS:
        main = _MODIFIERS[lower]
    elif lower in _KEY_ALIASES:
        main = _KEY_ALIASES[lower]
    elif re.fullmatch(r"kp_[0-9]|f(?:[1-9]|[12][0-9]|3[0-5])", lower):
        main = lower.upper()
    elif len(main) == 1 and main.isascii() and main.isalnum():
        if prefix:
            main = main.lower()
    elif not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", main):
        raise ValueError(f"Invalid keysym {main!r}")
    return "+".join([*modifiers, main])


_POINT_DEFAULTS = {k: spec["default"] for k, spec in POINT["properties"].items() if "default" in spec}


def _validate_filter(params):
    effect = params["effect"]
    options = FILTER_OPTIONS[effect]
    # The flat CLI and MCP schemas expose all options. Enforce the subset for
    # this effect even when the supplied value equals another effect's default.
    extra = params.keys() - SESSION.keys() - LAYER_TARGET.keys() - FILTER_COMMON.keys() - options.keys()
    if extra:
        raise ValueError(f"{effect} does not accept {', '.join(sorted(extra))}")
    for key, schema in options.items():
        if "default" not in schema and key not in params:
            raise ValueError(f"{effect} requires {key}")
    if effect == "curves":
        xs = [point["x"] for point in params["points"]]
        # KisCubicCurve serializes coordinates with six significant digits.
        if xs[0] != 0 or xs[-1] != 1 or any(b - a < 1e-5 - 1e-15 for a, b in pairwise(xs)):
            raise ValueError("Curve x must run from 0 to 1 with steps of at least 0.00001")
    elif effect == "levels":
        for prefix in ("input", "output"):
            if params.get(prefix + "_black", 0) >= params.get(prefix + "_white", 1):
                raise ValueError(f"{prefix}_black must be less than {prefix}_white")
        if not any(params.get(k, s["default"]) != s["default"] for k, s in options.items() if k != "channel"):
            raise ValueError("Adjust a levels endpoint or gamma")
    elif effect == "hsv" and not any(params.get(k) for k in options):
        raise ValueError("Adjust hue, saturation or value")
    elif effect == "color_balance" and not any(params.get(k) for k in ("cyan_red", "magenta_green", "yellow_blue")):
        raise ValueError("Adjust at least one color balance axis")


def validate_layer_view(view):
    """Check the two mutually exclusive layer choices after schema validation."""
    if ("layers" in view) == ("overrides" in view):
        raise ValueError("Choose either layers or overrides per layer view")
    if "overrides" in view:
        names = []
        for item in view["overrides"]:
            if not {"visible", "opacity", "blend_mode"}.intersection(item):
                raise ValueError("Each override requires visible, opacity or blend_mode")
            names.append(item["layer_name"])
    else:
        names = view["layers"]
    if len(set(names)) != len(names):
        raise ValueError("Choose distinct layers per view")


def validate_params(method: str, params: dict | None) -> dict:
    if not isinstance(method, str) or not method.strip():
        raise ValueError("method must be a nonempty string")
    params = {} if params is None else params
    if not isinstance(params, dict):
        raise ValueError("params must be an object")
    result = params.copy()
    if method not in METHODS:
        if "session_id" in params:
            check(SESSION["session_id"], params["session_id"], "params.session_id")
        return result
    check(METHODS[method].schema, params)
    def require(condition, message):
        if not condition:
            raise ValueError(message)

    def paired(a, b):
        require((a in params) == (b in params), f"{a} and {b} must be supplied together")
        return a in params

    mode = params.get("mode", "paint")
    foreground = "binding" in params
    if foreground:
        require("session_id" not in params, "Use binding instead of session_id")
    if "continue_history" in params:
        require((method == "document.open" or (method == "foreground.control" and params["action"] == "open"))
                and params.get("path", "").lower().endswith(".kra")
                and params["continue_history"].lower().endswith(".artlab")
                and not {"mode", *PIXEL_CONFIG}.intersection(params),
                "continue_history requires a KRA and .artlab without pixel options")
    if method == "foreground.control":
        action = params["action"]
        bound = action in ("pause", "status", "detach", "notes", "note_done")
        require(("note_id" in params) == (action == "note_done"), "Only note_done requires note_id")
        require(("binding" in params) == bound and not (bound and "run_id" in params), "Invalid foreground binding")
        recover = action in ("reconnect", "resume")
        require(("path" in params) == (action == "open"), "Only open requires a path")
        if action == "open":
            require(params["path"].lower().endswith(".kra"), "Foreground open requires a KRA")
        require(not {"owner_id", "window_id"}.intersection(params) or recover or action in ("attach", "new", "open"),
                "Unexpected foreground target")
        require("view_id" not in params or recover or action == "attach", "Unexpected view_id")
        require(("connection_id" in params) == recover and (not recover or {"run_id", "view_id"} <= params.keys()),
                "Recovery requires run_id, view_id and the current connection_id")
        require(paired("width", "height") == (action == "new") and ("name" not in params or action == "new"),
                "Only new requires canvas dimensions and accepts a name")
    if method == "agent.set_project" and "project_root" not in params and "project_name" not in params:
        raise ValueError("agent.set_project requires project_root or project_name")
    if method == "document.create":
        actual = paired("width", "height")
        grid = paired("grid_width", "grid_height")
        scale = params.get("pixel_scale", 1)
        if mode == "paint":
            require(actual and not grid and scale == 1 and
                    not {"palette", "indexed_palette", "max_colors"}.intersection(params),
                    "Paint documents require canvas dimensions and paint parameters")
        else:
            require(actual or grid, "Supply canvas dimensions or grid dimensions")
            for dimension in ("width", "height"):
                if actual:
                    require(params[dimension] % scale == 0, f"{dimension} must be divisible by pixel_scale")
                if grid:
                    expected = params["grid_" + dimension] * scale
                    require(expected <= 2147483647 and (not actual or params[dimension] == expected),
                            f"Inconsistent {dimension} and grid_{dimension}")
            fill = params.get("fill_color", "transparent")
            if (params.get("indexed_palette", True) or params.get("max_colors")) and len(fill) == 9:
                require(fill[-2:].upper() in ("00", "FF"), "Indexed or limited fills require binary alpha")
    if method == "document.open" and params["path"].lower().endswith(".artlab"):
        require("history_step" in params, "Opening .artlab requires history_step")
        require(not {"mode", *PIXEL_CONFIG}.intersection(params), "History restore does not accept mode or pixel options")
    elif method in ("document.open", "document.save", "document.export"):
        require("history_step" not in params and "history_allow_incomplete" not in params,
                "History options require an .artlab path")
        require(params["path"].lower().endswith((".kra", ".png")), "Expected a .kra or .png path")
    if method == "document.save":
        if foreground and not params.get("copy_only"):
            require(params["path"].lower().endswith(".kra"), "Use export or copy_only for PNG")
        require("update_current" not in params or (foreground and not params.get("copy_only")),
                "update_current requires a foreground project save")
    if method == "document.export":
        require(params.get("layer_name") is None or params.get("layers") is None, "Choose layer_name or layers")
        if params["path"].lower().endswith(".kra"):
            require(params.get("layer_name") is None and params.get("layers") is None and params.get("crop_rect") is None,
                    "KRA export does not support layer filtering or crop_rect")
    if method == "canvas.observe":
        require(params.get("crop_rect") is None or params.get("crop_grid_rect") is None, "Choose one crop coordinate system")
        require(params.get("layer_name") is None or params.get("layers") is None, "Choose layer_name or layers")
    if method == "canvas.study":
        for view in params.get("views", ()):
            focus = view.get("focus_changes", False)
            if "layers" in view or "overrides" in view:
                require("layer_name" not in params and not focus and view.get("source", "current") == "current",
                        "Layer views require a current view without layer_name or focus_changes")
                validate_layer_view(view)
            require(not (focus and "crop_rect" in view), "Choose crop_rect or focus_changes for each view")
            if focus or view.get("source", "current") != "current":
                require("compare_to" in params, "Before, difference and focus_changes views require compare_to")
    if method == "canvas.focus":
        setting = params["action"] == "set"
        require(("regions" in params) == setting and ("focus_id" in params) != setting,
                "Set requires regions only. Look, rebase and clear require focus_id only")
    if method == "recording.inspect":
        if "from_op" in params and "to_op" in params:
            require(params["from_op"] <= params["to_op"], "from_op must not exceed to_op")
        if "output_path" in params:
            require(params["output_path"].lower().endswith(".png"), "Expected a .png output_path")
            require("at_op" in params, "output_path requires at_op")
        if params.get("crop_rect") is not None:
            require("at_op" in params, "crop_rect requires at_op")
    if "dynamics" in params:
        require(bool(params["dynamics"]), "Choose at least one dynamic channel")
        if method == "input.stroke":
            points = params["points"]
            require(any(p["x"] != points[0]["x"] or p["y"] != points[0]["y"] for p in points[1:]),
                    "Dynamics require a nonzero stroke path")
            require(result.setdefault("dispatch_mode", "engine_stroke") == "engine_stroke",
                    "Dynamics requires engine_stroke")
    if method == "brush.preview":
        if {"points", "crop_rect", "target_layer", "target_uuid", "smooth", "dynamics",
                "taper_start", "taper_end"}.intersection(params):
            require({"points", "crop_rect"} <= params.keys() and ("target_uuid" in params) == foreground
                    and ("target_layer" in params) != foreground, "Supply crop_rect, points and a proof layer")
            require(not {"width", "height", "output_path"}.intersection(params),
                    "Canvas proofs use crop_rect and inline output")
    if method == "brush.preview" and "output_path" in params:
        require(not foreground, "Foreground brush previews do not accept output_path")
        require(params["output_path"].lower().endswith(".png"), "Expected a .png output_path")
    if method == "color.set":
        require(any(k in params for k in ("foreground", "background", "palette_index")), "Supply a color or palette_index")
        require(not ("foreground" in params and "palette_index" in params), "Choose foreground or palette_index")
    if method == "color.sample":
        require(paired("x", "y") != paired("gx", "gy"), "Choose one coordinate pair")
        require((params.get("source") == "layer") == ("layer_name" in params), "Supply layer_name for source layer")
    if method in ("layer.select", "layer.update", "layer.reorder", "layer.delete", "layer.duplicate",
                  "layer.merge_down", "layer.mask", "layer.clip", "layer.transform", "layer.filter", "layer.filter_preview",
                  "layer.filter_mask", "selection.alpha", "selection.store", "layer.fill"):
        if foreground:
            require("target_uuid" in params and "name" not in params, "Foreground layer commands require target_uuid only")
        else:
            require("name" in params and "target_uuid" not in params, "Offscreen layer commands require name only")
    if method in ("selection.polygon", "selection.preview", "layer.fill"):
        if "points" not in params:
            require(not ({"curve", "snap_radius", "antialias", "feather", "mode"} & params.keys()),
                    "Lasso options require points")
        if params.get("curve") == "bezier":
            require(len(params["points"]) % 3 == 1, "Bezier needs a start and control/control/end triples")
        require("snap_radius" not in params or params.get("curve") == "magnetic", "snap_radius is magnetic only")
        if method == "layer.fill":
            require(params.get("opacity", 1) > 0, "Fill opacity must be positive")
    if method == "selection.store":
        require(params["mask_name"].strip(), "Expected a non-blank mask name")
    if method == "layer.clip":
        require(params["group_name"] != params["new_name"], "Choose distinct group and layer names")
    if method in ("layer.filter", "layer.filter_preview"):
        _validate_filter(params)
    if method == "layer.filter_mask":
        action = params["action"]
        create = action == "create"
        require(("mask_name" in params) == create and ("mask_uuid" in params) != create,
                "Provide mask_name for creation, mask_uuid for other actions")
        require(("scope" in params) == create and ("visible" in params) == (action == "visibility"),
                "Supply scope only on create and visible only on visibility")
        filtered = {k: v for k, v in params.items() if k not in ("action", "mask_name", "mask_uuid", "visible")}
        if action in ("create", "update"):
            require("effect" in filtered, "Supply a filter effect")
            _validate_filter(filtered)
        else:
            require(not filtered.keys() - LAYER_TARGET.keys() - SESSION.keys(), "Unexpected filter parameters")
    if method == "layer.transform":
        if {"new_name", "group_name", "source_uuid", "previous_uuid", "mesh", "pushes"}.intersection(params):
            require(params["scope"] == "layer" and "new_name" in params
                    and paired("source_uuid", "previous_uuid") != ("group_name" in params)
                    and ("mesh" in params) != ("pushes" in params), "Invalid warp target or displacement")
            require(params.get("group_name") != params["new_name"] and not
                    {"dx", "dy", "scale_x", "scale_y", "angle", "pivot", "corners", "interpolation"}.intersection(params),
                    "Choose distinct names and omit affine and interpolation fields for warp")
        elif "corners" in params:
            require(not {"dx", "dy", "scale_x", "scale_y", "angle", "pivot"}.intersection(params),
                    "Corners exclude affine parameters")
        else:
            sx, sy = params.get("scale_x", 1), params.get("scale_y", 1)
            require(sx != 0 and sy != 0, "Scale factors must be nonzero")
            require(sx != 1 or sy != 1 or any(params.get(k, 0) for k in ("dx", "dy", "angle")),
                    "Supply a translation, scale, angle or corners")
    if method == "layer.mask":
        create = params["action"] == "create"
        require(("mask_name" in params) == create and ("mask_uuid" in params) != create,
                "Create needs mask_name. Other mask actions need mask_uuid")
        if params["action"] == "paint":
            require({"points", "size", "value"} <= params.keys(), "Mask painting needs points, size and value")
        else:
            require(not {"points", "size", "value", "smooth", "taper_start", "taper_end", "preset_name",
                         "opacity", "flow"}.intersection(params), "Brush options require paint")
        if params["action"] == "observe":
            require(not params.get("return_canvas"), "Observe returns the mask directly")
        else:
            require(not {"crop_rect", "max_side"}.intersection(params), "Crop options require observe")
    if method in ("layer.create", "layer.import_image", "layer.reorder"):
        reference = "reference_uuid" if foreground else "reference_layer"
        if foreground:
            require("above_layer" not in params and "reference_layer" not in params, "Use reference_uuid with binding")
        else:
            require("reference_uuid" not in params, "reference_uuid requires binding")
        placement = params.get("placement", "above")
        if "above_layer" in params:
            require("reference_layer" not in params, "Choose above_layer or reference_layer")
            require(placement == "above", "above_layer requires placement 'above'")
        if method == "layer.reorder":
            require((placement in ("above", "below", "inside")) == (reference in params),
                    f"Supply {reference} only for relative placement")
        elif placement == "inside":
            require(reference in params, f"placement 'inside' requires {reference}")
        elif placement in ("top", "bottom"):
            require(reference not in params, "top or bottom placement does not accept a reference layer")
    if method == "layer.import_image" and params.get("fit_canvas"):
        require("width" not in params and "height" not in params, "Choose fit_canvas or explicit width/height")
    if method == "layer.merge_down":
        require(("reference_uuid" in params) == foreground, "Supply reference_uuid for foreground merge only")
    if method in ("history.undo", "history.redo") and foreground:
        require(params.get("steps", 1) == 1, "Foreground history commands accept one step per request")
    if method == "pixel.palette":
        action = params["action"]
        require((action in ("set_slot", "add")) == ("color" in params), "Invalid color for palette action")
        require((action in ("set_slot", "remove_slot")) == ("index" in params), "Invalid index for palette action")
        require(action == "set_slot" or "sync_canvas" not in params, "sync_canvas applies to set_slot")
    if method in ("pixel.stroke", "pixel.line", "pixel.rect", "pixel.fill"):
        require(sum(("color" in params, "palette_index" in params, params.get("eraser", False))) <= 1,
                "Choose one of color, palette_index and eraser")
    if paired("expected_run_id", "expected_document_generation"):
        require(not foreground, "Expected document fields are only for offscreen operations")
    if "expected_layer_uuid" in params:
        target = "target_layer" if method == "input.stroke" else "name"
        require("expected_run_id" in params and target in params, "Expected layer UUID requires a guarded, named offscreen target")
    if method == "input.stroke":
        if params.get("feedback"):
            require(result.setdefault("dispatch_mode", "engine_stroke") == "engine_stroke",
                    "Stroke feedback requires engine_stroke")
        require(not ("target_layer" in params and "target_node" in params), "Choose one target layer")
        require(("target_uuid" in params) == foreground, "Foreground strokes require target_uuid")
        if foreground:
            require("target_layer" not in params and "target_node" not in params and
                    result.setdefault("dispatch_mode", "engine_stroke") == "engine_stroke",
                    "Foreground strokes use engine_stroke and target_uuid only")
        else:
            result.setdefault("dispatch_mode", "gui_tablet")
        result["points"] = [_POINT_DEFAULTS | point for point in params["points"]]
    return result


def resample_polyline(points: list[dict], count: int) -> list[dict]:
    """Sample a polyline at equal arc lengths, preserving endpoints and total elapsed time.

    Optional sensor channels use linear interpolation and a zero value at unspecified
    samples. A stationary polyline uses equally spaced sample indices.
    """
    check(POINTS, points, "points")
    if type(count) is not int or count < (2 if len(points) > 1 else 1):
        raise ValueError("count must be positive and allow both endpoints")
    samples = [_POINT_DEFAULTS | p for p in points]
    distances = [0.0, *accumulate(math.dist((a["x"], a["y"]), (b["x"], b["y"])) for a, b in pairwise(samples))]
    if distances[-1] == 0:
        distances = list(range(len(samples)))
    times = list(accumulate(p["dt_ms"] for p in samples))
    channels = sorted(set().union(*samples) - {"dt_ms"})
    result = []
    previous_time = 0.0
    for i in range(count):
        target = distances[-1] * i / max(count - 1, 1)
        start = max(0, min(bisect_right(distances, target) - 1, len(samples) - 2))
        end = min(start + 1, len(samples) - 1)
        span = distances[end] - distances[start]
        fraction = (target - distances[start]) / span if span else 0.0
        if i == 0 or i == count - 1:
            start = end = 0 if i == 0 else len(samples) - 1
            fraction = 0.0
        point = {k: samples[start].get(k, 0.0) * (1 - fraction) + samples[end].get(k, 0.0) * fraction
                 for k in channels}
        elapsed = times[start] + fraction * (times[end] - times[start])
        point["dt_ms"] = elapsed - previous_time
        result.append(point)
        previous_time = elapsed
    return result
