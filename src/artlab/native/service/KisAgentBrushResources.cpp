// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentWorkspace.h"
#include "KisAgentBrushProof.h"
#include "KisResourceServerProvider.h"
#include "KisView.h"
#include "KisViewManager.h"
#include "KoColorSpaceRegistry.h"
#include "kis_canvas_resource_provider.h"
#include "kis_image.h"
#include "kis_paint_device.h"
#include "kis_paint_layer.h"
#include "kis_paintop_box.h"
#include "kis_paintop_settings.h"
#include "kis_resources_snapshot.h"
#include "strokes/freehand_stroke.h"
#include "strokes/KisFreehandStrokeInfo.h"
#include "KisAsynchronousStrokeUpdateHelper.h"
#include <QRegularExpression>
#include <cmath>

namespace KisAgent {
namespace {
QImage swatch(KisPaintOpPresetSP preset, KisCanvasResourceProvider *provider, const QColor &color, int w, int h)
{
    const auto *cs = KoColorSpaceRegistry::instance()->rgb8();
    KisImageSP image = new KisImage(nullptr,w,h,cs,"brush preview");
    KisPaintLayerSP layer = new KisPaintLayer(image,"preview",OPACITY_OPAQUE_U8,cs);
    image->addNode(layer);
    const QColor bands[] = {QColor("#E8C5A5"), QColor("#6E473B"), QColor("#F3EFEA")};
    for (int i = 0; i < 3; ++i) {
        const int left = i*w/3;
        layer->paintDevice()->fill(QRect(left,0,(i+1)*w/3-left,h), KoColor(bands[i],cs));
    }
    layer->setDirty(image->bounds());
    image->waitForDone();
    KisResourcesSnapshotSP resources = new KisResourcesSnapshot(image,layer,provider->resourceManager(),nullptr,{},preset);
    resources->setFGColorOverride(KoColor(color,cs));
    resources->setOpacity(preset->settings()->paintOpOpacity());
    resources->setCompositeOpId(preset->settings()->effectivePaintOpCompositeOp());
    resources->setMirroring(false,false);
    auto id = image->startStroke(new FreehandStrokeStrategy(resources,new KisFreehandStrokeInfo,kundo2_i18n("Preview Brush")));
    // Cubic Hermite interpolation passes through both interior points.
    const QPointF knots[] = {{.10*w,.65*h},{.38*w,.25*h},{.62*w,.75*h},{.90*w,.35*h}};
    KisPaintInformation previous;
    for (int i = 0; i <= 48; ++i) {
        const int segment = qMin(i/16,2);
        const double t = (i-segment*16)/16.0, t2 = t*t, t3 = t2*t;
        const auto a = knots[segment], b = knots[segment+1];
        const auto m0 = segment ? (b-knots[segment-1])/2 : b-a;
        const auto m1 = segment < 2 ? (knots[segment+2]-a)/2 : b-a;
        const QPointF pos = (2*t3-3*t2+1)*a + (t3-2*t2+t)*m0 + (3*t2-2*t3)*b + (t3-t2)*m1;
        const double pressure = i <= 24 ? .10+.85*i/24 : .95-.83*(i-24)/24;
        KisPaintInformation point(pos,pressure);
        point.setCurrentTime(i*8.0);
        if (i) image->addJob(id,new FreehandStrokeStrategy::Data(0,previous,point));
        previous = point;
    }
    image->addJob(id,new KisAsynchronousStrokeUpdateHelper::UpdateData(true));
    image->endStroke(id);
    image->waitForDone();
    return layer->paintDevice()->convertToQImage(nullptr,image->bounds());
}

QString presetFilename(QString stem, const QDir &directory)
{
    stem.replace(QRegularExpression(QStringLiteral(R"([<>:"/\\|?*\x00-\x1f])")), "_");
    stem = stem.trimmed();
    while (stem.endsWith('.')) stem.chop(1);
    static const QRegularExpression reserved("^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\\.|$)",QRegularExpression::CaseInsensitiveOption);
    if (stem.isEmpty() || reserved.match(stem).hasMatch()) stem.prepend("Brush");
    QString file = stem + ".kpp";
    for (int i = 2; directory.exists(file); ++i) file = stem + "_" + QString::number(i) + ".kpp";
    return file;
}
}

QJsonObject Workspace::brushResource(const QString &method, const QJsonObject &p)
{
    const bool save = method == "brush.save_preset";
    if (!save && p.contains("points")) {
        auto *active = view();
        require(!pixelState(), -32003, "Canvas proofs require a paint document");
        flushCanvas();
        auto result = proofStroke(active, p, m_foreground);
        result["document_generation"] = m_documentGeneration;
        result["frame_revision"] = m_frameRevision;
        return result;
    }
    if (!save) {
        for (const QString key : {"crop_rect", "target_layer", "target_uuid", "smooth", "taper_start", "taper_end", "dynamics"})
            require(!p.contains(key), -32602, "Preview " + key + " requires points");
    }
    auto *v = m_main->activeView();
    auto *provider = v ? v->resourceProvider() : m_main->viewManager()->canvasResourceProvider();
    const auto name = p[save ? "base_preset" : "preset_name"].toString();
    auto base = name.isEmpty() ? provider->currentPreset() : findPreset(name);
    require(base && base->valid(), -32003, "Brush preset unavailable: " + name);
    require(!p.contains("blend_mode") || validBlend(p["blend_mode"].toString(), v ? v->image()->colorSpace() : KoColorSpaceRegistry::instance()->rgb8()),
            -32602, "Unknown brush blend mode");
    auto proxy = base->clone().dynamicCast<KisPaintOpPreset>();
    configurePreset(proxy,p);
    QColor fg = v ? provider->fgColor().toQColor() : QColor("#2B2523");
    if (p.contains("color")) fg = parseColor(p["color"].toString());
    if (!save) {
        const QImage frame = swatch(proxy,provider,fg,p["width"].toInt(480),p["height"].toInt(200));
        auto result = pngBlock(frame);
        result["brush"] = brushInfoFromPreset(proxy);
        if (p.contains("output_path")) result["output_path"] = savePng(frame,p["output_path"].toString());
        return result;
    }

    const auto label = p["name"].toString();
    auto *server = KisResourceServerProvider::instance()->paintOpPresetServer();
    auto saved = findPreset(label);
    require(!saved || p["overwrite"].toBool(true), -32602, "Brush preset already exists: " + label);
    if (label.contains('_')) proxy->settings()->setProperty(PresetNameProperty,label);
    else proxy->settings()->removeProperty(PresetNameProperty);
    const QDir directory(server->saveLocation());
    const QImage icon = swatch(proxy,provider,fg,200,200);
    if (saved && localPreset(saved)) {
        const auto previous = saved->clone().dynamicCast<KisPaintOpPreset>();
        saved->setSettings(proxy->settings());
        saved->setImage(icon);
        if (!server->updateResource(saved)) {
            saved->setSettings(previous->settings());
            saved->setImage(previous->image());
            saved->setDirty(previous->isDirty());
            throw Error{-32003,"Could not update brush preset"};
        }
    } else {
        saved = proxy;
        saved->setResourceId(-1);
        saved->setVersion(-1);
        saved->setMD5Sum({});
        saved->setName(label);
        saved->setFilename(presetFilename(label,directory));
        saved->setImage(icon);
        require(server->addResource(saved,true), -32003, "Could not save brush preset");
    }
    const auto file = directory.absoluteFilePath(saved->filename());
    require(QFileInfo(file).isFile(), -32003, "Saved preset file unavailable");
    saved = server->resource({}, saved->filename(), saved->name());
    require(saved && saved->valid(), -32003, "Saved preset unavailable");
    if (v && p["activate"].toBool(true)) m_main->viewManager()->paintOpBox()->resourceSelected(saved);
    return {{"ok",true},{"preset_name",presetDisplayName(saved)},{"paintop_id",saved->paintOp().id()},
            {"file_path",file},{"brush",brushInfoFromPreset(saved)}};
}
}
