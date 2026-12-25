"""Protocol 3.2 contracts for local RPC, CLI arguments and MCP discovery."""

from dataclasses import dataclass, replace

from ..session.config import DEFAULT_STARTUP_TIMEOUT, SESSION_PATTERN


def obj(properties, required=()):
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


def choice(*values):
    return {"type": "string", "enum": list(values)}


def array(item, minimum=0):
    return {"type": "array", "items": item, "minItems": minimum}


STRING = {"type": "string"}
NAME = STRING | {"minLength": 1}
PRESET_SAVE_NAME = NAME | {"maxLength": 64}
INT = {"type": "integer", "minimum": -2147483648, "maximum": 2147483647}
POS = INT | {"minimum": 1}
INDEX = INT | {"minimum": 0}
NUMBER = {"type": "number"}
UNIT = NUMBER | {"minimum": 0, "maximum": 1}
BOOL = {"type": "boolean"}
FALSE = BOOL | {"default": False}
TRUE = BOOL | {"default": True}
RGB = STRING | {"pattern": "^#[0-9A-Fa-f]{6}$"}
RGBA = STRING | {"pattern": "^#[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?$"}
SESSION = {
    "session_id": NAME | {"maxLength": 32, "pattern": f"^{SESSION_PATTERN}$"},
}
CANVAS = {"return_canvas": FALSE}
FG_ID = STRING | {"pattern": "^[a-f0-9]{32}$"}
PART = NAME | {"maxLength": 96, "pattern": r"^[^\s\x00-\x1f\x7f-\x9f](?:[^\x00-\x1f\x7f-\x9f]*[^\s\x00-\x1f\x7f-\x9f])?$"}
PART_HELP = " Optional part names a component in active history (history_marks)."
BINDING = STRING | {"pattern": r"^[a-f0-9]{32}\.[a-f0-9]{32}$"}
LAYER_UUID = STRING | {"pattern": r"^\{[a-fA-F0-9]{8}-[a-fA-F0-9]{4}-[a-fA-F0-9]{4}-[a-fA-F0-9]{4}-[a-fA-F0-9]{12}\}$"}
LAYER_ADDRESS = {"name": NAME, "binding": BINDING, "target_uuid": LAYER_UUID}
LAYER_TARGET = CANVAS | LAYER_ADDRESS
LAYER_TARGET_HELP = " Use name offscreen or binding + target_uuid."
TRANSFORM_COORD = NUMBER | {"minimum": -1000000, "maximum": 1000000}
TRANSFORM_POINT = obj({"x": TRANSFORM_COORD, "y": TRANSFORM_COORD}, ("x", "y"))
TRANSFORM_SCALE = NUMBER | {"minimum": -64, "maximum": 64, "default": 1}
MODE = choice("paint", "true_pixel")
PREVIEW_MODE = choice("normal")
PROJECT_NAME = NAME | {"maxLength": 64}
PROJECT_SOURCE = choice("explicit", "path_inferred", "cwd")
LAYER_TYPE = choice("paint", "group")
LAYER_PLACEMENT = choice("above", "below", "top", "bottom", "inside")
REORDER_PLACEMENT = choice("up", "down", "top", "bottom", "above", "below", "inside")
TIP_SHAPE = choice("square", "circle")
SMUDGE_MODE = choice("smearing", "dulling")
PIXEL_CONFIG = {"pixel_scale": POS, "max_colors": POS | {"type": ["integer", "null"]}, "indexed_palette": BOOL}
BRUSH_COMMON = {
    "size": NUMBER | {"minimum": 0.1, "maximum": 5000},
    "opacity": UNIT,
    "flow": UNIT,
    "blend_mode": NAME,
}
PAINT_BRUSH = {"preset_name": NAME} | BRUSH_COMMON
DEEP_BRUSH = {
    "tip_shape": TIP_SHAPE,
    "softness": UNIT,
    "spacing": NUMBER | {"minimum": 0.01, "maximum": 5},
    "auto_spacing": BOOL,
    "ratio": NUMBER | {"minimum": 0.05, "maximum": 1},
    "angle": NUMBER | {"minimum": 0, "maximum": 360},
    "follow_drawing_angle": BOOL,
    "pressure_size": BOOL,
    "pressure_opacity": BOOL,
    "smudge_mode": SMUDGE_MODE,
    "smudge_length": UNIT,
    "color_rate": UNIT,
    "scatter_x": NUMBER | {"minimum": 0, "maximum": 5},
    "scatter_y": NUMBER | {"minimum": 0, "maximum": 5},
}
PIXEL_COLOR = {"color": RGB, "palette_index": INDEX, "eraser": FALSE, "target_layer": NAME}
TIP = {"brush_size": POS | {"maximum": 64, "default": 1}, "brush_shape": choice("square", "circle") | {"default": "square"}}
TILT = NUMBER | {"minimum": -60, "maximum": 60, "default": 0}
POINT = obj({"x": NUMBER, "y": NUMBER, "pressure": UNIT | {"default": 1}, "x_tilt": TILT, "y_tilt": TILT,
             "rotation": NUMBER, "tangential_pressure": NUMBER, "speed": NUMBER,
             "dt_ms": NUMBER | {"minimum": 0, "default": 8}}, ("x", "y"))
