"""Public entry points over the shared painting operations."""

from dataclasses import replace

from .models import BOOL, PIXEL_CONFIG, TOOLS, Method, obj


# Existing commands stay available to scripts. CLI-only file operations are
# registered by the command parser, outside the painting RPC inventory.
CLI_TOOLS = dict(TOOLS)

# These options describe only the MCP response. They must not enter a
# recording, local RPC, CLI command, or the schema for a paint operation.
DETAIL_VIEWS = ("krita_layer_contribution", "krita_review_canvas")
FEEDBACK_DETAILS = Method("", "krita_feedback_details",
    "Read original observation metadata by detail_id on this MCP connection. No canvas access or redraw.",
    obj({"detail_id": {"type": "string", "pattern": "^[a-f0-9]{32}$"}}, ("detail_id",)))


def _observation(spec):
    return replace(spec, description=spec.description + " Set include_details for unabridged metadata.",
                   schema=obj(spec.schema["properties"] | {"include_details": BOOL}, spec.schema["required"]))


MCP_TOOLS = {**TOOLS, FEEDBACK_DETAILS.tool: FEEDBACK_DETAILS,
             **{name: _observation(TOOLS[name]) for name in DETAIL_VIEWS}}


def _names(text):
    return frozenset("krita_" + name for name in text.split())


# Explicit opt-in prevents new client or native operations from silently
# appearing in the default MCP surface.
GROUPS = {
    "paint": _names("""
        launch foreground ping set_preview_visible set_project shutdown
        selection_info selection_clear selection_rectangle selection_polygon selection_alpha selection_feather selection_invert
        selection_preview selection_adjust selection_store layer_fill
        doc_create doc_open doc_save export doc_close doc_info
        observe_canvas study_canvas review_canvas canvas_histogram set_color sample_color list_presets get_brush set_brush
        focus_canvas layer_contribution feedback_details
        brush_save_preset brush_preview
        layer_list layer_blend_modes layer_filter layer_filter_preview layer_filter_mask layer_clip
        layer_transform layer_mask layer_create layer_select layer_update layer_reorder layer_delete
        layer_import_image layer_duplicate layer_merge_down
        undo redo stroke stroke_batch paint_sequence history_branch history_inspect call_log
    """),
    "pixel": _names("pixel_palette pixel_stroke pixel_line pixel_rect pixel_fill"),
    "recording": _names("record_start record_status record_stop inspect_process video_export session_replay"),
}
_BY_NAME = {name: group for group, names in GROUPS.items() for name in names}


def group_for(name):
    return _BY_NAME.get(name)


def _without_pixel(spec):
    """Narrow shared inputs without changing the native, CLI or full schemas."""
    props = spec.schema["properties"].copy()
    if spec.tool in ("krita_doc_create", "krita_doc_open"):
        for key in (*PIXEL_CONFIG, "grid_width", "grid_height", "palette"):
            props.pop(key, None)
        props["mode"] = props["mode"] | {"enum": ["paint"]}
        if spec.tool == "krita_doc_create":
            return replace(spec, description="Create a paint document with a width and height in pixels.",
                           schema=spec.schema | {"properties": props, "required": ["width", "height"]})
        description = ("Open KRA/PNG or restore an .artlab history_step into a new document without mode. "
                       "Use continue_history with a matching KRA to append to a sealed v7 .artlab. "
                       "Incomplete v7 supports committed steps only. Review the KRA manually on document.load_warning.")
    elif spec.tool == "krita_set_color":
        props.pop("palette_index")
        description = "Set the foreground, background, or both colors."
    elif spec.tool == "krita_sample_color":
        props.pop("gx")
        props.pop("gy")
        return replace(spec, description="Sample x/y. A layer source requires layer_name.",
                       schema=spec.schema | {"properties": props, "required": ["x", "y"]})
    else:
        props.pop("crop_grid_rect")
        description = "Read a canvas or layer subset as PNG. out_image writes a new file."
    return replace(spec, description=description, schema=spec.schema | {"properties": props})


def mcp_tools(profile="paint", extensions=()):
    """Return the tools and input contracts for one MCP server lifetime."""
    if profile not in ("paint", "full"):
        raise ValueError(f"Unknown MCP profile {profile!r}")
    enabled = {"paint", *extensions}
    unknown = enabled - GROUPS.keys()
    if unknown:
        raise ValueError(f"Unknown MCP extensions {sorted(unknown)}")
    if profile == "full":
        enabled.update(GROUPS)

    catalog = {name: spec for name, spec in MCP_TOOLS.items() if _BY_NAME.get(name) in enabled}
    if "pixel" not in enabled:
        for name in ("krita_doc_create", "krita_doc_open", "krita_set_color", "krita_sample_color",
                     "krita_observe_canvas"):
            catalog[name] = _without_pixel(catalog[name])
    if "recording" not in enabled:
        launch = catalog["krita_launch"]
        props = launch.schema["properties"].copy()
        props.pop("record_dir")
        props.pop("record_substrokes")
        catalog[launch.tool] = replace(launch, schema=launch.schema | {"properties": props})
    return catalog
