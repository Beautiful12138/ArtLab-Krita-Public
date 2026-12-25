// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentTileHistory.h"
#include "KisAgentFilterMask.h"
#include "KisAgentWorkspace.h"
#include "engine/KisAgentTileChanges.h"
#include "KisRegion.h"
#include "KisView.h"
#include "KoColorProfile.h"
#include "KoColorSpaceRegistry.h"
#include "kis_filter_mask.h"
#include "kis_group_layer.h"
#include "kis_image.h"
#include "kis_paint_layer.h"
#include "kis_paint_device.h"
#include "kis_pixel_selection.h"
#include "kis_selection.h"
#include "kis_selection_mask.h"
#include "kis_transparency_mask.h"
#include <QDir>
#include <QElapsedTimer>
#include <QUuid>

namespace KisAgent {
namespace {
constexpr int edge = 64;

// region() contains materialized tiles in image coordinates, including
// tiles beyond the canvas boundary.
QSet<QPoint> existingTiles(const KisPaintDevice *device)
{
    QSet<QPoint> result;
    const auto rects = device->region().rects();
    for (auto rect : rects) {
        rect.translate(-device->x(), -device->y());
        for (int y = rect.top(); y <= rect.bottom(); y += edge)
            for (int x = rect.left(); x <= rect.right(); x += edge)
                result.insert({x / edge, y / edge});
    }
    return result;
}

QString colorBytes(const KoColor &color)
{
    return QString::fromLatin1(QByteArray(reinterpret_cast<const char *>(color.data()), 4).toHex());
}

QJsonArray flags(const QBitArray &bits)
{
    QJsonArray result;
    for (int i = 0; i < bits.size(); ++i) result.append(bits.testBit(i));
    return result;
}

KisPixelSelectionSP alphaDevice(KisMask *mask)
{
    const auto selection = mask->selection();
    return selection && !selection->hasShapeSelection() ? selection->pixelSelection() : KisPixelSelectionSP();
}
}

TileHistory::TileHistory(const QString &directoryOrPath, const QString &resumeDigest)
    : m_store(resumeDigest.isEmpty()
                  ? QDir(directoryOrPath).filePath(QUuid::createUuid().toString(QUuid::WithoutBraces) + ".artlab")
                  : directoryOrPath, resumeDigest)
    , m_sessionId(QUuid::createUuid().toString(QUuid::Id128))
    , m_resumeDigest(resumeDigest)
    , m_nextStep(m_store.firstStep())
{
}

QJsonObject TileHistory::status() const
{
    auto result = m_store.status();
    result["session_id"] = m_sessionId;
    result["first_step"] = m_store.firstStep();
    result["queued_step"] = m_nextStep - 1;
    return result;
}

void TileHistory::recordProject(const QByteArray &digest, QJsonObject &result)
{
    const auto hash = QString::fromLatin1(digest.toHex());
    const bool queued = m_nextStep && digest.size() == 32 && m_store.recordSave(hash, m_nextStep - 1);
    result["history_save"] = QJsonObject{{"queued", queued}, {"step", m_nextStep - 1},
                                          {"sha256", hash}, {"session_id", m_sessionId}};
}

bool TileHistory::editsImage(const QString &method)
{
    return method == "input.stroke" || method.startsWith("history.") ||
           (method.startsWith("layer.") && method != "layer.list" && method != "layer.blend_modes" &&
            method != "layer.filter_preview") ||
           (method.startsWith("selection.") && method != "selection.info" && method != "selection.preview");
}

bool TileHistory::supports(KisImageSP image)
{
    if (!image) return false;
    const auto *cs = image->colorSpace();
    auto *registry = KoColorSpaceRegistry::instance();
    if (!cs || cs->id() != registry->rgb8()->id() || !cs->profile()) return false;
    const auto *registered = registry->rgb8(cs->profile()->name());
    if (!registered || !(*registered == *cs)) return false;
    QSet<QUuid> ids;
    bool hasPaint = false;
    for (auto node : layersOf(image->root())) {
        if (node->isAnimated() || node->name().isEmpty() || node->uuid().isNull() ||
            ids.contains(node->uuid())) return false;
        ids.insert(node->uuid());
        if (auto *layer = qobject_cast<KisLayer *>(node.data())) {
            if (layer->layerStyle() || !validBlend(layer->compositeOpId(), cs)) return false;
            if (auto *paint = qobject_cast<KisPaintLayer *>(layer)) {
                if (!paint->paintDevice() || !(*paint->paintDevice()->colorSpace() == *cs)) return false;
                hasPaint = true;
            } else if (!qobject_cast<KisGroupLayer *>(layer)) return false;
        } else if (auto *mask = qobject_cast<KisMask *>(node.data())) {
            const auto device = alphaDevice(mask);
            if (!device || device->pixelSize() != 1) return false;
            if (auto *filter = qobject_cast<KisFilterMask *>(mask)) {
                if (serializeFilterMask(filter).isEmpty()) return false;
            } else if (!qobject_cast<KisSelectionMask *>(mask) && !qobject_cast<KisTransparencyMask *>(mask)) {
                return false;
            }
        } else return false;
    }
    return hasPaint;
}

void TileHistory::check() const
{
    const auto error = m_store.error();
    require(error.isEmpty(), -32004, "History unavailable. Save the document before continuing: " + error);
}

void TileHistory::checkUpdate() const
{
    // An in-place replacement must never race a failed pixel commit. Do not
    // block the UI (or takeover) waiting for the writer to catch up.
    const auto step = m_store.status()["committed_step"].toInteger(-1);
    check();
    require(m_nextStep && step == m_nextStep - 1, -32004,
            "History still committing. Retry the save when pending_frames is zero");
}

void TileHistory::finish()
{
    m_store.finish();
    if (!m_store.error().isEmpty()) qWarning() << "Incomplete ArtLab history:" << m_store.error();
}

void TileHistory::captureEdit(KisView *view, const QString &method, const QJsonObject &params,
                              QJsonObject &result, KisAgentTileChanges *changes, qint64 setupNs)
{
    const auto step = m_nextStep;
    if (method == "input.stroke" || method == "layer.fill")
        result["mark_id"] = QUuid::createUuid().toString(QUuid::Id128);
    capture(view, method, params, result, changes, setupNs);
    // The receipt identifies a queued event. Only the SQLite reader can confirm its commit.
    if (m_nextStep == step) result.remove("mark_id");
}

void TileHistory::capture(KisView *view, const QString &method, const QJsonObject &params,
                          const QJsonObject &result, KisAgentTileChanges *changes, qint64 setupNs)
{
    QElapsedTimer elapsed;
    elapsed.start();
    if (method.startsWith("history.") && !result["undone"].toInt() && !result["redone"].toInt()) return;
    if (!m_store.error().isEmpty()) return;
    if (changes && !changes->isActive()) {
        m_store.invalidate("Tile collection failed");
        return;
    }

    HistoryFrame frame;
    // A handoff may replace devices without a transaction. The writer must
    // discard all old references, including now-absent transparent tiles.
    frame.fullSnapshot = !changes;
    const auto image = view->image();
    if (frame.fullSnapshot && !supports(image)) {
        m_store.invalidate("Unsupported document for layered history");
        return;
    }
    const auto nodes = layersOf(image->root());
    auto layers = layerList(view);
    QSet<QString> present;
    QHash<QString, QSet<QPoint>> alphaTiles;
    for (qsizetype i = 0; i < nodes.size(); ++i) {
        auto node = nodes[i];
        const QString id = node->uuid().toString(QUuid::WithoutBraces);
        auto layer = layers.at(i).toObject();
        layer["uuid"] = id;
        if (auto *base = qobject_cast<KisLayer *>(node.data())) {
            if (!base->channelFlags().isEmpty()) layer["channel_flags"] = flags(base->channelFlags());
        }
        if (auto *paint = qobject_cast<KisPaintLayer *>(node.data())) {
            const auto device = node->paintDevice();
            if (!device || device->pixelSize() != 4 || present.contains(id)) {
                m_store.invalidate("Expected distinct RGBA8 paint layers");
                return;
            }
            present.insert(id);
            layer["x"] = device->x();
            layer["y"] = device->y();
            layer["default_pixel"] = colorBytes(device->defaultPixel());
            if (!paint->channelLockFlags().isEmpty()) layer["channel_locks"] = flags(paint->channelLockFlags());
            const auto tiles = changes && m_layers.contains(id)
                ? changes->take(device.data()) : existingTiles(device.data());
            for (const QPoint &index : tiles) {
                frame.tiles.append(HistoryTile{id, index, KisAgentTileChanges::read(device.data(), index)});
            }
        } else if (auto *group = qobject_cast<KisGroupLayer *>(node.data())) {
            if (group->passThroughMode()) layer["pass_through"] = true;
        } else if (auto *mask = qobject_cast<KisMask *>(node.data())) {
            const auto device = alphaDevice(mask);
            if (!device || device->pixelSize() != 1 || present.contains(id)) {
                m_store.invalidate("Expected a distinct static raster mask");
                return;
            }
            if (auto *selection = qobject_cast<KisSelectionMask *>(mask)) {
                layer["mask_active"] = selection->active();
            } else if (auto *filter = qobject_cast<KisFilterMask *>(mask)) {
                const auto settings = serializeFilterMask(filter);
                if (settings.isEmpty()) {
                    m_store.invalidate("Unsupported filter mask");
                    return;
                }
                layer["filter_settings"] = settings;
            } else if (!qobject_cast<KisTransparencyMask *>(mask)) {
                m_store.invalidate("Unsupported mask type in tile history");
                return;
            }
            present.insert(id);
            layer["x"] = device->x();
            layer["y"] = device->y();
            layer["alpha_default"] = int(device->defaultPixel().data()[0]);
            // Strokes target paint layers, never the global selection or a
            // mask. Other commands can replace an entire A8 device without
            // opening a transaction (notably selection changes and undo).
            const auto previous = m_alphaTiles.value(id);
            if (changes && method == "input.stroke" && m_alphaTiles.contains(id)) {
                alphaTiles.insert(id, previous);
            } else {
                const auto tiles = existingTiles(device.data());
                for (const QPoint &index : tiles)
                    frame.tiles.append(HistoryTile{id, index, KisAgentTileChanges::read(device.data(), index)});
                if (!frame.fullSnapshot) {
                    for (const QPoint &index : previous)
                        if (!tiles.contains(index)) frame.tiles.append(HistoryTile{id, index, {}});
                }
                alphaTiles.insert(id, tiles);
            }
        } else {
            m_store.invalidate("Unsupported layer type in tile history");
            return;
        }
        layers[i] = layer;
    }

    auto arguments = params;
    arguments.remove("session_id");
    arguments.remove("binding");
    arguments.remove("return_canvas");
    // A restored document starts a self-contained history. Never make opening
    // its first frame depend on a second file or a prior session's paths.
    if (method == "document.open") {
        const auto info = result["document"].toObject();
        arguments = {{"name", info["name"].toString().isEmpty() ? QString("Untitled") : info["name"].toString()},
                     {"width", image->width()}, {"height", image->height()},
                     {"resolution_ppi", image->xRes() * 72.0}};
    }
    const bool continuation = method == "document.open" && !m_resumeDigest.isEmpty();
    const auto event = method == "document.open"
        ? (continuation ? QStringLiteral("session.begin") : QStringLiteral("document.create")) : method;
    frame.metadata = {{"method", event},
                      {"params", arguments}, {"layers", layers},
                      {"width", image->width()}, {"height", image->height()}};
    frame.metadata["profile"] = image->colorSpace()->profile()->name();
    if (m_nextStep == m_store.firstStep()) {
        frame.metadata["session_id"] = m_sessionId;
        if (continuation) {
            frame.metadata["parent_step"] = m_nextStep - 1;
            frame.metadata["kra_sha256"] = m_resumeDigest;
        }
    }
    if (method == "input.stroke" && result.contains("_artlab_brush")) {
        frame.metadata["brush"] = result["_artlab_brush"];
        const auto blobs = result["_artlab_resources"].toObject();
        for (auto i = blobs.begin(); i != blobs.end(); ++i) {
            const auto data = QByteArray::fromBase64(i.value().toString().toLatin1());
            frame.resources.insert(QByteArray::fromHex(i.key().toLatin1()), data);
        }
    }
    if (result.contains("mark_id")) {
        frame.metadata["mark_id"] = result["mark_id"];
        frame.metadata["mark_layer"] = QUuid(result["layer_uuid"].toString()).toString(QUuid::WithoutBraces);
    }
    frame.metadata["background"] = colorBytes(image->defaultProjectionColor());
    frame.metadata["x_resolution"] = image->xRes();
    frame.metadata["y_resolution"] = image->yRes();
    if (frame.fullSnapshot) m_snapshotStep = m_nextStep;
    // A later reference-only checkpoint can inherit new canvas dimensions
    // only from an actual full snapshot, never from a partial edit.
    frame.metadata["snapshot_step"] = m_snapshotStep;
    if (frame.fullSnapshot) frame.metadata["full_snapshot"] = true;
    if (method == "document.open" && params.contains("history_step"))
        frame.metadata["source_step"] = params["history_step"];
    if (method.startsWith("history.")) frame.metadata["history"] = result;
    // Retain the bounding box for quick inspection. Coverage lives in A8 tiles.
    if (const auto selection = image->globalSelection()) {
        const QRect rect = selection->selectedExactRect();
        frame.metadata["selection"] = QJsonArray{rect.x(), rect.y(), rect.width(), rect.height()};
    }
    frame.paintLayers = present;
    frame.captureNs = setupNs + elapsed.nsecsElapsed() + (changes ? changes->collectionNs() : 0);
    if (m_store.append(std::move(frame))) {
        ++m_nextStep;
        m_layers = std::move(present);
        m_alphaTiles = std::move(alphaTiles);
    } else qWarning() << "ArtLab history append failed:" << m_store.error();
}
}