POINTS = array(POINT, 1)
VERTEX = obj({"x": NUMBER | {"minimum": 0}, "y": NUMBER | {"minimum": 0}}, ("x", "y"))
SAMPLE = obj({"x": INDEX, "y": INDEX}, ("x", "y"))
SELECTION_OPTIONS = {
    "mode": choice("replace", "add", "subtract", "intersect") | {"default": "replace"},
    "feather": INDEX | {"maximum": 128, "default": 0},
}
LASSO = {
    "points": array(VERTEX, 3) | {"maxItems": 4096}, "antialias": TRUE,
    "curve": choice("polygon", "freehand", "bezier", "magnetic"),
    "snap_radius": POS | {"maximum": 24},
}
GRID_POINT = obj({"gx": INT, "gy": INT}, ("gx", "gy"))
RECT = obj({"x": INT, "y": INT, "width": POS, "height": POS}, ("x", "y", "width", "height"))
GRID_RECT = obj({"gx": INT, "gy": INT, "gwidth": POS, "gheight": POS}, ("gx", "gy", "gwidth", "gheight"))
PATH = NAME

TAPER = NUMBER | {"minimum": 0, "maximum": 0.49, "default": 0}
DYNAMIC_CURVE = array(UNIT, 2) | {"maxItems": 32}
DYNAMICS = obj({"size": DYNAMIC_CURVE, "opacity": DYNAMIC_CURVE, "flow": DYNAMIC_CURVE,
                "speed": array(NUMBER | {"minimum": 0.01, "maximum": 20}, 2) | {"maxItems": 32}})
PATH_FIELDS = {"points": POINTS, "smooth": FALSE, "taper_start": TAPER, "taper_end": TAPER}
WARP = {k: TRANSFORM_COORD for k in ("x", "y", "dx", "dy")}
WARP_PUSH = WARP | {"radius": NUMBER | {"minimum": 1, "maximum": 4096}}
LAYER_VIEW = {
    "layers": array(NAME, 1) | {"maxItems": 64},
    "overrides": array(obj({"layer_name": NAME, "visible": BOOL, "opacity": UNIT, "blend_mode": NAME},
                           ("layer_name",)), 1) | {"maxItems": 64},
}
STUDY_VIEW = obj(LAYER_VIEW | {
    "source": choice("current", "before", "difference") | {"default": "current"},
    "mode": choice("color", "grayscale", "values", "saturation", "alpha", "edges", "blur", "red", "green", "blue")
            | {"default": "color"},
    "mirror": FALSE, "crop_rect": RECT, "focus_changes": FALSE,
    "view_scale": POS | {"maximum": 16, "default": 1},
})
STUDY_FIELDS = {
    "crop_rect": RECT, "layer_name": NAME, "remember": FALSE, "compare_to": FG_ID,
    "max_side": POS | {"minimum": 32, "maximum": 4096, "default": 640},
    "padding": INDEX | {"maximum": 2048, "default": 24}, "columns": POS | {"maximum": 3},
    "views": array(STUDY_VIEW, 1) | {"maxItems": 6, "default": [{}]},
}

# Both filter calls take the same effect-specific arguments. Only the writing
# call accepts return_canvas. The preview always returns the composite image.
FILTER_CHANNEL = choice("rgb", "red", "green", "blue") | {"default": "rgb"}
FILTER_TONE = choice("shadows", "midtones", "highlights")
FILTER_AMOUNT = UNIT | {"minimum": 0.01}
FILTER_SHIFT = INT | {"minimum": -100, "maximum": 100, "default": 0}
FILTER_RADIUS = NUMBER | {"minimum": 0.1, "maximum": 64}
FILTER_OPTIONS = {
    "curves": {"channel": FILTER_CHANNEL,
               "points": array(obj({"x": UNIT, "y": UNIT}, ("x", "y")), 2) | {"maxItems": 32}},
    "levels": {"channel": FILTER_CHANNEL, "input_black": UNIT | {"default": 0}, "input_white": UNIT | {"default": 1},
               "gamma": NUMBER | {"minimum": 0.1, "maximum": 10, "default": 1},
               "output_black": UNIT | {"default": 0}, "output_white": UNIT | {"default": 1}},
    "hsv": {"hue": INT | {"minimum": -180, "maximum": 180, "default": 0},
            "saturation": FILTER_SHIFT, "value": FILTER_SHIFT},
    "color_balance": {"tone": FILTER_TONE, "cyan_red": FILTER_SHIFT, "magenta_green": FILTER_SHIFT,
                      "yellow_blue": FILTER_SHIFT, "preserve_luminosity": TRUE},
    "gaussian_blur": {"radius": FILTER_RADIUS},
    "unsharp": {"radius": FILTER_RADIUS, "strength": NUMBER | {"minimum": 0.01, "maximum": 5, "default": 0.5},
                "threshold": INDEX | {"maximum": 255, "default": 0}, "lightness_only": TRUE},
    "dodge": {"tone": FILTER_TONE, "exposure": FILTER_AMOUNT},
    "burn": {"tone": FILTER_TONE, "exposure": FILTER_AMOUNT},
}
FILTER_COMMON = {"scope": choice("layer", "selection"), "effect": choice(*FILTER_OPTIONS),
                 "mix": FILTER_AMOUNT | {"default": 1}}
FILTER_FIELDS = FILTER_COMMON | {key: rule for options in FILTER_OPTIONS.values() for key, rule in options.items()}
FILTER_HELP = " Only supply parameters for the selected effect." + LAYER_TARGET_HELP


@dataclass(frozen=True)
class Method:
    cli: str
    tool: str
    description: str
    schema: dict


def method(cli, tool, description, fields=None, required=()):
    return Method(cli, "krita_" + tool, description, obj(SESSION | (fields or {}), required))


