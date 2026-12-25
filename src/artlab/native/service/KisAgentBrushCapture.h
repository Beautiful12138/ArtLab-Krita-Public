// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "KisAgentWorkspace.h"
#include "engine/KisAgentStrokeSeeds.h"
#include "kis_canvas_resource_provider.h"
#include "kis_image.h"
#include "kis_paintop_preset.h"
#include "kis_paintop_settings.h"
#include "kis_resources_snapshot.h"
#include "kis_selection.h"
#include <KoColorProfile.h>
#include <KoResourceLoadResult.h>
#include <QBuffer>
#include <QCryptographicHash>
#include <QJsonDocument>

namespace KisAgent {
// Private to Workspace::stroke. The history writer consumes these two fields
// locally. Do not add them to proofs, recording prefixes or public replies.
class BrushCapture
{
    static constexpr qsizetype budget = 16 * 1024 * 1024;
    class ExportBuffer : public QBuffer {
    public:
        bool overflow = false;
        bool seek(qint64 offset) override
        {
            if (offset <= budget) return QBuffer::seek(offset);
            overflow = true;
            return false;
        }
        qint64 writeData(const char *data, qint64 length) override
        {
            if (length <= budget - pos()) return QBuffer::writeData(data, length);
            overflow = true;
            return -1;
        }
    };
    QCache<QString, QByteArray> &exports;
    const QJsonObject &request;
    const bool displayOnly;
    QJsonObject info, resources;
    qsizetype remaining = budget;

    QString store(const QByteArray &bytes)
    {
        if (bytes.isEmpty() || bytes.size() > budget) return {};
        const auto hash = QString::fromLatin1(QCryptographicHash::hash(bytes, QCryptographicHash::Sha256).toHex());
        if (resources.contains(hash)) return hash;
        if (bytes.size() > remaining) return {};
        remaining -= bytes.size();
        resources.insert(hash, QString::fromLatin1(bytes.toBase64()));
        return hash;
    }

    QByteArray exportLink(const KoResourceLoadResult &link)
    {
        if (link.type() == KoResourceLoadResult::EmbeddedResource) return link.embeddedResource().data();
        const auto resource = link.resource();
        if (!resource || !resource->isSerializable()) return {};
        QString key;
        const auto signature = resource->md5Sum(false);
        if (!resource->isDirty() && resource->resourceId() >= 0 && !signature.isEmpty()) {
            key = QString("%1/%2/%3").arg(resource->resourceId()).arg(resource->version()).arg(signature);
            if (const auto *cached = exports.object(key)) return *cached;
        }
        // Never call saveToDevice on a live resource. A serializer may mutate it.
        ExportBuffer buffer;
        const auto copy = resource->clone();
        if (!copy || !buffer.open(QIODevice::WriteOnly) || !copy->saveToDevice(&buffer) || buffer.overflow) return {};
        const auto bytes = buffer.data();
        if (!key.isEmpty() && !bytes.isEmpty() && bytes.size() <= exports.maxCost())
            exports.insert(key, new QByteArray(bytes), bytes.size());
        return bytes;
    }

    static QJsonObject nativeColor(const KoColor &color)
    {
        const auto *space = color.colorSpace();
        const auto raw = QByteArray::fromRawData(reinterpret_cast<const char *>(color.data()), space->pixelSize());
        return {{"space", space->id()}, {"profile", space->profile() ? space->profile()->name() : QString()},
                {"bytes", QString::fromLatin1(raw.toHex())}};
    }

public:
    BrushCapture(QCache<QString, QByteArray> &cache, const QJsonObject &params, bool forDisplayOnly = false)
        : exports(cache), request(params), displayOnly(forDisplayOnly) {}

