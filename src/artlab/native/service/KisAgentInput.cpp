// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentWorkspace.h"
#include "KisAgentBrushCapture.h"
#include "KisAgentBrushProof.h"
#include "KisAgentLayerGeometry.h"
#include "KisAgentSelection.h"
#include "KisAgentStrokeImpact.h"
#include "KisView.h"
#include "KisViewManager.h"
#include "KoToolManager.h"
#include "kis_canvas2.h"
#include "kis_canvas_resource_provider.h"
#include "kis_config.h"
#include "kis_distance_information.h"
#include "kis_coordinates_converter.h"
#include "kis_node.h"
#include "kis_node_manager.h"
#include "kis_image.h"
#include "kis_resources_snapshot.h"
#include "strokes/freehand_stroke.h"
#include "strokes/KisFreehandStrokeInfo.h"
#include "KisAsynchronousStrokeUpdateHelper.h"
#include <KoCompositeOpRegistry.h>
#include "kis_paintop_box.h"
#include "kis_paintop_preset.h"
#include <QApplication>
#include <QCryptographicHash>
#include <QPointingDevice>
#include <QLineF>
#include "kis_paintop_settings.h"
#include <QScopeGuard>
#include <QUuid>
#include "engine/KisAgentStrokeSeeds.h"
#include "kis_paint_device.h"
#include "kis_paint_layer.h"
#include "kis_selection.h"
#include <algorithm>
#include <cmath>