METHODS = {
    "foreground.control": Method(
        "foreground", "krita_foreground",
        "List, open, create or attach a view. Use binding to edit, pause or detach. Reconnect a lost client. "
        "Read artist feedback with notes, acknowledge with note_done and note_id. "
        "On open, continue_history appends only to a sealed v7 history matching the saved KRA. "
        "Resume a paused view only after explicit handback, then recheck edits.",
        obj({"action": choice("list", "attach", "new", "open", "reconnect", "resume", "status", "pause", "detach",
                              "notes", "note_done"), "note_id": FG_ID,
             "run_id": FG_ID, "window_id": FG_ID, "view_id": FG_ID, "binding": BINDING,
             "connection_id": FG_ID, "owner_id": FG_ID, "path": PATH, "continue_history": PATH,
             "width": POS, "height": POS, "name": NAME}, ("action",))),
    "recording.start": method("record-start", "record_start", "Arm recording or capture the current document baseline.",
                              {"output_dir": PATH, "overwrite": FALSE, "substrokes": TRUE,
                               "max_substrokes": {"type": "integer", "minimum": 1, "maximum": 32, "default": 12},
                               "substroke_step_px": NUMBER | {"minimum": 4, "default": 48},
                               "substroke_step_cells": {"type": "integer", "minimum": 1, "maximum": 64, "default": 4}}, ("output_dir",)),
    "recording.status": method("record-status", "record_status", "Read recorder state, dimensions, counts and bytes."),
    "recording.stop": method("record-stop", "record_stop", "Flush and seal the current recording bundle."),
    "recording.inspect": method("inspect-process", "inspect_process",
                                "Inspect live or completed recording operations and optionally reconstruct canvas state at an operation index.",
                                {"from_op": INDEX | {"default": 0}, "to_op": INDEX, "layer": NAME,
                                 "limit": POS | {"maximum": 500, "default": 100}, "at_op": INDEX,
                                 "crop_rect": RECT | {"type": ["object", "null"]}, "output_path": PATH,
                                 "return_image": BOOL}),
    "agent.ping": method("ping", "ping", "Read instance identity, readiness and active document mode.", {"observer": FALSE}),
    "window.set_preview_visible": method("preview", "set_preview_visible",
                                         "Show or hide the native read-only preview of this session.",
                                         CANVAS | {"visible": BOOL, "preview_mode": PREVIEW_MODE,
                                                   "project_root": PATH, "project_name": PROJECT_NAME}, ("visible",)),
    "agent.set_project": method("set-project", "set_project", "Identify the project associated with this session.",
                                {"project_root": PATH, "project_name": PROJECT_NAME,
                                 "project_source": PROJECT_SOURCE | {"default": "explicit"}}),
    "agent.shutdown": method("shutdown", "shutdown", "Shut down Krita and wait for its process to exit.", {"force": FALSE}),
    "selection.rectangle": method("selection-rectangle", "selection_rectangle",
        "Select an in-bounds pixel rectangle, feathering before combination.",
        CANVAS | RECT["properties"] | SELECTION_OPTIONS, RECT["required"]),
    "selection.alpha": method("selection-alpha", "selection_alpha",
        "Select raw static paint alpha inside the canvas, ignoring layer opacity and masks." + LAYER_TARGET_HELP,
        LAYER_TARGET | SELECTION_OPTIONS),
    "selection.polygon": method("selection-polygon", "selection_polygon",
        "Closed lasso. Bezier: start then control/control/end triples. Magnetic snaps to this canvas only.",
        CANVAS | LASSO | SELECTION_OPTIONS, ("points",)),
    "selection.preview": method("selection-preview", "selection_preview",
        "Show current selection or proposed lasso (points) without editing. Default overlay.",
        LASSO | SELECTION_OPTIONS | {"binding": BINDING, "view": choice("overlay", "mask"),
                                    "crop_rect": RECT, "max_side": POS | {"minimum": 32, "maximum": 4096}}),
    "selection.adjust": method("selection-adjust", "selection_adjust",
        "Grow or shrink the current selection in canvas pixels.",
        CANVAS | {"binding": BINDING, "action": choice("grow", "shrink"), "radius": POS | {"maximum": 128}},
        ("action", "radius")),
    "selection.store": method("selection-store", "selection_store",
        "Save or restore a named inactive selection mask under a layer." + LAYER_TARGET_HELP,
        LAYER_TARGET | {"action": choice("save", "restore"), "mask_name": NAME}, ("action", "mask_name")),
    "layer.fill": method("layer-fill", "layer_fill",
        "Fill current selection or a closed lasso (points) clipped to it if active." + LAYER_TARGET_HELP + PART_HELP,
        LAYER_TARGET | LASSO | {"feather": SELECTION_OPTIONS["feather"], "color": RGB, "opacity": UNIT,
                                "part": PART}, ("color",)),
    "selection.feather": method("selection-feather", "selection_feather",
        "Soften the active global selection with a radius in canvas pixels.",
        CANVAS | {"radius": POS | {"maximum": 128}}, ("radius",)),
    "selection.invert": method("selection-invert", "selection_invert",
        "Invert the active global selection within the canvas.", CANVAS),
    "selection.info": method("selection-info", "selection_info",
        "Read global selection status, exact bounds and optional coverage samples at integer canvas pixels.",
        CANVAS | {"samples": array(SAMPLE, 1) | {"maxItems": 256}}),
    "selection.clear": method("selection-clear", "selection_clear",
        "Remove the global paint selection. Undoable when active.", CANVAS),
    "document.create": method("doc-create", "doc_create", "Paint requires width and height. True pixel accepts grid dimensions or canvas dimensions divisible by pixel_scale.",
                              CANVAS | PIXEL_CONFIG | {"mode": MODE | {"default": "paint"}, "name": NAME | {"default": "Untitled"},
                              "pixel_scale": POS | {"default": 1}, "indexed_palette": TRUE,
                              "max_colors": PIXEL_CONFIG["max_colors"] | {"default": None}, "width": POS, "height": POS,
                              "grid_width": POS, "grid_height": POS, "palette": array(RGB),
                              "resolution_ppi": NUMBER | {"exclusiveMinimum": 0},
                              "fill_color": STRING | {"pattern": "^(transparent|#[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?)$"}}),
    "document.open": method("doc-open", "doc_open",
                            "Open a KRA or PNG. Annotated KRA restores its grid. An explicit true_pixel import requires uniform blocks and binary alpha. "
                            "Restore an .artlab step into a new unsaved document using history_step (0 for the initial state). "
                            "Use history_allow_incomplete only for committed steps of live or interrupted v7 archives. "
                            "With a KRA, continue_history selects the matching sealed v7 .artlab to append a session. "
                            "Omit mode and pixel options when restoring. Review the KRA manually if document.load_warning is true.",
                            CANVAS | PIXEL_CONFIG | {"path": PATH, "mode": MODE, "history_step": INDEX,
                                                     "history_allow_incomplete": FALSE, "continue_history": PATH}, ("path",)),
    "document.save": method("doc-save", "doc_save", "Save KRA. Foreground uses a new path, update_current with backup, or copy_only for a detached KRA/PNG.",
                            CANVAS | {"path": PATH, "copy_only": FALSE, "update_current": FALSE}, ("path",)),
    "document.export": method("export", "export",
                              "Non-destructively export the merged canvas, one layer, or a layer subset to PNG or a full copy to KRA.",
                              {"path": PATH, "layer_name": NAME,
                               "layers": array(NAME, 1),
                               "crop_rect": RECT | {"type": ["object", "null"]}}, ("path",)),
    "document.close": method("doc-close", "doc_close", "Close the active document.", CANVAS | {"force": TRUE}),
    "document.info": method("doc-info", "doc_info", "Read the document, brush, layers and pixel palette.", CANVAS),
    "canvas.focus": method("focus", "focus_canvas",
        "Set 1-4 regions on a paint document. Look, rebase or clear by focus_id. Compare whole and local views.",
        {"binding": BINDING, "action": choice("set", "look", "rebase", "clear"),
         "focus_id": FG_ID, "regions": array(RECT, 1) | {"maxItems": 4},
         "max_side": POS | {"minimum": 32, "maximum": 1024}, "summary_only": FALSE}, ("action",)),
    "canvas.contribution": method("layer-contribution", "layer_contribution",
        "Compare the composite with and without one uniquely named paint layer on a private copy.",
        {"binding": BINDING, "layer_name": NAME, "crop_rect": RECT,
         "samples": array(SAMPLE, 1) | {"maxItems": 16},
         "max_side": POS | {"minimum": 32, "maximum": 1024}, "summary_only": FALSE}, ("layer_name", "crop_rect")),
    "canvas.histogram": method("canvas-histogram", "canvas_histogram",
        "Read a canvas or layer histogram in canvas pixels.",
        {"binding": BINDING, "crop_rect": RECT, "layer_name": NAME,
         "bins": {"type": "integer", "enum": [16, 64, 256], "default": 16}}),
    "canvas.study": method("study", "study_canvas",
        "Inspect absolute crops. Current views can show a layers subset (including hidden layers) or preview "
        "overrides on the full stack. Each override needs a unique layer_name and at least one property. "
        "Use remember then compare_to for before/difference views.",
        {"binding": BINDING} | STUDY_FIELDS),
    "canvas.observe": method("observe", "observe_canvas",
                             "Read the projection, one layer, or a layer subset as PNG. Supports crop_rect, view_scale, show_grid and show_rulers in paint and true_pixel modes; crop_grid_rect requires true_pixel.",
                             {"crop_rect": RECT | {"type": ["object", "null"]},
                              "crop_grid_rect": GRID_RECT | {"type": ["object", "null"]},
                              "layer_name": NAME | {"type": ["string", "null"]},
                              "layers": array(NAME, 1),
                              "view_scale": POS | {"maximum": 32, "default": 1},
                              "show_grid": FALSE, "show_rulers": FALSE,
                              "grid_step_px": INT | {"minimum": 4, "maximum": 1000, "default": 100}, "observer": FALSE}),
    "color.set": method("color-set", "set_color", "Set foreground or a palette slot, background, or both foreground and background.",
                        CANVAS | {"foreground": RGBA, "background": RGBA, "palette_index": INDEX}),
    "color.sample": method("color-sample", "sample_color",
                           "Supply x/y or gx/gy. Supply layer_name when source is layer. Supports circular neighborhood radius averaging and foreground blend.",
                           CANVAS | {"x": INT, "y": INT, "gx": INT, "gy": INT,
                                     "source": choice("merged", "active_layer", "layer") | {"default": "merged"},
                                     "layer_name": NAME, "set_foreground": FALSE,
                                     "radius": INT | {"minimum": 0, "maximum": 64, "default": 0},
                                     "blend": UNIT | {"default": 1}}),
    "brush.list_presets": method("presets", "list_presets", "Search installed brush presets by name and paint engine.",
                                 {"query": STRING, "paintop_id": NAME, "limit": POS | {"maximum": 1000, "default": 200}}),
    "brush.get": method("brush-get", "get_brush", "Read the effective brush preset and structured settings."),
    "brush.set": method("brush-set", "set_brush", "Select a preset and set standard or structured deep brush properties.",
                        CANVAS | PAINT_BRUSH | {"eraser": BOOL} | DEEP_BRUSH),
    "brush.save_preset": method("brush-save", "brush_save_preset",
                                "Clone and save a custom brush preset (.kpp) with structured parameter overrides.",
                                CANVAS | {"name": PRESET_SAVE_NAME, "base_preset": NAME, "overwrite": TRUE, "activate": TRUE}
                                | BRUSH_COMMON | {"eraser": BOOL} | DEEP_BRUSH, ("name",)),
    "brush.preview": method("brush-preview", "brush_preview",
                            "Preview a swatch or a detached proof with points, crop_rect and target_layer (binding + target_uuid in foreground). "
                            "With binding omit output_path and stop on pause.",
                            PAINT_BRUSH | {"eraser": BOOL} | DEEP_BRUSH
                            | PATH_FIELDS | {"dynamics": DYNAMICS, "crop_rect": RECT,
                                             "target_layer": NAME, "target_uuid": LAYER_UUID}
                            | {"color": RGBA,
                               "width": INT | {"minimum": 120, "maximum": 1200, "default": 480},
                               "height": INT | {"minimum": 80, "maximum": 600, "default": 200},
                               "output_path": PATH}),
    "layer.list": method("layers", "layer_list", "List layers from top to bottom."),
    "layer.blend_modes": method("layer-blend-modes", "layer_blend_modes",
        "List blend mode IDs supported by the current paint document.", {"binding": BINDING}),
    "layer.filter_preview": method("layer-filter-preview", "layer_filter_preview",
        "Preview a paint layer filter as a composite PNG without changing the document." + FILTER_HELP,
        LAYER_ADDRESS | FILTER_FIELDS, ("scope", "effect")),
    "layer.filter": method("layer-filter", "layer_filter",
        "Apply a paint layer filter in one undo step." + FILTER_HELP,
        LAYER_TARGET | FILTER_FIELDS, ("scope", "effect")),
    "layer.filter_mask": method("layer-filter-mask", "layer_filter_mask",
        "Create a filter mask with mask_name, scope and effect. Use mask_uuid for other actions." + LAYER_TARGET_HELP,
        LAYER_TARGET | {"action": choice("create", "update", "visibility", "remove"),
                        "mask_name": NAME, "mask_uuid": LAYER_UUID, "visible": BOOL}
        | {k: v for k, v in FILTER_FIELDS.items() if k != "mix"}, ("action",)),
    "layer.clip": method("layer-clip", "layer_clip",
        "Group the target with a new paint layer inheriting its alpha. Use distinct names." + LAYER_TARGET_HELP,
        LAYER_TARGET | {"group_name": NAME, "new_name": NAME, "opacity": UNIT | {"default": 1},
                        "blend_mode": NAME | {"default": "normal"}}, ("group_name", "new_name")),
    "layer.transform": method("layer-transform", "layer_transform",
        "Scale, rotate clockwise, then translate. Or map to convex corners clockwise from top left. "
        "Warp via mesh or pushes with new_name and group_name (source_uuid + previous_uuid on update)." + LAYER_TARGET_HELP,
        LAYER_TARGET | {"scope": choice("layer", "selection"),
                        "new_name": NAME, "group_name": NAME, "source_uuid": LAYER_UUID, "previous_uuid": LAYER_UUID,
                        "mesh": array(obj(WARP, tuple(WARP)), 9) | {"maxItems": 81},
                        "pushes": array(obj(WARP_PUSH, tuple(WARP_PUSH)), 1) | {"maxItems": 64},
                        "dx": TRANSFORM_COORD | {"default": 0}, "dy": TRANSFORM_COORD | {"default": 0},
                        "scale_x": TRANSFORM_SCALE, "scale_y": TRANSFORM_SCALE,
                        "angle": NUMBER | {"minimum": -360, "maximum": 360, "default": 0},
                        "pivot": TRANSFORM_POINT, "corners": array(TRANSFORM_POINT, 4) | {"maxItems": 4},
                        "interpolation": choice("bilinear", "nearest") | {"default": "bilinear"}}, ("scope",)),
    "layer.mask": method("layer-mask", "layer_mask",
        "Create/replace transparency from selection. Use mask_uuid after creation. Paint with points, size, value "
        "(0 hide, 255 reveal)." + LAYER_TARGET_HELP,
        LAYER_TARGET | PATH_FIELDS | {k: PAINT_BRUSH[k] for k in ("preset_name", "size", "opacity", "flow")}
        | {"action": choice("create", "replace", "remove", "paint", "observe"), "mask_name": NAME,
           "mask_uuid": LAYER_UUID, "value": INDEX | {"maximum": 255}, "crop_rect": RECT,
           "max_side": POS | {"minimum": 32, "maximum": 4096}},
        ("action",)),
    "layer.create": method("layer-create", "layer_create",
                           "Insert and select a uniquely named layer. Inside a foreground group, pass its reference_uuid.",
                           CANVAS | {"name": NAME, "layer_type": LAYER_TYPE | {"default": "paint"},
                                     "placement": LAYER_PLACEMENT | {"default": "above"},
                                     "reference_layer": NAME, "above_layer": NAME, "reference_uuid": LAYER_UUID,
                                     "opacity": UNIT | {"default": 1}, "blend_mode": NAME | {"default": "normal"},
                                     "visible": TRUE, "alpha_locked": FALSE, "inherit_alpha": FALSE}, ("name",)),
    "layer.select": method("layer-select", "layer_select", "Select a layer." + LAYER_TARGET_HELP, LAYER_TARGET),
    "layer.update": method("layer-update", "layer_update",
                           "Update layer properties in one undo step." + LAYER_TARGET_HELP,
                           LAYER_TARGET | {"new_name": NAME, "opacity": UNIT, "blend_mode": NAME,
                                           "locked": BOOL, "visible": BOOL, "alpha_locked": BOOL, "inherit_alpha": BOOL}),
    "layer.reorder": method("layer-reorder", "layer_reorder",
                            "Move a layer. Relative moves need reference_layer or foreground reference_uuid." + LAYER_TARGET_HELP,
                            LAYER_TARGET | {"placement": REORDER_PLACEMENT, "reference_layer": NAME,
                                            "reference_uuid": LAYER_UUID}, ("placement",)),
    "layer.delete": method("layer-delete", "layer_delete",
                           "Delete a layer while retaining at least one paint layer." + LAYER_TARGET_HELP, LAYER_TARGET),
    "layer.import_image": method("layer-import", "layer_import_image",
                                 "Import an external image file as a new paint layer with optional placement, scaling and opacity.",
                                 CANVAS | {"path": PATH, "name": NAME, "placement": LAYER_PLACEMENT | {"default": "above"},
                                           "reference_layer": NAME, "above_layer": NAME,
                                           "opacity": UNIT | {"default": 1}, "blend_mode": NAME | {"default": "normal"},
                                           "visible": TRUE, "locked": FALSE, "alpha_locked": FALSE, "inherit_alpha": FALSE,
                                           "offset_x": INT | {"default": 0}, "offset_y": INT | {"default": 0},
                                           "width": POS, "height": POS, "fit_canvas": FALSE}, ("path",)),
    "layer.duplicate": method("layer-duplicate", "layer_duplicate",
                              "Duplicate a layer right above itself in one undo step." + LAYER_TARGET_HELP,
                              LAYER_TARGET | {"new_name": NAME}),
    "layer.merge_down": method("layer-merge-down", "layer_merge_down",
                               "Merge into the paint layer directly below in one undo step." + LAYER_TARGET_HELP +
                               " With binding, also supply reference_uuid for the lower layer.",
                               LAYER_TARGET | {"reference_uuid": LAYER_UUID}),
    "history.undo": method("undo", "undo", "Undo up to the requested number of commands. With binding, undo one step per call.",
                           CANVAS | {"steps": POS | {"default": 1}}),
    "history.redo": method("redo", "redo", "Redo up to the requested number of commands. With binding, redo one step per call.",
                           CANVAS | {"steps": POS | {"default": 1}}),
    "input.stroke": method("stroke", "stroke",
                           "Draw a pressure stroke. Foreground needs binding + target_uuid. Optional feedback measures actual paint and visible changes with engine_stroke." + PART_HELP,
                           CANVAS | PAINT_BRUSH | DEEP_BRUSH
                           | {"points": POINTS, "dynamics": DYNAMICS, "coord_space": choice("canvas", "document") | {"default": "canvas"},
                              "dispatch_mode": choice("gui_tablet", "engine_stroke"), "target_uuid": LAYER_UUID,
                              "feedback": FALSE, "part": PART,
                              "pointer_type": choice("pen", "eraser") | {"default": "pen"},
                              "color": RGBA, "target_layer": NAME, "target_node": NAME,
                              "expected_run_id": {"type": "string", "pattern": "^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$"},
                              "expected_document_generation": INDEX,
                              "expected_layer_uuid": LAYER_UUID,
                              "smooth": FALSE,
                              "taper_start": NUMBER | {"minimum": 0, "maximum": 0.49, "default": 0},
                              "taper_end": NUMBER | {"minimum": 0, "maximum": 0.49, "default": 0}}, ("points",)),
    "pixel.palette": method("pixel-palette", "pixel_palette", "Get the palette, add a color, set an index and color, or remove an unused index. Indexed recoloring is one undo step.",
                            CANVAS | {"action": choice("get", "add", "set_slot", "remove_slot"), "color": RGB,
                                      "index": INDEX, "sync_canvas": BOOL}, ("action",)),
    "pixel.stroke": method("pixel-stroke", "pixel_stroke", "Draw a discrete path in logical grid cells.",
                           CANVAS | PIXEL_COLOR | TIP | {"points": array(GRID_POINT, 1), "pixel_perfect": FALSE}, ("points",)),
    "pixel.line": method("pixel-line", "pixel_line", "Draw an integer line between logical grid coordinates.",
                         CANVAS | PIXEL_COLOR | TIP | {k: INT for k in ("from_gx", "from_gy", "to_gx", "to_gy")},
                         ("from_gx", "from_gy", "to_gx", "to_gy")),
    "pixel.rect": method("pixel-rect", "pixel_rect", "Draw a filled or outlined logical rectangle.",
                         CANVAS | PIXEL_COLOR | GRID_RECT["properties"] | {"filled": FALSE, "stroke_width": POS | {"maximum": 64, "default": 1}},
                         GRID_RECT["required"]),
    "pixel.fill": method("pixel-fill", "pixel_fill", "Fill connected or all matching cells using a layer or merged sample.",
                         CANVAS | PIXEL_COLOR | GRID_POINT["properties"] | {"contiguous": TRUE, "sample_merged": FALSE}, ("gx", "gy")),
}