    void resolve(const KisResourcesSnapshotSP &snapshot, KisCanvasResourceProvider *provider,
                 const QJsonArray &points, double elapsed, bool eraser)
    {
        // Record the exact detached settings passed to FreehandStrokeStrategy.
        // A name lookup can resolve another revision of the preset. Serializing
        // the preset itself also strips disabled texture properties in-place.
        const auto preset = snapshot->currentPaintOpPreset();
        const auto settings = preset->settings();
        const auto fg = snapshot->currentFgColor();
        if (displayOnly) {
            // No history: keep inherited brush settings for the local viewer
            // without recording or serializing any preset or canvas resources.
            info = {{"preset_name", presetDisplayName(preset)}, {"size", settings->paintOpSize()},
                    {"opacity", snapshot->opacity()}, {"blend_mode", snapshot->compositeOpId()},
                    {"eraser", eraser}, {"color", hexColor(fg.toQColor())}};
            return;
        }
        const auto engine = preset->paintOp().id();
        const auto selection = snapshot->activeSelection();
        const auto axes = snapshot->image()->mirrorAxesCenter();
        const auto mask = snapshot->channelLockFlags();
        QJsonArray flags;
        for (int i = 0; i < mask.size(); ++i) flags.append(mask.testBit(i));
        info = {{"dispatch_mode", "engine_stroke"}, {"capture", "partial"},
                {"preset_name", presetDisplayName(preset)}, {"paintop_id", engine},
                // paintOpFlow() can write GUI locked properties back into the
                // settings. Read the actual paint engine key without that proxy.
                {"size", settings->paintOpSize()}, {"flow", settings->getDouble("FlowValue", 1.0)},
                {"opacity", snapshot->opacity()}, {"blend_mode", snapshot->compositeOpId()},
                {"eraser", eraser}, {"color", hexColor(fg.toQColor())},
                {"foreground", nativeColor(fg)}, {"background", nativeColor(snapshot->currentBgColor())},
                {"channel_flags", flags}, {"selection", bool(selection)},
                {"selection_scope", !selection ? "none" : selection == snapshot->image()->globalSelection() ? "global" : "local"},
                {"mirror_horizontal", provider->mirrorHorizontal()}, {"mirror_vertical", provider->mirrorVertical()},
                {"mirror_center_relative", QJsonArray{axes.x(), axes.y()}}, {"zoom", snapshot->effectiveZoom()},
                {"sample_count", qint64(points.size())}, {"duration_ms", elapsed},
                {"read_scope", engine == "paintbrush" ? "target" : "unknown"}};
        if (request.contains("dynamics")) info["dynamics"] = request.value("dynamics");

        bool complete = true;
        const auto xml = store(settings->toXML().toUtf8());
        if (xml.isEmpty()) complete = false;
        else {
            info["preset_sha256"] = xml;
            info["preset_format"] = "krita-settings-xml";
        }
        if (points == request.value("points").toArray()) info["sample_source"] = "params";
        else {
            // Expanded taper, smoothing and speed samples can be much larger
            // than the caller's path. Do not put them into the event header.
            const auto key = points.size() <= 65536 ? store(QJsonDocument(points).toJson(QJsonDocument::Compact)) : QString();
            info["sample_source"] = key.isEmpty() ? "unavailable" : "json";
            if (key.isEmpty()) complete = false;
            else info["samples_sha256"] = key;
        }
        QJsonArray links;
        for (const auto &link : preset->linkedResources(preset->resourcesInterface())) {
            const auto signature = link.signature();
            QJsonObject entry{{"type", signature.type}, {"filename", signature.filename}, {"name", signature.name}};
            const auto key = store(exportLink(link));
            if (key.isEmpty()) complete = false;
            else entry["sha256"] = key;
            links.append(entry);
        }
        if (!links.isEmpty()) info["links"] = links;
        const auto source = settings->getString("ColorSource/Type", "plain");
        info["color_source"] = source;
        if (source != "plain" || !preset->requiredCanvasResources().isEmpty()) {
            // Gradients, canvas patterns etc. can be supplied independently of
            // the preset's linked resources. Do not promise a closed recipe.
            info["canvas_resources"] = true;
            complete = false;
        }
        if (complete && engine == "paintbrush") info["capture"] = "resolved";
    }

    void attach(QJsonObject &result, bool foreground, bool tablet = false)
    {
        if (info.isEmpty()) info = {{"dispatch_mode", tablet ? "gui_tablet" : "engine_stroke"},
                                    {"capture", "unavailable"}, {"read_scope", "unknown"}};
        // This hook observes the two random sources in the serialized
        // offscreen service only. Plugin RNGs and dab scheduling can differ.
        info["deterministic"] = false;
        info["seed_mode"] = "native_unobserved";
        if (!foreground && !tablet) {
            info["seed_mode"] = KisAgentStrokeSeeds::ordered() ? "replay" : "captured";
            info["dab_seed"] = qint64(KisAgentStrokeSeeds::dab());
            info["stroke_seed"] = qint64(KisAgentStrokeSeeds::stroke());
        }
        info["resource_sha256"] = QJsonArray::fromStringList(resources.keys());
        result["_artlab_brush"] = info;
        result["_artlab_resources"] = resources;
    }
};
}
