// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentWorkspace.h"
#include "KisAgentBrushProof.h"
#include "KisResourceServerProvider.h"
#include "KisStorageModel.h"
#include "KisResourceStorage.h"
#include "KisBrushModel.h"
#include "KisGlobalResourcesInterface.h"
#include <QScopeGuard>
#include <QtMath>
#include <cmath>
#include "KisView.h"
#include "KisViewManager.h"
#include "KoCompositeOpRegistry.h"
#include "kis_canvas_resource_provider.h"
#include "kis_image.h"
#include "kis_node.h"
#include "kis_paint_device.h"
#include "kis_paintop_box.h"
#include "kis_paintop_settings.h"
#include "kis_undo_adapter.h"

namespace KisAgent {
QColor parseColor(const QString &text)
{
    if (text == "transparent") return Qt::transparent;
    QColor color(text.left(7));
    require(color.isValid(), -32602, "Invalid RGB color");
    if (text.size() == 9) color.setAlpha(text.right(2).toInt(nullptr,16));
    return color;
}

QString hexColor(const QColor &c) { return c.name(QColor::HexRgb).toUpper(); }

bool validBlend(const QString &id, const KoColorSpace *cs)
{
    const auto &r = KoCompositeOpRegistry::instance();
    const auto op = r.getKoID(id);
    return !op.id().isEmpty() && r.colorSpaceHasCompositeOp(cs,op);
}

QString presetDisplayName(KisPaintOpPresetSP preset)
{
    if (preset && preset->settings() && preset->settings()->hasProperty(PresetNameProperty))
        return preset->settings()->getString(PresetNameProperty);
    return preset ? preset->name() : QString();
}

QJsonObject presets(const QJsonObject &p)
{
    auto *model = KisResourceServerProvider::instance()->paintOpPresetServer()->resourceModel();
    const auto query = p["query"].toString();
    const auto normalizedQuery = QString(query).replace('_',' ');
    QJsonArray list;
    int matches = 0;
    for (int row = 0; row < model->rowCount(); ++row) {
        const auto index = model->index(row,0);
        const auto preset = model->resourceForIndex(index).dynamicCast<KisPaintOpPreset>();
        if (!preset || !preset->valid() || (p.contains("paintop_id") && p["paintop_id"] != preset->paintOp().id())) continue;
        const auto name = presetDisplayName(preset);
        if (!name.contains(query,Qt::CaseInsensitive) && !preset->name().contains(query,Qt::CaseInsensitive) &&
            !QString(name).replace('_',' ').contains(normalizedQuery,Qt::CaseInsensitive)) continue;
        ++matches;
        if (list.size() < p["limit"].toInt(200)) {
            auto saved = preset;
            if (preset->isDirty()) {
                const int id = index.data(Qt::UserRole + KisAbstractResourceModel::StorageId).toInt();
                auto storage = KisStorageModel::instance()->storageForId(id);
                if (storage) {
                    auto original = storage->resource(preset->resourceType().first + "/" + preset->filename()).dynamicCast<KisPaintOpPreset>();
                    if (original && original->valid()) saved = original;
                }
            }
            list.append(QJsonObject{{"name",name},{"paintop_id",preset->paintOp().id()},
                                     {"default_size",saved->settings()->paintOpSize()}});
        }
    }
    return {{"presets",list},{"total_matching",matches}};
}

namespace {
bool hasTipFields(const QJsonObject &p)
{
    return p.contains("tip_shape") || p.contains("softness") || p.contains("ratio") ||
           p.contains("spacing") || p.contains("auto_spacing") || p.contains("angle");
}

double scatter(KisPaintOpSettingsSP s, const QString &axis)
{
    return s->getBool("PressureScatter") && s->getBool("Scattering/Axis" + axis, true) ? s->getDouble("ScatterValue") : 0.0;
}

bool pressureSensor(KisPaintOpSettingsSP s, const QString &option)
{
    const QString sensor = s->getString(option + "Sensor");
    return sensor.isEmpty() || sensor.contains("pressure");
}

void configureDeep(KisPaintOpPresetSP preset, KisPaintOpSettingsSP s, const QJsonObject &p)
{
    using namespace KisBrushModel;
    const bool marker = preset->paintOp().id() == "roundmarker";
    if (hasTipFields(p) || (marker && (p.contains("scatter_x") || p.contains("scatter_y") ||
                                       p.contains("pressure_opacity") || p.contains("follow_drawing_angle")))) {
        std::optional<BrushData> data;
        if (marker && !s->hasProperty("brush_definition")) {
            data.emplace();
            data->autoBrush.generator.diameter = s->paintOpSize();
            data->common.spacing = s->getDouble("spacing",.02);
            data->common.useAutoSpacing = s->getBool("useAutoSpacing");
            data->common.autoSpacingCoeff = s->getDouble("autoSpacingCoeff",1);
        } else {
            data = BrushData::read(s.data(), KisGlobalResourcesInterface::instance());
        }
        require(data.has_value(), -32602, "Preset has no configurable brush tip");
        auto &tip = data->autoBrush.generator;
        if (data->type != Auto && (p.contains("tip_shape") || p.contains("softness") || p.contains("ratio"))) {
            tip.diameter = effectiveSizeForBrush(*data);
            data->type = Auto;
        }
        if (p.contains("tip_shape")) tip.shape = p["tip_shape"] == "square" ? KisBrushModel::Rectangle : KisBrushModel::Circle;
        if (p.contains("softness")) {
            if (tip.type == Soft) tip.type = Default;
            tip.horizontalFade = tip.verticalFade = 1.0 - p["softness"].toDouble();
        }
        if (p.contains("ratio")) tip.ratio = p["ratio"].toDouble();
        auto &common = data->common;
        if (p.contains("spacing")) {
            common.spacing = p["spacing"].toDouble();
            common.useAutoSpacing = p["auto_spacing"].toBool();
            if (common.useAutoSpacing) common.autoSpacingCoeff = common.spacing;
        } else if (p.contains("auto_spacing")) common.useAutoSpacing = p["auto_spacing"].toBool();
        if (p.contains("angle")) common.angle = qDegreesToRadians(std::fmod(p["angle"].toDouble(),360.0));
        data->write(s.data());
        if (marker) s->setProperty("Agent/UseStructuredTip",true);
    }
    if (p.contains("follow_drawing_angle")) {
        const bool enable = p["follow_drawing_angle"].toBool();
        s->setProperty("PressureRotation",enable);
        s->setProperty("RotationUseCurve",enable);
        if (enable) {
            s->setProperty("RotationValue",1.0);
            s->setProperty("RotationUseSameCurve",true);
            s->setProperty("RotationSensor",QStringLiteral("<!DOCTYPE params>\n<params id=\"drawingangle\" fanCornersEnabled=\"0\" fanCornersStep=\"30\" angleOffset=\"0\" lockedAngleMode=\"0\"/>"));
        }
    }
    for (const QString option : {"Size","Opacity"}) {
        const QString key = "pressure_" + option.toLower();
        if (!p.contains(key)) continue;
        const bool enable = p[key].toBool();
        if (enable || option == "Size") s->setProperty("Pressure" + option,enable);
        s->setProperty(option + "UseCurve",enable);
        if (enable && !s->getString(option + "Sensor").contains("pressure"))
            s->setProperty(option + "Sensor",QStringLiteral("<!DOCTYPE params>\n<params id=\"pressure\"/>"));
    }
    if (p.contains("smudge_mode") || p.contains("smudge_length") || p.contains("color_rate")) {
        require(preset->paintOp().id() == "colorsmudge", -32602, "Smudge parameters require a colorsmudge preset");
        if (p.contains("smudge_mode")) s->setProperty("SmudgeRateMode",p["smudge_mode"] == "dulling" ? 1 : 0);
        if (p.contains("smudge_length")) {
            s->setProperty("PressureSmudgeRate",true);
            s->setProperty("SmudgeRateValue",p["smudge_length"].toDouble());
            s->setProperty("SmudgeRateUseCurve",false);
        }
        if (p.contains("color_rate")) {
            const double rate = p["color_rate"].toDouble();
            s->setProperty("PressureColorRate",rate > 0);
            s->setProperty("ColorRateValue",rate);
            s->setProperty("ColorRateUseCurve",false);
        }
    }
    if (p.contains("scatter_x") || p.contains("scatter_y")) {
        const double x = p["scatter_x"].toDouble(scatter(s,"X")), y = p["scatter_y"].toDouble(scatter(s,"Y"));
        s->setProperty("PressureScatter",qMax(x,y) > 0);
        s->setProperty("ScatterValue",qMax(x,y));
        s->setProperty("ScatterUseCurve",false);
        s->setProperty("Scattering/AxisX",x > 0);
        s->setProperty("Scattering/AxisY",y > 0);
    }
}

bool hasDeepFields(const QJsonObject &p)
{
    return hasTipFields(p) || p.contains("follow_drawing_angle") || p.contains("pressure_size") || p.contains("pressure_opacity") ||
           p.contains("smudge_mode") || p.contains("smudge_length") || p.contains("color_rate") ||
           p.contains("scatter_x") || p.contains("scatter_y");
}

QJsonObject controls(KisView *v)
{
    auto *r = v->resourceProvider();
    return {{"size",r->size()},{"opacity",r->opacity()},{"flow",r->flow()},
            {"blend_mode",r->currentCompositeOp()},{"eraser",r->eraserMode()}};
}

void setControls(KisCanvasResourceProvider *r, const QJsonObject &p)
{
    if (p.contains("eraser")) r->setEraserMode(p["eraser"].toBool());
    if (p.contains("blend_mode")) r->setCurrentCompositeOp(p["blend_mode"].toString());
    if (p.contains("size")) r->setSize(p["size"].toDouble());
    if (p.contains("opacity")) r->setOpacity(p["opacity"].toDouble());
    if (p.contains("flow")) r->setFlow(p["flow"].toDouble());
}
}

bool localPreset(KisPaintOpPresetSP preset)
{
    return preset->storageLocation().isEmpty() || QDir(preset->storageLocation()) == QDir(KisResourceLocator::instance()->resourceLocationBase());
}

KisPaintOpPresetSP findPreset(const QString &name)
{
    auto *server = KisResourceServerProvider::instance()->paintOpPresetServer();
    const auto normalized = QString(name).replace('_',' ');
    const auto matches = server->resourceModel()->resourcesForName(normalized);
    KisPaintOpPresetSP localMatch;
    for (const auto &resource : matches) {
        auto preset = resource.dynamicCast<KisPaintOpPreset>();
        if (!preset || !preset->valid() || !localPreset(preset)) continue;
        if (presetDisplayName(preset) == name) return preset;
        if (!localMatch) localMatch = preset;
    }
    if (localMatch) return localMatch;
    auto preset = server->resource({}, {}, normalized);
    if (!preset) preset = server->resource({}, {}, name);
    if (!preset) preset = server->resource({},name,{});
    if (!preset) preset = server->resource({},name + ".kpp",{});
    return preset;
}

QJsonObject brushInfoFromPreset(KisPaintOpPresetSP preset)
{
    if (!preset) return {{"preset_name",QString()},{"paintop_id",QString()}};
    auto s = preset->settings();
    QJsonObject result{{"preset_name",presetDisplayName(preset)},{"paintop_id",preset->paintOp().id()},
        {"size",s->paintOpSize()},{"opacity",s->paintOpOpacity()},{"flow",s->paintOpFlow()},
        {"blend_mode",s->paintOpCompositeOp()},{"eraser",s->eraserMode()}};
    if (s->hasProperty("brush_definition")) {
        if (auto data = KisBrushModel::BrushData::read(s.data(), KisGlobalResourcesInterface::instance())) {
            const auto &common = data->common;
            result["spacing"] = common.useAutoSpacing ? common.autoSpacingCoeff : common.spacing;
            result["auto_spacing"] = common.useAutoSpacing;
            result["angle"] = std::fmod(qRadiansToDegrees(common.angle) + 360.0, 360.0);
            if (data->type == KisBrushModel::Auto) {
                const auto &tip = data->autoBrush.generator;
                result["tip_shape"] = tip.shape == KisBrushModel::Circle ? "circle" : "square";
                result["softness"] = 1.0 - (tip.horizontalFade+tip.verticalFade)/2.0;
                result["ratio"] = tip.ratio;
            }
        }
    }
    result["follow_drawing_angle"] = s->getBool("PressureRotation") && s->getBool("RotationUseCurve") && s->getString("RotationSensor").contains("drawingangle");
    result["pressure_size"] = s->getBool("PressureSize") && s->getBool("SizeUseCurve",true) && pressureSensor(s,"Size");
    result["pressure_opacity"] = s->getBool("OpacityUseCurve") && pressureSensor(s,"Opacity");
    result["scatter_x"] = scatter(s,"X");
    result["scatter_y"] = scatter(s,"Y");
    if (preset->paintOp().id() == "colorsmudge") {
        result["smudge_mode"] = s->getInt("SmudgeRateMode") == 1 ? "dulling" : "smearing";
        result["smudge_length"] = s->getBool("PressureSmudgeRate") ? s->getDouble("SmudgeRateValue",1) : 1.0;
        result["color_rate"] = s->getBool("PressureColorRate") ? s->getDouble("ColorRateValue",1) : 0.0;
    }
    return result;
}

QJsonObject brushInfo(KisView *v)
{
    auto result = brushInfoFromPreset(v->resourceProvider()->currentPreset());
    const auto live = controls(v);
    for (auto it = live.begin(); it != live.end(); ++it) result[it.key()] = it.value();
    return result;
}

BrushState captureBrush(KisView *v)
{
    auto preset = v->resourceProvider()->currentPreset();
    require(preset && preset->settings(), -32003, "No active brush preset");
    return {preset,preset->settings()->clone(),controls(v),preset->isDirty()};
}

void restoreBrush(KisMainWindow *window, const BrushState &state)
{
    auto *r = window->activeView()->resourceProvider();
    if (r->currentPreset() != state.preset) window->viewManager()->paintOpBox()->resourceSelected(state.preset);
    state.preset->setSettings(state.settings);
    setControls(r, state.controls);
    state.preset->setDirty(state.dirty);
}

void configurePreset(KisPaintOpPresetSP preset, const QJsonObject &p)
{
    auto s = preset->settings()->clone();
    configureDeep(preset, s, p);
    if (p.contains("size")) s->setPaintOpSize(p["size"].toDouble());
    // A detached settings clone has no update listener for the toolbar property proxy.
    if (p.contains("opacity")) s->setProperty("OpacityValue",p["opacity"].toDouble());
    if (p.contains("flow")) s->setProperty("FlowValue",p["flow"].toDouble());
    if (p.contains("blend_mode")) s->setProperty("CompositeOp",p["blend_mode"].toString());
    if (p.contains("eraser")) s->setProperty("EraserMode",p["eraser"].toBool());
    preset->setSettings(s);
    preset->setDirty(true);
}

void configureDynamics(KisPaintOpPresetSP preset, const QJsonObject &curves, double length)
{
    // Override only explicitly authored channels on this detached stroke
    // preset. Krita then samples each curve per dab in a single stroke.
    require(preset->paintOp().id() == "paintbrush", -32602, "Dynamics require a paintbrush preset");
    require(!curves.isEmpty() && length > 0 && length < INT_MAX, -32602,
            "Dynamics require a curve and a nonzero stroke path");
    auto settings = preset->settings()->clone();
    for (const QString option : {"Size", "Opacity", "Flow"}) {
        const auto values = curves[option.toLower()].toArray();
        if (values.isEmpty()) continue;
        QString curve;
        for (int i = 0; i < values.size(); ++i) {
            curve += QString::number(double(i) / (values.size() - 1)) + ',' +
                     QString::number(values[i].toDouble()) + ';';
        }
        const auto sensor = QStringLiteral("<params id=\"distance\" periodic=\"0\" length=\"%1\"><curve>%2</curve></params>")
                                .arg(qMax(1, qRound(length))).arg(curve);
        settings->setProperty("Pressure" + option, true);
        settings->setProperty(option + "UseCurve", true);
        settings->setProperty(option + "UseSameCurve", false);
        settings->setProperty(option + "Sensor", sensor);
    }
    preset->setSettings(settings);
}

void applyBrush(KisMainWindow *window, const QJsonObject &p)
{
    auto *v = window->activeView();
    auto *r = v->resourceProvider();
    require(!p.contains("blend_mode") || validBlend(p["blend_mode"].toString(),v->image()->colorSpace()), -32602, "Unknown brush blend mode");
    const auto previous = captureBrush(v);
    BrushState target;
    auto rollback = qScopeGuard([&] {
        if (target.preset) restoreBrush(window,target);
        restoreBrush(window,previous);
    });
    if (p.contains("preset_name")) {
        auto preset = findPreset(p["preset_name"].toString());
        require(preset && preset->valid(), -32003, "Brush preset unavailable: " + p["preset_name"].toString());
        window->viewManager()->paintOpBox()->resourceSelected(preset);
        const auto active = r->currentPreset();
        require(active && presetDisplayName(active) == presetDisplayName(preset), -32003, "Could not activate brush preset");
        if (active != previous.preset) target = captureBrush(v);
    }
    if (hasDeepFields(p)) {
        auto live = controls(v);
        auto preset = r->currentPreset();
        auto s = preset->settings()->clone();
        configureDeep(preset,s,p);
        preset->setSettings(s);
        preset->setDirty(true);
        for (auto it = p.begin(); it != p.end(); ++it) live[it.key()] = it.value();
        setControls(r,live);
    } else setControls(r,p);
    const auto effective = brushInfo(v);
    for (const QString key : {"size","opacity","flow"})
        require(!p.contains(key) || qAbs(effective[key].toDouble()-p[key].toDouble()) <= 0.011, -32003,
                "Preset did not accept brush " + key);
    for (const QString key : {"eraser","blend_mode"})
        require(!p.contains(key) || p[key] == effective[key], -32003, "Preset did not accept brush " + key);
    rollback.dismiss();
}

void Workspace::syncForeground()
{
    const auto state = pixelState();
    if (!state) return;
    const auto color = state->active >= 0 ? QColor::fromRgb(state->palette[state->active]) : state->unboundForeground;
    if (color.isValid()) view()->resourceProvider()->setFGColor(KoColor(color,view()->image()->colorSpace()));
}

QJsonObject Workspace::colors(const QString &method, const QJsonObject &p)
{
    auto *v = view();
    auto image = v->image();
    auto *r = v->resourceProvider();
    const auto state = pixelState();
    if (method == "color.sample") {
        qint64 x = p["x"].toInt(), y = p["y"].toInt();
        if (p.contains("gx")) {
            require(bool(state), -32602, "Grid coordinates require true_pixel");
            x = qint64(p["gx"].toInt())*state->scale;
            y = qint64(p["gy"].toInt())*state->scale;
        }
        require(x >= 0 && y >= 0 && x < image->width() && y < image->height(), -32602, "Sample outside canvas");
        flushCanvas();
        const auto source = p["source"].toString("merged");
        KisNodeSP node;
        if (source == "layer") node = namedLayer(image,p["layer_name"].toString());
        if (source == "active_layer") node = v->currentNode();
        auto device = source == "merged" ? image->projection() : node ? node->paintDevice() : KisPaintDeviceSP();
        require(bool(device), -32003, "Layer has no paint device");
        const int radius = p["radius"].toInt();
        require(!radius || !state, -32602, "Radius sampling requires paint mode");
        int count = 1;
        QColor c;
        if (!radius) device->pixel(x,y,&c);
        else {
            qint64 red = 0, green = 0, blue = 0, alpha = 0;
            count = 0;
            for (int dy = -radius; dy <= radius; ++dy) {
                for (int dx = -radius; dx <= radius; ++dx) {
                    if (dx*dx + dy*dy > radius*radius || x+dx < 0 || y+dy < 0 || x+dx >= image->width() || y+dy >= image->height()) continue;
                    QColor pixel;
                    device->pixel(x+dx,y+dy,&pixel);
                    red += pixel.red()*pixel.alpha();
                    green += pixel.green()*pixel.alpha();
                    blue += pixel.blue()*pixel.alpha();
                    alpha += pixel.alpha();
                    ++count;
                }
            }
            c = alpha ? QColor(qRound(double(red)/alpha),qRound(double(green)/alpha),qRound(double(blue)/alpha),
                               qRound(double(alpha)/count)) : QColor(Qt::transparent);
        }
        int index = -1;
        if (state && c.alpha()) {
            const int cell = (y/state->scale)*state->width+x/state->scale;
            const auto nodes = node ? KisNodeList{node} : layersOf(image->root());
            for (auto layer : nodes) {
                if (!node && !layer->visible(true)) continue;
                const int slot = state->bindings.constFind(layer->uuid()).value()[cell];
                if (slot >= 0) { index = slot; break; }
            }
            if (index < 0 || state->palette[index] != c.rgb()) index = state->palette.indexOf(c.rgb());
        }
        const auto hex = hexColor(c);
        const QString rgba = hex+QStringLiteral("%1").arg(c.alpha(),2,16,QLatin1Char('0')).toUpper();
        if (p["set_foreground"].toBool() && c.alpha()) {
            QString foreground = state ? hex : rgba;
            const double blend = p["blend"].toDouble(1);
            if (!state && blend < 1.0) {
                const auto old = r->fgColor().toQColor();
                auto mix = [blend](int a, int b) { return qRound(a*(1.0-blend) + b*blend); };
                const QColor mixed(mix(old.red(),c.red()), mix(old.green(),c.green()), mix(old.blue(),c.blue()), mix(old.alpha(),c.alpha()));
                foreground = hexColor(mixed) + QStringLiteral("%1").arg(mixed.alpha(),2,16,QLatin1Char('0'));
            }
            const auto result = colors("color.set", state && index >= 0 ? QJsonObject{{"palette_index",index}} :
                                       QJsonObject{{"foreground",foreground}});
            index = result["active_palette_index"].toInt(-1);
        }
        return {{"sampled_pixels",count},{"hex",hex},{"hex_rgba",rgba},{"r",c.red()},{"g",c.green()},{"b",c.blue()},{"a",c.alpha()},
                {"palette_index",nullableIndex(index)}};
    }
    QColor fg;
    if (p.contains("palette_index")) {
        const int index = p["palette_index"].toInt();
        require(state && index < state->palette.size(), -32602, "Unknown palette slot");
        fg = QColor::fromRgb(state->palette[index]);
    } else if (p.contains("foreground")) fg = parseColor(p["foreground"].toString());
    if (fg.isValid()) {
        if (state) {
            require(fg.alpha() == 255, -32602, "Pixel foreground must be opaque");
            auto next = *state;
            const int index = p.contains("palette_index") ? p["palette_index"].toInt() : registerColor(next,fg.rgb());
            if (index != state->active || state->palette != next.palette) {
                next.active = index;
                auto *command = new KUndo2Command(kundo2_i18n("Select Palette Color"));
                attachPixelState(command,state,next);
                image->undoAdapter()->addCommand(command);
            }
        }
        r->setFGColor(KoColor(fg,image->colorSpace()));
    }
    if (p.contains("background")) r->setBGColor(KoColor(parseColor(p["background"].toString()),image->colorSpace()));
    return {{"ok",true},{"foreground_color",hexColor(r->fgColor().toQColor())},{"background_color",hexColor(r->bgColor().toQColor())},
            {"active_palette_index",nullableIndex(state ? state->active : -1)}};
}
}