_GUARDED = ("selection.alpha", "selection.rectangle", "selection.polygon", "selection.clear", "layer.fill",
            "layer.create", "layer.update", "canvas.study")
for _name in _GUARDED:
    for _key in ("expected_run_id", "expected_document_generation", "expected_layer_uuid"):
        if _key != "expected_layer_uuid" or _name in ("selection.alpha", "layer.update", "layer.fill"):
            METHODS[_name].schema["properties"][_key] = METHODS["input.stroke"].schema["properties"][_key]

for _name in ("document.info", "canvas.observe", "layer.list", "layer.create", "history.undo", "history.redo",
              "selection.info", "selection.rectangle", "selection.polygon", "selection.feather", "selection.invert", "selection.clear",
              "brush.get", "brush.list_presets", "brush.preview", "input.stroke", "color.sample", "document.save", "document.export"):
    METHODS[_name].schema["properties"]["binding"] = BINDING

LAUNCH = method("launch", "launch",
                "Start or attach to an isolated Krita session. Keep its session_id for subsequent calls.",
                {"exe": PATH, "profile": PATH, "show_preview": FALSE, "qpa_platform": NAME | {"default": "offscreen"},
                 "record_dir": PATH, "record_substrokes": TRUE,
                 "startup_timeout": NUMBER | {"exclusiveMinimum": 0, "default": DEFAULT_STARTUP_TIMEOUT},
                 "allow_create": BOOL, "preview_mode": PREVIEW_MODE | {"default": "normal"},
                 "project_root": PATH, "project_name": PROJECT_NAME})