namespace KisAgent {
namespace {
void enterCanvas(QWidget *canvas, const QPointF &global)
{
    canvas->setFocus(Qt::OtherFocusReason);
    QFocusEvent focus(QEvent::FocusIn, Qt::OtherFocusReason);
    QApplication::sendEvent(canvas, &focus);
    auto local = canvas->mapFromGlobal(global);
    QEnterEvent enter(local, canvas->window()->mapFromGlobal(global), global);
    QApplication::sendEvent(canvas, &enter);
}
const QPointingDevice *tabletDevice(bool eraser)
{
    using Cap = QInputDevice::Capability;
    const auto caps = Cap::Position | Cap::Pressure | Cap::XTilt | Cap::YTilt | Cap::Rotation | Cap::TangentialPressure;
    using Pointer = QPointingDevice::PointerType;
    static const QPointingDevice pen("Krita Agent Pen", 901, QInputDevice::DeviceType::Stylus, Pointer::Pen,
                                     caps, 1, 3, {}, QPointingDeviceUniqueId::fromNumericId(901));
    static const QPointingDevice rubber("Krita Agent Eraser", 902, QInputDevice::DeviceType::Stylus, Pointer::Eraser,
                                        caps, 1, 3, {}, QPointingDeviceUniqueId::fromNumericId(902));
    return eraser ? &rubber : &pen;
}
QJsonArray xy(const QJsonObject &point)
{
    return {point["x"],point["y"]};
}

QPointF position(const QJsonObject &p)
{
    return QPointF(p["x"].toDouble(), p["y"].toDouble());
}

QPointF centripetal(QPointF a, QPointF b, QPointF c, QPointF d, double u)
{
    // Catmull-Rom knots are separated by the square root of chord length.
    const auto interval = [](QPointF p, QPointF q) { return std::sqrt(QLineF(p,q).length()); };
    const double ab = interval(a,b), bc = interval(b,c), cd = interval(c,d);
    if (bc == 0) return b;
    const QPointF m0 = ab > 0 ? (b-a)*(bc/ab) - (c-a)*(bc/(ab+bc)) + c-b : c-b;
    const QPointF m1 = cd > 0 ? c-b - (d-b)*(bc/(bc+cd)) + (d-c)*(bc/cd) : c-b;
    const double u2 = u*u, u3 = u2*u;
    return b*(2*u3-3*u2+1) + m0*(u3-2*u2+u) + c*(3*u2-2*u3) + m1*(u3-u2);
}

QJsonObject interpolateSample(const QJsonObject &left, const QJsonObject &right, double u, QPointF pos)
{
    QJsonObject point = right;
    point["x"] = pos.x();
    point["y"] = pos.y();
    for (const QString key : {"pressure","x_tilt","y_tilt","rotation","tangential_pressure","speed"}) {
        if (!left.contains(key) && !right.contains(key)) continue;
        const double from = left[key].toDouble(key == "pressure");
        point[key] = from + u*(right[key].toDouble(key == "pressure")-from);
    }
    return point;
}

void sampleTaper(QJsonArray &points, QVector<double> &lengths, double fraction, bool trailing)
{
    // A small ramp can lie wholly between two 6 px samples. Include its
    // shoulder and interior without oversampling the body of a long stroke.
    const double total = lengths.last(), ramp = fraction * total;
    if (ramp <= 0 || ramp >= 24) return;
    for (int k = 1; k <= 4; ++k) {
        const double d = trailing ? total - k*ramp/4 : k*ramp/4;
        const auto it = std::lower_bound(lengths.cbegin(), lengths.cend(), d);
        if (it == lengths.cend() || it == lengths.cbegin() || *it - d < 1e-6 || d - *(it-1) < 1e-6) continue;
        const auto i = it - lengths.cbegin();
        const double u = (d - lengths[i-1]) / (lengths[i] - lengths[i-1]);
        const auto left = points[i-1].toObject();
        auto right = points[i].toObject();
        auto extra = interpolateSample(left, right, u, position(left)*(1-u) + position(right)*u);
        const double dt = right["dt_ms"].toDouble(8);
        extra["dt_ms"] = u*dt;
        right["dt_ms"] = (1-u)*dt;
        points[i] = right;
        points.insert(i, extra);
        lengths.insert(i, d);
    }
}

// Distance-keyed speed is a sensor input in px/ms, not a wall-clock delay.
// Integrate 1/v over the linear segments so event times remain consistent
// when the same path is provided with a different sampling density.
void applySpeed(QJsonArray &points, const QVector<double> &lengths, const QJsonArray &speed)
{
    // Match KisPaintingInformationBuilder's normalized sensor range. Use
    // canvas coordinates, independent of the artist's current view zoom.
    const double limit = qMax(1, KisConfig(true).readEntry("maxAllowedSpeedValue", 30));
    const double interval = lengths.last() / (speed.size() - 1);
    double distance = 0;
    int knot = 0;
    double v = speed.first().toDouble();
    for (int i = 0; i < points.size(); ++i) {
        double dt = 0;
        const double target = lengths[i];
        while (distance < target) {
            const double left = speed[knot].toDouble();
            const double right = speed[knot + 1].toDouble();
            const double edge = knot + 2 == speed.size() ? lengths.last() : interval * (knot + 1);
            const double next = qMin(target, edge);
            const double endV = next == edge ? right : left + (right - left) * (next / interval - knot);
            dt += (next - distance) * (qAbs(v - endV) < 1e-9 ? 1 / v : std::log(endV / v) / (endV - v));
            v = endV;
            distance = next;
            if (next == edge && knot + 2 < speed.size()) ++knot;
        }
        auto sample = points[i].toObject();
        sample["speed"] = qMin(1.0, v / limit);
        sample["dt_ms"] = dt;
        points[i] = sample;
    }
}

QJsonArray strokePoints(const QJsonObject &params)
{
    const QJsonArray raw = params["points"].toArray();
    const bool smooth = params["smooth"].toBool() && raw.size() >= 3;
    const double start = params["taper_start"].toDouble(), end = params["taper_end"].toDouble();
    const bool dynamic = params.contains("dynamics");
    const bool feedback = params["feedback"].toBool();
    if (feedback) require(raw.size() <= 65536, -32602, "Feedback path exceeds 65536 samples");
    if (dynamic) {
        require(!params["dynamics"].toObject().isEmpty() && raw.size() >= 2, -32602,
                "Dynamics require a curve and at least two points");
        require(params["dispatch_mode"] != "gui_tablet", -32602, "Dynamics require engine_stroke");
    }
    if ((!smooth && !start && !end && !dynamic) || raw.size() == 1) return raw;
    QJsonArray points{raw.first()};
    QVector<double> lengths{0};
    QPointF last = position(raw.first().toObject());
    for (int i = 1; i < raw.size(); ++i) {
        const auto left = raw[i-1].toObject(), right = raw[i].toObject();
        const QPointF b = position(left), c = position(right);
        const QPointF a = i > 1 ? position(raw[i-2].toObject()) : 2*b-c;
        const QPointF d = i+1 < raw.size() ? position(raw[i+1].toObject()) : 2*c-b;
        const double steps = qMax(1.0,std::ceil(QLineF(b,c).length()/6.0));
        require(steps <= INT_MAX - points.size(), -32602, "Stroke exceeds point buffer limit");
        require(!dynamic || points.size() + steps <= 65536, -32602, "Dynamic path exceeds 65536 samples");
        require(!feedback || points.size() + steps <= 65536, -32602, "Feedback path exceeds 65536 samples");
        for (int j = 1; j <= int(steps); ++j) {
            const double u = j/steps;
            const QPointF pos = j == int(steps) ? c : smooth ? centripetal(a,b,c,d,u) : b + (c-b)*u;
            QJsonObject point = j == int(steps) ? right : interpolateSample(left, right, u, pos);
            point["dt_ms"] = right["dt_ms"].toDouble(8)/steps;
            points.append(point);
            lengths.append(lengths.last() + QLineF(last,pos).length());
            last = pos;
        }
    }
    if ((start || end) && lengths.last() > 0) {
        sampleTaper(points, lengths, start, false);
        sampleTaper(points, lengths, end, true);
        require(!feedback || points.size() <= 65536, -32602, "Feedback path exceeds 65536 samples");
        for (int i = 0; i < points.size(); ++i) {
            const double u = lengths[i]/lengths.last();
            const double t = u < start ? u/start : 1-u < end ? (1-u)/end : 1.0;
            auto point = points[i].toObject();
            point["pressure"] = point["pressure"].toDouble(1) * qMax(.05,t*t*(3-2*t));
            points[i] = point;
        }
    }
    if (dynamic) {
        require(lengths.last() > 0, -32602, "Dynamics require a nonzero stroke path");
        const auto speed = params["dynamics"].toObject()["speed"].toArray();
        if (!speed.isEmpty()) applySpeed(points, lengths, speed);
    }
    return points;
}

struct StrokePath {
    QJsonArray points;
    QVector<double> lengths;
    void prepare(const QJsonArray &samples)
    {
        points = samples;
        double length = 0;
        QPointF previous;
        for (const auto &value : points) {
            const auto p = value.toObject();
            const QPointF current(p["x"].toDouble(),p["y"].toDouble());
            if (!lengths.isEmpty()) length += std::hypot(current.x()-previous.x(), current.y()-previous.y());
            lengths.append(length);
            previous = current;
        }
    }

