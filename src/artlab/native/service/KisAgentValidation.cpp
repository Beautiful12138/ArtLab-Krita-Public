// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentValidation.h"
#include "KisAgentWorkspace.h"
#include <QJsonDocument>
#include <QRegularExpression>
#include <QSet>
#include <cmath>

namespace KisAgent {
namespace {
const QJsonObject &contracts()
{
    static const QJsonObject schema = QJsonDocument::fromJson(
#include "KisAgentMethodSchemas.inc"
    ).object();
    return schema;
}

void check(bool condition, const QString &message)
{
    require(condition, -32602, message);
}

void field(const QJsonObject &schema, const QJsonValue &v, const QString &key)
{
    auto type = schema["type"].toString();
    if (schema["type"].isArray()) {
        const auto types = schema["type"].toArray();
        if (v.isNull() && types.contains("null")) return;
        type = types.first().toString();
    }
    const QString invalid = "Invalid " + key;
    if (schema.contains("enum")) check(schema["enum"].toArray().contains(v), invalid);
    if (type == "object") {
        check(v.isObject(), invalid);
        const auto obj = v.toObject();
        const auto props = schema["properties"].toObject();
        for (const auto &name : schema["required"].toArray())
            check(obj.contains(name.toString()), "Missing " + key + "." + name.toString());
        for (auto it = obj.begin(); it != obj.end(); ++it) {
            check(props.contains(it.key()), "Unknown field " + key + "." + it.key());
            field(props[it.key()].toObject(), it.value(), key + "." + it.key());
        }
    } else if (type == "array") {
        const auto items = v.toArray();
        check(v.isArray() && items.size() >= schema["minItems"].toInt(), invalid);
        if (schema.contains("maxItems")) check(items.size() <= schema["maxItems"].toInt(), invalid);
        for (const auto &item : items) field(schema["items"].toObject(), item, key);
    } else if (type == "boolean") {
        check(v.isBool(), invalid);
    } else if (type == "string") {
        const auto s = v.toString();
        check(v.isString() && s.size() >= schema["minLength"].toInt(), invalid);
        if (schema.contains("maxLength")) {
            const int limit = schema["maxLength"].toInt();
            if (key == "part") {
                // Use the same code point count and Unicode whitespace rules as the client.
                check(s.size() <= 2 * limit && s.toUcs4().size() <= limit && s.trimmed() == s, invalid);
            } else check(s.size() <= limit, invalid);
        }
        if (schema.contains("pattern")) {
            const QRegularExpression pattern(QRegularExpression::anchoredPattern(schema["pattern"].toString()));
            check(pattern.match(s).hasMatch(), invalid);
        }
    } else {
        const double n = v.toDouble();
        check(v.isDouble() && std::isfinite(n) && (type != "integer" || std::trunc(n) == n), invalid);
        if (schema.contains("minimum")) check(n >= schema["minimum"].toDouble(), invalid);
        if (schema.contains("maximum")) check(n <= schema["maximum"].toDouble(), invalid);
        if (schema.contains("exclusiveMinimum")) check(n > schema["exclusiveMinimum"].toDouble(), invalid);
    }
}

void validateFilter(const QJsonObject &p)
{
    const auto effect = p["effect"].toString();
    QSet<QString> allowed{"session_id", "binding", "name", "target_uuid", "return_canvas", "scope", "effect", "mix"};
    if (effect == "curves") {
        allowed.unite({"channel", "points"});
        const auto points = p["points"].toArray();
        check(!points.isEmpty(), "Curves require points");
        check(points.first().toObject()["x"].toDouble() == 0 && points.last().toObject()["x"].toDouble() == 1,
              "Curve x must run from 0 to 1");
        double previous = 0;
        for (int i = 1; i < points.size(); ++i) {
            const double x = points.at(i).toObject()["x"].toDouble();
            // KisCubicCurve serializes coordinates with six significant digits.
            check(x - previous >= 1e-5 - 1e-15, "Curve x steps must be at least 0.00001");
            previous = x;
        }
    } else if (effect == "levels") {
        allowed.unite({"channel", "input_black", "input_white", "gamma", "output_black", "output_white"});
        const double inBlack = p["input_black"].toDouble(), inWhite = p["input_white"].toDouble(1);
        const double outBlack = p["output_black"].toDouble(), outWhite = p["output_white"].toDouble(1);
        check(inBlack < inWhite && outBlack < outWhite, "Black points must be less than white points");
        check(inBlack != 0 || inWhite != 1 || outBlack != 0 || outWhite != 1 || p["gamma"].toDouble(1) != 1,
              "Adjust a levels endpoint or gamma");
    } else if (effect == "hsv") {
        allowed.unite({"hue", "saturation", "value"});
        check(p["hue"].toInt() || p["saturation"].toInt() || p["value"].toInt(), "Adjust hue, saturation or value");
    } else if (effect == "color_balance") {
        allowed.unite({"tone", "cyan_red", "magenta_green", "yellow_blue", "preserve_luminosity"});
        check(p.contains("tone"), "Color balance requires tone");
        check(p["cyan_red"].toInt() || p["magenta_green"].toInt() || p["yellow_blue"].toInt(),
              "Adjust at least one color balance axis");
    } else if (effect == "gaussian_blur" || effect == "unsharp") {
        allowed.insert("radius");
        if (effect == "unsharp") allowed.unite({"strength", "threshold", "lightness_only"});
        check(p.contains("radius"), "Supply radius in pixels");
    } else if (effect == "dodge" || effect == "burn") {
        allowed.unite({"tone", "exposure"});
        check(p.contains("tone") && p.contains("exposure"), "Supply tone and exposure");
    }
    for (auto it = p.begin(); it != p.end(); ++it)
        check(allowed.contains(it.key()), effect + " does not accept " + it.key());
}
}

bool knownMethod(const QString &method)
{
    return contracts()["methods"].toObject().contains(method);
}

void validate(const QString &method, const QJsonObject &p)
{
    const auto spec = contracts()["methods"].toObject().value(method).toObject();
    require(!spec.isEmpty(), -32601, "Unknown method: " + method);
    const auto fields = spec["fields"].toObject(), types = contracts()["types"].toObject();
    for (const auto &key : spec["required"].toArray()) check(p.contains(key.toString()), "Missing " + key.toString());
    for (auto it = p.begin(); it != p.end(); ++it) {
        check(fields.contains(it.key()), "Unexpected " + it.key());
        field(types[fields[it.key()].toString()].toObject(), it.value(), it.key());
    }
    auto paired = [&](const QString &x, const QString &y) {
        check(p.contains(x) == p.contains(y), "Supply both " + x + " and " + y);
        return p.contains(x);
    };
    if (p.contains("binding") || method == "foreground.control")
        check(!p.contains("session_id"), "Use binding instead of session_id");
    if (p.contains("continue_history")) {
        check((method == "document.open" || (method == "foreground.control" && p["action"] == "open")) &&
              p["path"].toString().endsWith(".kra", Qt::CaseInsensitive) &&
              p["continue_history"].toString().endsWith(".artlab", Qt::CaseInsensitive) &&
              !p.contains("mode") && !p.contains("pixel_scale") && !p.contains("indexed_palette") &&
              !p.contains("max_colors"), "continue_history requires a KRA and .artlab without pixel options");
    }
    if (method == "foreground.control") {
        const auto action = p["action"].toString();
        const bool recover = action == "reconnect" || action == "resume";
        const bool bind = action == "new" || action == "attach" || action == "open" || recover;
        const bool bound = action == "pause" || action == "status" || action == "detach" ||
                           action == "notes" || action == "note_done";
        check(p.contains("note_id") == (action == "note_done"), "Only note_done requires note_id");
        check(p.contains("binding") == bound && !(bound && p.contains("run_id")), "Invalid foreground binding");
        check((bind || (!p.contains("window_id") && !p.contains("owner_id"))) &&
              (action == "attach" || recover || !p.contains("view_id")),
              "Invalid foreground target");
        check(p.contains("path") == (action == "open") &&
              (action != "open" || p["path"].toString().endsWith(".kra", Qt::CaseInsensitive)),
              "Only foreground open requires a KRA path");
        check(p.contains("connection_id") == recover && (!recover || (p.contains("run_id") && p.contains("view_id"))),
              "Recovery requires run_id, view_id and the current connection_id");
        check(paired("width","height") == (action == "new") && (action == "new" || !p.contains("name")),
              "Only new requires canvas dimensions and accepts a name");
    }
    if (paired("expected_run_id", "expected_document_generation"))
        check(!p.contains("binding"), "Expected document fields are only for offscreen operations");
    if (p.contains("expected_layer_uuid"))
        check(p.contains("expected_run_id") && p.contains(method == "input.stroke" ? "target_layer" : "name"),
              "Expected layer UUID requires a guarded, named offscreen target");
    if (p.contains("dynamics")) {
        check(!p["dynamics"].toObject().isEmpty(), "Choose at least one dynamic channel");
        if (method == "input.stroke") check(p["dispatch_mode"] == "engine_stroke", "Dynamics requires engine_stroke");
    }
    if (method == "canvas.focus") {
        const bool setting = p["action"] == "set";
        check(p.contains("regions") == setting && p.contains("focus_id") != setting,
              "Set requires regions only. Look, rebase and clear require focus_id only");
    }
    if (method == "input.stroke") {
        check(!p["feedback"].toBool() || p["dispatch_mode"] == "engine_stroke", "Feedback requires engine_stroke");
        check(p.contains("target_uuid") == p.contains("binding"), "Foreground strokes require target_uuid");
        if (p.contains("binding"))
            check(!p.contains("target_layer") && !p.contains("target_node") && p["dispatch_mode"] == "engine_stroke",
                  "Foreground strokes use engine_stroke and target_uuid only");
    }
    if (method == "agent.set_project")
        check(p.contains("project_root") || p.contains("project_name"), "Supply project_root or project_name");
    if (method == "document.create") {
        const bool actual = paired("width","height"), grid = paired("grid_width","grid_height");
        const int scale = p["pixel_scale"].toInt(1);
        if (p["mode"] != "true_pixel") {
            check(actual && !grid && scale == 1 && !p.contains("max_colors") && !p.contains("palette") &&
                  !p.contains("indexed_palette"), "Paint documents require canvas dimensions and paint parameters");
        } else {
            check(actual || grid, "Supply canvas or grid dimensions");
            for (const QString key : {"width","height"}) {
                const qint64 pixels = p[key].toInt(), cells = p["grid_" + key].toInt();
                check(!actual || pixels % scale == 0, key + " must be divisible by pixel_scale");
                check(!grid || (cells * scale <= INT_MAX && (!actual || cells * scale == pixels)), "Inconsistent " + key);
            }
            const int alpha = parseColor(p["fill_color"].toString("transparent")).alpha();
            check(alpha == 0 || alpha == 255 || (!p["indexed_palette"].toBool(true) && !p["max_colors"].toInt()),
                  "Indexed or limited fills require binary alpha");
        }
    }
    if (method == "document.open" || method == "document.save" || method == "document.export") {
        const auto path = p["path"].toString().toLower();
        if (method == "document.save") {
            const bool project = p.contains("binding") && !p["copy_only"].toBool();
            check(!project || path.endsWith(".kra"), "Use export or copy_only for PNG");
            check(project || !p.contains("update_current"), "update_current requires a foreground project save");
        }
        if (method == "document.export" && path.endsWith(".kra"))
            check(!p.contains("layer_name") && !p.contains("layers") && !p.contains("crop_rect"), "KRA export requires the full document");
        if (method == "document.open" && path.endsWith(".artlab")) {
            check(p.contains("history_step"), "Opening .artlab requires history_step");
            check(!p.contains("mode") && !p.contains("pixel_scale") && !p.contains("max_colors") &&
                  !p.contains("indexed_palette"), "Pixel options are not supported for history restore");
        } else {
            check(!p.contains("history_step") && !p.contains("history_allow_incomplete"), "History options require a .artlab path");
            check(path.endsWith(".kra") || path.endsWith(".png"), "Expected a .kra or .png path");
        }
    }
    if (method == "canvas.observe" || method == "document.export")
        check(!p.contains("layers") || !p.contains("layer_name"), "Choose layer_name or layers");
    if (method == "canvas.observe")
        check(!p["crop_rect"].isObject() || !p["crop_grid_rect"].isObject(), "Choose one crop coordinate system");
    if (method == "canvas.study") {
        for (const auto &value : p["views"].toArray()) {
            const auto view = value.toObject();
            const bool focus = view["focus_changes"].toBool();
            if (view.contains("layers") || view.contains("overrides")) {
                check(!view.contains("layers") || !view.contains("overrides"), "Choose layers or overrides for each view");
                check(!p.contains("layer_name") && !focus && view["source"].toString("current") == "current",
                      "Layer views require a current view without layer_name or focus_changes");
                const bool overrides = view.contains("overrides");
                const auto items = view[overrides ? "overrides" : "layers"].toArray();
                QSet<QString> unique;
                for (const auto &item : items) {
                    if (overrides) {
                        const auto properties = item.toObject();
                        check(properties.contains("visible") || properties.contains("opacity") ||
                              properties.contains("blend_mode"), "Supply visible, opacity or blend_mode for each override");
                        unique.insert(properties["layer_name"].toString());
                    } else {
                        unique.insert(item.toString());
                    }
                }
                check(unique.size() == items.size(), "Choose distinct layers per view");
            }
            check(!focus || !view.contains("crop_rect"), "Choose crop_rect or focus_changes for each view");
            if (focus || view["source"].toString("current") != "current")
                check(p.contains("compare_to"), "Before, difference and focus_changes views require compare_to");
        }
    }
    if (method == "color.set") {
        check(p.contains("foreground") || p.contains("background") || p.contains("palette_index"), "Supply a color");
        check(!p.contains("foreground") || !p.contains("palette_index"), "Choose foreground or palette_index");
    }
    if (method == "color.sample") {
        check(paired("x","y") != paired("gx","gy"), "Choose one coordinate pair");
        check((p["source"] == "layer") == p.contains("layer_name"), "Supply layer_name for source layer");
    }
    const bool bound = p.contains("binding");
    if (bound && method == "brush.preview")
        check(!p.contains("output_path"), "Foreground brush previews do not accept output_path");
    if (method == "selection.polygon" || method == "selection.preview" || method == "layer.fill") {
        if (!p.contains("points")) {
            for (auto key : {"curve", "snap_radius", "antialias", "feather", "mode"})
                check(!p.contains(key), "Lasso options require points");
        }
        if (p["curve"] == "bezier")
            check(p["points"].toArray().size() % 3 == 1, "Bezier needs a start and control/control/end triples");
        check(!p.contains("snap_radius") || p["curve"] == "magnetic", "snap_radius is magnetic only");
        if (method == "layer.fill") check(p["opacity"].toDouble(1) > 0, "Fill opacity must be positive");
    }
    if (method == "selection.store") check(!p["mask_name"].toString().trimmed().isEmpty(), "Empty mask name");
    if (method == "selection.store" || method == "layer.fill" ||
        method == "selection.alpha" || method == "layer.select" || method == "layer.update" || method == "layer.reorder" ||
        method == "layer.delete" || method == "layer.duplicate" || method == "layer.merge_down" ||
        method == "layer.mask" || method == "layer.clip" || method == "layer.transform" ||
        method == "layer.filter" || method == "layer.filter_mask" || method == "layer.filter_preview") {
        check(p.contains("target_uuid") == bound && p.contains("name") != bound,
              "Use target_uuid in foreground and name offscreen");
    }
    if (method == "layer.clip")
        check(p["group_name"] != p["new_name"], "Choose distinct group and layer names");
    if (method == "layer.filter" || method == "layer.filter_preview") validateFilter(p);
    if (method == "layer.filter_mask") {
        const auto action = p["action"].toString();
        const bool create = action == "create";
        check(p.contains("mask_name") == create && p.contains("mask_uuid") != create,
              "Provide mask_name for creation, mask_uuid for other actions");
        check(p.contains("scope") == create && p.contains("visible") == (action == "visibility"),
              "Supply scope only on create and visible only on visibility");
        auto filtered = p;
        for (auto key : {"action", "mask_name", "mask_uuid", "visible"}) filtered.remove(key);
        if (create || action == "update") {
            check(filtered.contains("effect"), "Supply a filter effect");
            validateFilter(filtered);
        } else {
            for (auto key : {"session_id", "binding", "target_uuid", "name", "return_canvas"}) filtered.remove(key);
            check(filtered.isEmpty(), "Unexpected filter parameters");
        }
    }
    if (method == "layer.transform") {
        if (p.contains("mesh") || p.contains("pushes") || p.contains("new_name") ||
            p.contains("group_name") || p.contains("source_uuid") || p.contains("previous_uuid")) {
            check(p["scope"] == "layer" && p.contains("new_name") &&
                  (p.contains("source_uuid") == p.contains("previous_uuid")) &&
                  (p.contains("source_uuid") != p.contains("group_name")) &&
                  (p.contains("mesh") != p.contains("pushes")), "Invalid warp target or displacement");
            check(p["group_name"] != p["new_name"] && !p.contains("corners") && !p.contains("interpolation") &&
                  !p.contains("dx") && !p.contains("dy") && !p.contains("scale_x") && !p.contains("scale_y") &&
                  !p.contains("angle") && !p.contains("pivot"), "Invalid warp names or parameters");
        } else if (p.contains("corners")) {
            check(!p.contains("dx") && !p.contains("dy") && !p.contains("scale_x") && !p.contains("scale_y") &&
                  !p.contains("angle") && !p.contains("pivot"), "Corners exclude affine parameters");
        } else {
            const double sx = p["scale_x"].toDouble(1), sy = p["scale_y"].toDouble(1);
            check(sx != 0 && sy != 0, "Scale factors must be nonzero");
            check(sx != 1 || sy != 1 || p["dx"].toDouble() != 0 || p["dy"].toDouble() != 0 || p["angle"].toDouble() != 0,
                  "Supply a translation, scale, angle or corners");
        }
    }
    if (method == "layer.mask") {
        const bool create = p["action"] == "create";
        check(p.contains("mask_name") == create && p.contains("mask_uuid") != create,
              "Create needs mask_name. Other mask actions need mask_uuid");
        if (p["action"] == "paint") {
            check(p.contains("points") && p.contains("size") && p.contains("value"), "Mask painting needs points, size and value");
        } else {
            for (const auto key : {"points", "size", "value", "smooth", "taper_start", "taper_end", "preset_name", "opacity", "flow"})
                check(!p.contains(key), "Brush options require paint");
        }
        if (p["action"] == "observe") check(!p["return_canvas"].toBool(), "Observe returns the mask directly");
        else check(!p.contains("crop_rect") && !p.contains("max_side"), "Crop options require observe");
    }
    if (method == "layer.merge_down")
        check(p.contains("reference_uuid") == bound, "Foreground merge requires the lower layer UUID");
    if (bound && method.startsWith("history."))
        check(p["steps"].toInt(1) == 1, "Foreground history accepts one step per request");
    if (method == "layer.create" || method == "layer.import_image" || method == "layer.reorder") {
        check(bound ? !p.contains("reference_layer") && !p.contains("above_layer") : !p.contains("reference_uuid"),
              "Use reference_uuid in foreground and reference_layer offscreen");
        const bool reference = p.contains(bound ? "reference_uuid" : "reference_layer");
        check(!p.contains("above_layer") || (!p.contains("reference_layer") && p["placement"].toString("above") == "above"),
              "above_layer requires above placement and excludes reference_layer");
        const auto placement = p["placement"].toString("above");
        if (method == "layer.reorder")
            check((placement == "above" || placement == "below" || placement == "inside") == reference,
                  "Supply a reference for relative placement only");
        else {
            check(placement != "inside" || reference, "Inside placement requires a reference");
            check((placement != "top" && placement != "bottom") || !reference, "Top or bottom takes no reference");
        }
    }
    if (method == "pixel.palette") {
        const auto action = p["action"].toString();
        check((action == "set_slot" || action == "add") == p.contains("color"), "Invalid color for palette action");
        check((action == "set_slot" || action == "remove_slot") == p.contains("index"), "Invalid index for palette action");
        check(action == "set_slot" || !p.contains("sync_canvas"), "sync_canvas applies to set_slot");
    } else if (method.startsWith("pixel.")) {
        check(int(p.contains("color")) + int(p.contains("palette_index")) + int(p["eraser"].toBool()) <= 1,
              "Choose one of color, palette_index and eraser");
    }
    if (method == "input.stroke") check(!p.contains("target_layer") || !p.contains("target_node"), "Choose one target layer");
}
}