POSITIVE = NUMBER | {"exclusiveMinimum": 0}
SECONDS = NUMBER | {"minimum": 0}
VIDEO_OPTIONS = {
    "timing_mode": choice("adaptive", "fixed_rate") | {"default": "adaptive"},
    "fps": {"type": "integer", "minimum": 24, "maximum": 120, "default": 60},
    "target_duration_s": POSITIVE | {"description": "Adaptive goal. Defaults to all planned .artlab steps or 45 s for recording bundles."},
    "min_duration_s": POSITIVE, "max_duration_s": POSITIVE,
    "strokes_per_second": POSITIVE | {"default": 20.0}, "frames_per_stroke": NUMBER | {"minimum": 1},
    "path_pixels_per_second": POSITIVE, "show_cursor": TRUE,
    "framing": choice("studio", "tight") | {"description": "Defaults to tight for .artlab, studio for recording bundles."},
    "view_scale": {"type": "integer", "minimum": 1, "maximum": 16},
    "codec_profile": choice("universal", "archival_rgb") | {"default": "universal"},
    "phase_pause_s": SECONDS | {"default": 0.25}, "intro_hold_s": SECONDS | {"default": 0.15},
    "outro_hold_s": SECONDS | {"default": 2.0}, "verify": TRUE,
}
VIDEO = Method("video-export", "krita_video_export",
               "Encode a recording directory or sealed .artlab file to MP4. History only: inclusive steps, "
               "approximate path reveal (substrokes), auto or offscreen native renderer. Use a new output for history.",
               obj({"recording_dir": PATH | {"description": "Recording directory or sealed .artlab file."},
                    "output_path": PATH} | VIDEO_OPTIONS |
                   {"from_step": INDEX, "to_step": INDEX, "substrokes": TRUE, "renderer": choice("auto", "native")},
                   ("recording_dir", "output_path")))