    QJsonArray prefix(int step, int total, QJsonArray &segment, int &first) const
    {
        const double target = lengths.last() * step / total;
        int end = points.size()-1;
        QJsonArray result;
        if (step == total) result = points;
        else {
            end = std::lower_bound(lengths.cbegin()+1,lengths.cend(),target) - lengths.cbegin();
            end = qMin(end,int(points.size()-1));
            const auto a = points[end-1].toObject(), b = points[end].toObject();
            const double ratio = (target-lengths[end-1]) / (lengths[end]-lengths[end-1]);
            QJsonObject tip;
            for (const QString key : {"x","y","pressure","x_tilt","y_tilt","rotation","tangential_pressure","speed"}) {
                if (!a.contains(key) && !b.contains(key)) continue;
                const double from = a[key].toDouble(key == "pressure" ? 1.0 : 0.0);
                const double to = b[key].toDouble(key == "pressure" ? 1.0 : 0.0);
                tip[key] = from + ratio * (to-from);
            }
            tip["dt_ms"] = b["dt_ms"].toDouble(8) * ratio;
            for (int i = 0; i < end; ++i) result.append(points[i]);
            result.append(tip);
        }
        for (int i = first; i < end; ++i) segment.append(xy(points[i].toObject()));
        segment.append(xy(result.last().toObject()));
        first = end;
        return result;
    }
};

QJsonObject engineStroke(KisView *view, KisNodeSP node, bool eraser, const QJsonArray &points, AgentSession &s,
                         KisImageSP scratch = nullptr, const QJsonObject *overrides = nullptr,
                         double fullLength = 0, StrokeImpact *impact = nullptr, BrushCapture *brush = nullptr)
{
    auto *canvas = view->canvasBase();
    auto *widget = canvas->canvasWidget();
    const auto *converter = canvas->coordinatesConverter();
    QVector<KisPaintInformation> samples;
    double elapsed = 0;
    double distance = 0;
    QPointF previous;
    const bool dynamic = overrides && overrides->contains("dynamics");
    for (const auto &v : points) {
        const auto p = v.toObject();
        const QPointF pos(p["x"].toDouble(),p["y"].toDouble());
        if (impact) require(qAbs(pos.x()) < INT_MAX / 4 && qAbs(pos.y()) < INT_MAX / 4, -32602,
                            "Stroke outside feedback coordinate range");
        if (dynamic && !samples.isEmpty()) distance += QLineF(previous, pos).length();
        previous = pos;
        s.input.globalCursor = widget->mapToGlobal(converter->imageToWidget(pos));
        elapsed += p.value("dt_ms").toDouble(8);
        samples.append(KisPaintInformation(pos, p.value("pressure").toDouble(1),
                       p["x_tilt"].toDouble(), p["y_tilt"].toDouble(), p["rotation"].toDouble(),
                       p["tangential_pressure"].toDouble(), 1.0, elapsed, p["speed"].toDouble()));
    }
    KisImageSP image = scratch ? scratch : KisImageSP(view->image());
    KisPaintOpPresetSP preset;
    if (overrides) {
        // The interactive palette belongs to the artist. Keep the AI's
        // settings on a detached preset, including on an error path.
        const auto name = overrides->value("preset_name").toString();
        const auto base = name.isEmpty() ? view->resourceProvider()->currentPreset() : findPreset(name);
        require(base && base->valid(), -32003, "Brush preset unavailable: " + name);
        require(!overrides->contains("blend_mode") ||
                validBlend(overrides->value("blend_mode").toString(), image->colorSpace()),
                -32602, "Unknown brush blend mode");
        preset = base->clone().dynamicCast<KisPaintOpPreset>();
        auto options = *overrides;
        options["eraser"] = eraser;
        configurePreset(preset, options);
        if (dynamic) configureDynamics(preset, options["dynamics"].toObject(), fullLength > 0 ? fullLength : distance);
    }
    KisResourcesSnapshotSP snapshot = new KisResourcesSnapshot(image, node, view->resourceProvider()->resourceManager(),
                                                                nullptr, {node}, preset);
    require(bool(snapshot->currentPaintOpPreset()), -32003, "No active brush preset");
    if (overrides) {
        if (overrides->contains("value")) {
            // The mask device stores Alpha8, but its brush source is GrayA8.
            // Feed the requested coverage directly, without the image ICC transform.
            const auto *cs = node->paintDevice()->compositionSourceColorSpace();
            require(cs && cs->pixelSize() == 2, -32003, "Expected GrayA8 mask composition");
            const quint8 gray[2]{quint8(overrides->value("value").toInt()), 255};
            snapshot->setFGColorOverride(KoColor(gray, cs));
        } else if (overrides->contains("color"))
            snapshot->setFGColorOverride(KoColor(parseColor(overrides->value("color").toString()), image->colorSpace()));
        snapshot->setOpacity(preset->settings()->paintOpOpacity());
        snapshot->setCompositeOpId(preset->settings()->effectivePaintOpCompositeOp());
    }
    snapshot->setStrokeStyle(KisPainter::StrokeStyleBrush);
    snapshot->setFillStyle(KisPainter::FillStyleNone);
    if (eraser) snapshot->setCompositeOpId(COMPOSITE_ERASE);
    if (impact) {
        try {
            impact->capture(snapshot, samples);
        } catch (const std::bad_alloc &) {
            throw Error{-32003, "Insufficient memory for stroke feedback"};
        }
    }
    if (brush) {
        try {
            brush->resolve(snapshot, view->resourceProvider(), points, elapsed, eraser);
        } catch (...) {
            // An optional resource serializer must not abort a valid stroke.
            // attach() retains the available fields as partial/unavailable.
        }
    }
    // KisDistanceInformation otherwise includes the distance from canvas (0,0)
    // to the first painted dab, shifting the entire dynamic profile by position.
    KisFreehandStrokeInfo *info = nullptr;
    if (dynamic) {
        const auto start = samples.front().pos();
        const auto delta = samples[1].pos() - start;
        info = new KisFreehandStrokeInfo(KisDistanceInformation(start, std::atan2(delta.y(), delta.x())));
    } else {
        info = new KisFreehandStrokeInfo;
    }
    auto strokeId = image->startStroke(new FreehandStrokeStrategy(snapshot, info,
                                                                   kundo2_i18n("Agent Brush Stroke")));
    if (samples.size() == 1) image->addJob(strokeId, new FreehandStrokeStrategy::Data(0, samples.front()));
    for (int i = 1; i < samples.size(); ++i)
        image->addJob(strokeId, new FreehandStrokeStrategy::Data(0, samples[i-1], samples[i]));
    image->addJob(strokeId, new KisAsynchronousStrokeUpdateHelper::UpdateData(true));
    image->endStroke(strokeId);
    s.timestamp += qRound64(elapsed);
    QJsonObject result{{"ok", true}};
    if (dynamic) {
        result["duration_ms"] = elapsed;
        result["stroke_length_px"] = distance;
    }
    if (scratch && overrides && overrides->contains("crop_rect")) result["brush"] = brushInfoFromPreset(preset);
    return result;
}
}

QJsonObject proofStroke(KisView *view, const QJsonObject &params, bool foreground)
{
    require(params["crop_rect"].isObject() && !params.contains("width") && !params.contains("height") &&
            !params.contains("output_path"), -32602, "Canvas proofs use crop_rect and inline output");
    require(params.contains("target_uuid") == foreground && params.contains("target_layer") != foreground,
            -32602, "Specify one target layer for this canvas");
    KisImageSP source = view->image();
    const auto area = cropArea(source->size(), params["crop_rect"].toObject());
    require(qint64(area.width()) * area.height() <= 16LL * 1024 * 1024, -32602, "Reduce proof crop");
    auto layer = foreground ? foregroundLayer(source, params["target_uuid"].toString())
                            : namedLayer(source, params["target_layer"].toString());
    auto *paint = qobject_cast<KisPaintLayer *>(layer.data());
    require(paint && layer->isEditable() && layer->visible(true), -32003, "Proof needs a visible editable paint layer");
    if (const auto global = source->globalSelection())
        require(paint->selection() == global, -32003, "Target does not use the global selection");
    const auto points = strokePoints(params);
    const auto uuid = layer->uuid().toString();
    const auto before = source->projection()->convertToQImage(nullptr, area).convertToFormat(QImage::Format_RGBA8888);
    require(!before.isNull(), -32003, "Could not read canvas for proof");
    const QByteArrayView pixels(reinterpret_cast<const char *>(before.constBits()), before.sizeInBytes());
    // Exact clone preserves UUIDs, projection dependencies, neighboring
    // pigments, masks and selections. The crop only limits returned pixels.
    KisImageSP clone = source->clone(true);
    auto target = foregroundLayer(clone, uuid);
    AgentSession temporary;
    // An ordinary offscreen stroke inherits the selected tool's eraser switch.
    const bool eraser = params["eraser"].toBool() ||
            (!foreground && !params.contains("dynamics") && view->resourceProvider()->eraserMode());
    auto result = engineStroke(view, target, eraser, points, temporary, clone, &params);
    clone->waitForDone();
    const auto frame = clone->projection()->convertToQImage(nullptr, area).convertToFormat(QImage::Format_RGBA8888);
    auto output = pngBlock(frame);
    result["canvas_width"] = source->width();
    result["canvas_height"] = source->height();
    result["target_uuid"] = uuid;
    result["area"] = paintBounds(area);
    result["source_sha256"] = QString::fromLatin1(QCryptographicHash::hash(pixels, QCryptographicHash::Sha256).toHex());
    for (auto it = output.begin(); it != output.end(); ++it) result.insert(it.key(), it.value());
    return result;
}

void paintMaskLine(KisView *view, KisNodeSP mask, const QJsonObject &params)
{
    AgentSession local;
    engineStroke(view, mask, false, strokePoints(params), local, nullptr, &params);
}

QJsonObject Workspace::stroke(const QJsonObject &p, AgentSession &s)
{
    auto *v = view();
    require(!pixelState(), -32003, "Continuous brush strokes require paint mode");
    auto *manager = m_main->viewManager();
    auto *r = v->resourceProvider();
    const auto previousNode = v->currentNode();
    const auto targetName = p.value("target_layer").toString(p.value("target_node").toString());
    auto node = targetName.isEmpty() ? previousNode : namedLayer(v->image(),targetName);
    if (m_foreground) {
        node = foregroundLayer(v->image(), p["target_uuid"].toString());
        require(node && qobject_cast<KisPaintLayer *>(node.data()) && node->visible(true),
                -32003, "Target paint layer is missing or hidden");
    }
    if (p.contains("expected_layer_uuid")) {
        // Another client can replace a layer without changing the document.
        const QUuid expected(p["expected_layer_uuid"].toString());
        require(node && !expected.isNull() && node->uuid() == expected,
                -32004, "The target paint layer has changed");
    }
    require(node && qobject_cast<KisPaintLayer *>(node.data()) && node->isEditable() && node->paintDevice(),
            -32003, "Expected an editable paint layer. Use layer.mask to paint transparency masks");
    const bool feedback = p["feedback"].toBool();
    // A local selection on a layer takes precedence in KisResourcesSnapshot.
    // Never let it silently redirect a stroke outside the requested contour.
    if (const auto global = v->image()->globalSelection()) {
        auto *layer = qobject_cast<KisPaintLayer *>(node.data());
        require(layer && layer->selection() == global, -32003, "Target does not use the global selection");
    }
    const auto points = strokePoints(p);
    const bool archive = m_histories.contains(v->document());
    const bool displayOnly = m_foreground && !archive;
    BrushCapture brush(m_brushExports, p, displayOnly);
    auto dispatchEngine = [&](bool eraser, const QJsonObject *overrides) {
        StrokeImpact impact;
        auto result = engineStroke(v, node, eraser, points, s, nullptr, overrides, 0,
                                   feedback ? &impact : nullptr, (archive || displayOnly) ? &brush : nullptr);
        result["layer_uuid"] = node->uuid().toString();
        flushCanvas();
        if (archive || displayOnly) brush.attach(result, m_foreground);
        if (feedback) result["impact"] = impact.finish();
        return result;
    };
    if (m_foreground) return dispatchEngine(p["pointer_type"] == "eraser", &p);
    const bool dynamic = p.contains("dynamics");
    const auto before = captureBrush(v);
    const auto foreground = r->fgColor();
    BrushState temporary;
    const auto rollback = qScopeGuard([&] {
        if (dynamic) return; // Detached preset and explicit node throughout.
        if (temporary.preset) restoreBrush(m_main, temporary);
        restoreBrush(m_main, before);
        r->setFGColor(foreground);
        if (previousNode != v->currentNode()) manager->nodeManager()->slotNonUiActivatedNode(previousNode);
    });
    if (!dynamic && node != previousNode) manager->nodeManager()->slotNonUiActivatedNode(node);
    const bool eraser = p["pointer_type"] == "eraser" || (!dynamic && before.controls["eraser"].toBool());
    auto configure = [&] {
        auto settings = p;
        // Tablet proximity can select a different tool preset before configuration.
        if (!p.contains("preset_name") || p["preset_name"] == presetDisplayName(before.preset)) {
            restoreBrush(m_main,before);
        } else {
            applyBrush(m_main, {{"preset_name",p["preset_name"]}});
            if (r->currentPreset() != before.preset) temporary = captureBrush(v);
        }
        settings.remove("preset_name");
        settings["eraser"] = eraser;
        applyBrush(m_main,settings);
        r->setFGColor(p.contains("color") ? KoColor(parseColor(p["color"].toString()), v->image()->colorSpace()) : foreground);
    };
    StrokePath path;
    KisImageSP beforeImage;
    QVector<int> nodePath;
    int steps = 1;
    QJsonObject row;
    const auto releaseSeeds = qScopeGuard([] { KisAgentStrokeSeeds::clear(); });
    auto prepare = [&] {
        bool seeded = false;
        const quint32 seed = qEnvironmentVariableIntValue("KRITA_AGENT_REPLAY_SEED",&seeded);
        ++s.strokeNumber;
        if (m_recording.running()) {
            path.prepare(points);
            steps = m_recording.paintSteps(path.lengths.last());
            if (steps > 1) {
                beforeImage = v->image()->clone(true);
                for (auto n = node; n->parent(); n = n->parent())
                    nodePath.prepend(n->parent()->index(n));
            }
            row = Recording::event("input.stroke","stroke",node->name());
            row["path_len_px"] = path.lengths.last();
            row["brush_size"] = dynamic && p.contains("size") ? p.value("size") : brushInfo(v).value("size");
            row["brush_shape"] = "ring";
            row["pixel_scale"] = 1;
            KisAgentStrokeSeeds::capture();
        }
        if (seeded) KisAgentStrokeSeeds::use(seed + s.strokeNumber*73u, seed + 17u + s.strokeNumber*239u);
    };
    auto record = [&] {
        if (!m_recording.running()) return;
        const auto final = projection().convertToFormat(QImage::Format_RGBA8888);
        if (!m_recording.changed(final)) return;
        const auto dab = KisAgentStrokeSeeds::dab(), strokeSeed = KisAgentStrokeSeeds::stroke();
        row["dab_seed"] = qint64(dab);
        row["stroke_seed"] = qint64(strokeSeed);
        int first = 0;
        QJsonArray segment;
        for (int step = 1; step <= steps; ++step) {
            const auto prefix = path.prefix(step,steps,segment,first);
            row["path_points"] = segment;
            row["cursor"] = segment.last();
            if (step == steps) {
                m_recording.frame(final,row,step,steps);
            } else {
                KisAgentStrokeSeeds::use(dab,strokeSeed);
                KisImageSP scratch = beforeImage->clone(true);
                auto target = scratch->root();
                for (int index : nodePath) target = target->at(index);
                AgentSession local = s;
                engineStroke(v,target,eraser,prefix,local,scratch,dynamic ? &p : nullptr,path.lengths.last());
                scratch->waitForDone();
                const auto partial = scratch->projection()->convertToQImage(nullptr,scratch->bounds()).convertToFormat(QImage::Format_RGBA8888);
                if (partial != final) m_recording.frame(partial,row,step,steps);
            }
            segment = QJsonArray{row["cursor"]};
        }
    };
    if (dynamic || p["dispatch_mode"] == "engine_stroke") {
        if (!dynamic) configure();
        prepare();
        if (archive && !m_recording.running() && !KisAgentStrokeSeeds::ordered()) KisAgentStrokeSeeds::capture();
        const auto result = dispatchEngine(eraser, dynamic ? &p : nullptr);
        record();
        return result;
    }
    auto *canvas = v->canvasBase();
    QWidget *widget = canvas->canvasWidget();
    auto position = [&](const QJsonObject &point) {
        return canvas->coordinatesConverter()->imageToWidget(QPointF(point["x"].toDouble(),point["y"].toDouble()));
    };
    const auto *device = tabletDevice(eraser);
    double time = double(s.timestamp);
    auto event = [&](QEvent::Type type, const QJsonObject &point, Qt::MouseButton changed, Qt::MouseButtons down) {
        QPointF local = position(point);
        const QPointF global = widget->mapToGlobal(local);
        s.input.globalCursor = global;
        const bool released = type == QEvent::TabletRelease || type == QEvent::TabletLeaveProximity;
        QTabletEvent ev(type, device, local, global, released ? 0.0 : point.value("pressure").toDouble(1.0),
                        point["x_tilt"].toDouble(), point["y_tilt"].toDouble(), point["tangential_pressure"].toDouble(),
                        point["rotation"].toDouble(), 0, s.input.modifiers, changed, down);
        ev.setTimestamp(qRound64(time));
        const bool proximity = type == QEvent::TabletEnterProximity || type == QEvent::TabletLeaveProximity;
        QApplication::sendEvent(proximity ? static_cast<QObject *>(qApp) : widget, &ev);
    };
    const auto first = points.first().toObject(), last = points.last().toObject();
    time += first.value("dt_ms").toDouble(8);
    event(QEvent::TabletEnterProximity, first, Qt::NoButton, {});
    auto leaveProximity = qScopeGuard([&] {
        event(QEvent::TabletLeaveProximity, last, Qt::NoButton, {});
        s.timestamp = qRound64(time);
    });
    enterCanvas(widget, widget->mapToGlobal(position(first)));
    auto hover = first;
    hover["pressure"] = 0.0;
    event(QEvent::TabletMove, hover, Qt::NoButton, {});
    if (manager->toolManager()->activeToolId() != "KritaShape/KisToolBrush")
        manager->toolManager()->switchToolRequested("KritaShape/KisToolBrush");
    configure();
    prepare();
    event(QEvent::TabletPress, first, Qt::LeftButton, Qt::LeftButton);
    for (qsizetype i = 1; i < points.size(); ++i) {
        auto point = points[i].toObject();
        time += point.value("dt_ms").toDouble(8);
        event(QEvent::TabletMove, point, Qt::NoButton, Qt::LeftButton);
    }
    ++time;
    event(QEvent::TabletRelease, last, Qt::LeftButton, {});
    event(QEvent::TabletLeaveProximity, last, Qt::NoButton, {});
    s.timestamp = qRound64(time);
    leaveProximity.dismiss();
    flushCanvas();
    record();
    QJsonObject result{{"ok",true}, {"layer_uuid", node->uuid().toString()}};
    if (archive) brush.attach(result, m_foreground, true);
    return result;
}
}