REPLAY = Method("session-replay", "krita_session_replay", "Replay historical drawing calls in a private offscreen instance.",
                obj({"source_path": PATH, "recording_dir": PATH, "reference_image": PATH, "output_path": PATH,
                     "exe": PATH, "source_session_id": SESSION["session_id"], "substrokes": TRUE} | VIDEO_OPTIONS,
                    ("source_path", "recording_dir")))

# A batch targets one layer. The client owns routing, dispatch and feedback.
_STROKE_FIELDS = {k: v for k, v in METHODS["input.stroke"].schema["properties"].items()
                  if k not in {"session_id", "binding", "target_layer", "target_node", "target_uuid",
                               "return_canvas", "dispatch_mode", "expected_run_id", "expected_document_generation",
                               "expected_layer_uuid"}}
_STROKE_FIELDS["bezier"] = FALSE | {"description": "Canvas cubic: start, then control/control/end triples. Sensors on anchors only. No smooth."}
STROKE_BATCH = method("stroke-batch", "stroke_batch",
    "Draw on target_layer or binding + target_uuid. Review with study, auto_review or focus_id. "
    "Interrupted batches can leave marks. Per-stroke part overrides the batch default." + PART_HELP,
    {"binding": BINDING, "target_layer": NAME, "target_uuid": LAYER_UUID, "part": PART,
     "strokes": array(obj(_STROKE_FIELDS, ("points",)), 1) | {"maxItems": 128},
     "study": obj(STUDY_FIELDS), "auto_review": FALSE, "focus_id": FG_ID, "summary_only": FALSE}, ("strokes",))

_OPERATION = obj({
    "color": RGB, "part": PART,
    "op": choice("create", "update", "paint", "fill", "alpha", "rectangle", "polygon", "clear", "review"),
    "name": NAME, "visible": BOOL, "opacity": UNIT, "blend_mode": NAME,
    "target_layer": NAME, "target_uuid": LAYER_UUID, "created": NAME,
    "strokes": STROKE_BATCH.schema["properties"]["strokes"],
    "rect": RECT, **LASSO,
    "study": obj(STUDY_FIELDS),
} | SELECTION_OPTIONS, ("op",))
PAINT_SEQUENCE = method("paint-sequence", "paint_sequence",
    "Run up to 128 edits per binding or session_id. Target created (new name), target_uuid or offscreen target_layer. "
    "First review stops execution and discards the tail. Earlier edits persist on failure. Paint and fill accept part.",
    {"binding": BINDING, "operations": array(_OPERATION, 1) | {"maxItems": 129},
     "allow_selection_change": FALSE, "out_image": PATH}, ("operations",))

BRANCH_IDS = tuple("ABCDEF")
HISTORY_BRANCH = Method("history-branch", "krita_history_branch",
    "Create forks from .artlab path + history_step + new directory (default). For other actions path is the "
    "fork directory. List candidates, register a saved kra for candidate A-F with optional sealed history, "
    "compare saved candidates (first is baseline, default start and all), or select a candidate with the "
    "returned review_id to publish a new layered master. Never switches an open document.",
    obj({"action": choice("create", "list", "register", "compare", "select"),
         "path": PATH, "history_step": INDEX, "directory": PATH, "variants": POS | {"maximum": 6},
         "history_allow_incomplete": FALSE, "exe": PATH, "candidate": choice(*BRANCH_IDS),
         "kra": PATH, "history": PATH, "note": NAME | {"maxLength": 400},
         "candidates": array(choice("start", *BRANCH_IDS), 2) | {"maxItems": 7},
         "crop_rect": RECT, "columns": POS | {"maximum": 7}, "differences": FALSE,
         "max_side": POS | {"minimum": 32, "maximum": 1024}, "review_id": NAME | {"maxLength": 96}},
        ("path",)))

HISTORY_INSPECT = Method("history-inspect", "krita_history_inspect",
    "List .artlab steps, filter by exact part or mark_id, render history_step privately or sample pressure at stroke_step. "
    "Use versions=true to list v7 sessions and saved KRA hashes, or stroke_step for a stored brush recipe. "
    "Incomplete v7 supports committed steps only.",
    obj({"path": PATH, "from_step": INDEX, "limit": POS | {"maximum": 100}, "method": NAME,
         "history_step": INDEX, "compare_to": INDEX, "max_side": POS | {"minimum": 32, "maximum": 2048},
         "crop_rect": RECT, "stroke_step": INDEX, "part": PART, "mark_id": FG_ID,
         "history_allow_incomplete": FALSE, "versions": FALSE, "exe": PATH}, ("path",)))

CALL_LOG = Method("call-log", "krita_call_log",
    "Log one MCP canvas. Start mode=full to keep separate PNGs, proofs and explicit notes. Read JSONL by path.",
    obj({"action": choice("start", "status", "stop", "read", "note"), "binding": BINDING, **SESSION,
         "mode": choice("basic", "full"), "text": NAME | {"maxLength": 800},
         "kind": choice("decision", "feedback", "revision", "review"), "call": POS,
         "path": PATH, "from_call": INDEX, "limit": POS | {"maximum": 100}, "filter_tool": NAME,
         "history_step": INDEX}, ("action",)))

REVIEW_PANELS = ("reference", "current", "previous", "difference", "edges", "heatmap",
                 "reference_squint", "current_squint", "previous_squint")

REVIEW = method("review", "review_canvas",
    "Compare a same-size PNG/JPEG with a live canvas or current_path. Add previous_path or live compare_to. "
    "Each live layer_views entry requires layers or temporary overrides. impact shows the difference from current. "
    "MCP defaults to visual. Choose analysis for metrics with PNG, summary for data only. sections measure edge positions along canvas lines.",
    {"binding": BINDING, "reference_path": PATH, "current_path": PATH, "previous_path": PATH,
     "compare_to": FG_ID, "crop_rect": RECT, "summary_only": FALSE, "out_image": PATH,
     "sections": array(obj({"start": VERTEX, "end": VERTEX,
                             "channel": choice("luma", "alpha", "red", "green", "blue"),
                             "levels": array(POS | {"maximum": 254}, 1) | {"maxItems": 4}},
                            ("start", "end")), 1) | {"maxItems": 8},
     "layer_views": array(obj(LAYER_VIEW | {"mode": choice("color", "alpha", "impact")}), 1) | {"maxItems": 4},
     "panels": array(choice(*REVIEW_PANELS), 1) | {"maxItems": 6},
     "max_side": POS | {"minimum": 32, "maximum": 2048, "default": 512}}, ("reference_path",))

TOOLS = {spec.tool: spec for spec in (LAUNCH, *METHODS.values(), STROKE_BATCH, PAINT_SEQUENCE,
                                    VIDEO, REPLAY, HISTORY_INSPECT, HISTORY_BRANCH, REVIEW, CALL_LOG)}
RPC_BY_TOOL = {spec.tool: name for name, spec in METHODS.items()}

# These options belong to the client. The native validators accept only METHODS.
for _name in _GUARDED:
    _spec = METHODS[_name]
    _fields = {k: v for k, v in _spec.schema["properties"].items() if not k.startswith("expected_")}
    TOOLS[_spec.tool] = replace(_spec, schema=obj(_fields, _spec.schema["required"]))

_fg = TOOLS["krita_foreground"]
_fields = _fg.schema["properties"].copy()
_fields.pop("owner_id")
_fields["action"] = choice(*_fields["action"]["enum"], "start")
TOOLS[_fg.tool] = replace(_fg, schema=obj(_fields, ("action",)),
                          description="Use start to launch the GUI if absent. " + _fg.description)

for _tool in ("krita_study_canvas", "krita_observe_canvas"):
    _spec = TOOLS[_tool]
    _extra = {"out_image": PATH}
    _help = " out_image writes a new PNG."
    if _tool == "krita_study_canvas":
        _extra["summary_only"] = FALSE
        _help += " Use summary for IDs or changes without PNG."
    TOOLS[_tool] = replace(_spec, schema=obj(_spec.schema["properties"] | _extra, _spec.schema["required"]),
                           description=_spec.description + _help)

_preview = TOOLS["krita_brush_preview"]
_variants = PAINT_BRUSH | DEEP_BRUSH | {"color": RGBA, "eraser": BOOL, "dynamics": DYNAMICS}
TOOLS[_preview.tool] = replace(_preview,
    description=_preview.description + " Bezier and variants require a proof.",
    schema=obj(_preview.schema["properties"] | {"bezier": FALSE, "variants": array(obj(_variants), 1) | {"maxItems": 3}}))

# Client options only. MCP defaults to compact feedback, CLI and library
# callers keep full reports unless they explicitly request a smaller result.
VIEW_TOOLS = ("krita_review_canvas", "krita_study_canvas", STROKE_BATCH.tool, PAINT_SEQUENCE.tool)
LAYER_EDITS = tuple("krita_layer_" + key for key in
                    ("create", "import_image", "duplicate", "update", "reorder", "delete", "merge_down"))
for _names, _options in (
    (VIEW_TOOLS, {"response_mode": choice("visual", "analysis", "summary")}),
    (LAYER_EDITS, {"include_layers": BOOL}),
):
    for _tool in _names:
        _spec = TOOLS[_tool]
        TOOLS[_tool] = replace(_spec, schema=obj(_spec.schema["properties"] | _options, _spec.schema["required"]))
