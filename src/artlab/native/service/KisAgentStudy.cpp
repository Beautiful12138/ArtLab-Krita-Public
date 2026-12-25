// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentWorkspace.h"
#include "KisAgentLayerGeometry.h"
#include "KisAgentStudyViews.h"
#include "KisDocument.h"
#include "KisView.h"
#include "kis_image.h"
#include "kis_mask.h"
#include "kis_paint_device.h"
#include <QUuid>
#include <QPainter>
#include <cstring>
#include <new>

namespace KisAgent {
namespace {
constexpr qint64 maxBytes = 256LL * 1024 * 1024;
constexpr int maxReferences = 4;

// The views are display aids. Compare all four channels at the native
// resolution before any resampling, grayscale conversion or mirroring.
qint64 comparePixels(const QImage &before, const QImage &current, QRect &changed)
{
    qint64 total = 0;
    for (int y = 0; y < current.height(); ++y) {
        const auto *a = reinterpret_cast<const QRgb *>(before.constScanLine(y));
        const auto *b = reinterpret_cast<const QRgb *>(current.constScanLine(y));
        if (!std::memcmp(a, b, size_t(current.width()) * sizeof(QRgb))) continue;
        int left = current.width(), right = -1;
        for (int x = 0; x < current.width(); ++x) {
            if (a[x] == b[x]) continue;
            ++total;
            left = qMin(x, left);
            right = x;
        }
        changed |= QRect(left, y, right - left + 1, 1);
    }
    return total;
}

QImage focusPreview(const QImage &source, int limit)
{
    const int side = qMax(source.width(), source.height());
    if (side <= limit) return source;
    const double scale = double(limit) / side;
    return source.scaled(qMax(1, qRound(source.width() * scale)), qMax(1, qRound(source.height() * scale)),
                         Qt::IgnoreAspectRatio, Qt::SmoothTransformation);
}

}

QJsonObject Workspace::focus(const QJsonObject &p)
{
    flushCanvas();
    auto *v = view();
    const auto image = v->image();
    require(!pixelState(), -32003, "Focus requires paint mode");
    const auto owner = m_foreground ? p["binding"].toString() : p["session_id"].toString("default");
    const auto action = p["action"].toString();
    const bool setting = action == "set", summary = p["summary_only"].toBool();
    const Focus *baseline = nullptr;
    QList<QRect> areas;
    if (setting) {
        qint64 total = 0;
        for (const auto &value : p["regions"].toArray()) {
            const auto rect = value.toObject();
            const auto area = cropArea(image->size(), rect);
            require(area.width() == rect["width"].toInt() && area.height() == rect["height"].toInt(),
                    -32602, "Keep all focus regions inside the canvas");
            total += qint64(area.width()) * area.height();
            require(total <= 4LL * 1024 * 1024, -32602, "Reduce focus regions to 4 Mi pixels total");
            areas.append(area);
        }
    } else {
        for (const auto &item : std::as_const(m_focus)) {
            if (item.id == p["focus_id"].toString() && item.owner == owner &&
                item.document == v->document() && item.generation == m_documentGeneration &&
                item.size == image->size()) {
                baseline = &item;
                break;
            }
        }
        require(baseline, -32003, "Focus unavailable for this session or document. Set regions again");
        if (action == "clear") {
            m_focus.removeIf([&](const Focus &entry) { return entry.owner == owner; });
            return {{"cleared", true}};
        }
        areas = baseline->areas;
    }
    const int limit = p["max_side"].toInt(512);
    QJsonObject result{{"document_generation", m_documentGeneration}, {"frame_revision", m_frameRevision},
                       {"canvas_width", image->width()}, {"canvas_height", image->height()}};
    if (baseline) result["reference_revision"] = baseline->revision;
    QJsonArray regions, panels;
    QList<QImage> current;
    struct Panel { QImage pixels; QPoint pos; };
    QList<Panel> tiles;
    int width = 0, height = 0, row = 0;
    auto add = [&](const QString &source, int index, const QImage &pixels, int x) {
        require(!pixels.isNull(), -32003, "Cannot render focus preview");
        const QRect rect(QPoint(x, row), pixels.size());
        QJsonObject item{{"source", source}, {"rect", paintBounds(rect)},
                         {"area", paintBounds(index < 0 ? image->bounds() : areas[index])}};
        if (index >= 0) item["region"] = index;
        panels.append(item);
        tiles.append({pixels, rect.topLeft()});
        width = qMax(width, rect.right() + 1);
        height = qMax(height, rect.bottom() + 1);
    };
    const auto projection = image->projection();
    int offset = 0;
    if (!summary) {
        require(qint64(image->width()) * image->height() <= maxBytes / 4, -32003,
                "Use summary_only on canvases over 64 Mi pixels");
        add("overview", -1, focusPreview(projection->convertToQImage(nullptr, image->bounds()), limit), 0);
        offset = width + 4;
    }
    for (int i = 0; i < areas.size(); ++i) {
        const auto area = areas[i];
        const auto pixels = projection->convertToQImage(nullptr, area).convertToFormat(QImage::Format_RGBA8888);
        require(!pixels.isNull(), -32003, "Cannot read focus region");
        current.append(pixels);
        QJsonObject stats{{"area", paintBounds(area)}};
        if (baseline) {
            QRect changed;
            const auto count = comparePixels(baseline->pixels[i], pixels, changed);
            stats["changed_pixels"] = count;
            stats["changed_bounds"] = paintBounds(changed.translated(area.topLeft()));
        }
        regions.append(stats);
        if (summary) continue;
        const auto preview = focusPreview(pixels, limit);
        const int stride = preview.width() + 4;
        if (baseline) {
            const auto &before = baseline->pixels[i];
            auto diff = pixels.copy();
            require(!diff.isNull(), -32003, "Cannot allocate focus difference");
            studyDifference(diff, before, QPoint());
            add("before", i, focusPreview(before, limit), offset);
            add("current", i, preview, offset + stride);
            add("difference", i, focusPreview(diff, limit), offset + stride * 2);
        } else {
            add("current", i, preview, offset);
        }
        row += preview.height() + 4;
    }
    result["regions"] = regions;
    if (!summary) {
        QImage board(width, height, QImage::Format_RGBA8888);
        require(!board.isNull(), -32003, "Cannot allocate focus preview");
        board.fill(Qt::transparent);
        QPainter painter(&board);
        painter.setCompositionMode(QPainter::CompositionMode_Source);
        for (const auto &tile : std::as_const(tiles)) painter.drawImage(tile.pos, tile.pixels);
        painter.end();
        const auto png = pngBlock(board);
        for (auto it = png.constBegin(); it != png.constEnd(); ++it) result[it.key()] = it.value();
        result["panels"] = panels;
    } else result["summary_only"] = true;
    if (action == "look") {
        result["focus_id"] = baseline->id;
    } else {
        // Replace only after every crop and the requested output have succeeded.
        const auto id = QUuid::createUuid().toString(QUuid::Id128);
        m_focus.removeIf([&](const Focus &entry) { return entry.owner == owner; });
        if (m_focus.size() >= 4) m_focus.removeFirst();
        m_focus.append(Focus{id, owner, v->document(), m_documentGeneration, m_frameRevision,
                             image->size(), areas, current});
        result["focus_id"] = id;
    }
    return result;
}

QJsonObject Workspace::study(const QJsonObject &p)
try
{
    flushCanvas();
    auto *v = view();
    const auto image = v->image();
    validateStudyOverrides(image, p["views"].toArray(), bool(pixelState()));
    const auto owner = m_foreground ? p["binding"].toString() : p["session_id"].toString("default");
    QString layer;
    if (p.contains("layer_name")) {
        const auto node = namedLayer(image, p["layer_name"].toString());
        require(!qobject_cast<const KisMask *>(node.data()), -32003, "Study the parent layer of a mask");
        layer = node->uuid().toString();
    }
    QRect area = cropArea(image->size(), p["crop_rect"].toObject());
    QImage before;
    qint64 referenceRevision = 0;
    if (p.contains("compare_to")) {
        for (const auto &ref : std::as_const(m_references)) {
            if (ref.id != p["compare_to"].toString() || ref.document != v->document() ||
                ref.generation != m_documentGeneration || ref.owner != owner || ref.layer != layer) continue;
            if (!p.contains("crop_rect")) area = ref.area;
            require(image->bounds().contains(area) && ref.area.contains(area), -32003,
                    "The requested area lies outside the reference");
            before = area == ref.area ? ref.pixels : ref.pixels.copy(area.translated(-ref.area.topLeft()));
            referenceRevision = ref.revision;
            break;
        }
        require(!before.isNull(), -32003, "Reference unavailable for this document, session or layer");
    }
    require(qint64(area.width()) * area.height() <= maxBytes / 4, -32602,
            "Study source exceeds 256 MiB. Supply a smaller crop");
    const auto device = observationDevice(image, p, area);
    const auto current = device->convertToQImage(nullptr, area).convertToFormat(QImage::Format_RGBA8888);
    require(!current.isNull(), -32003, "Could not read the current canvas");
    QRect changed;
    const qint64 count = before.isNull() ? 0 : comparePixels(before, current, changed);
    if (count) changed.translate(area.topLeft());
    auto result = renderStudyViews(image, current, before, area, changed, p);
    result["area"] = paintBounds(area);
    result["canvas_width"] = image->width();
    result["canvas_height"] = image->height();
    result["document_generation"] = m_documentGeneration;
    result["frame_revision"] = m_frameRevision;
    if (!layer.isEmpty()) result["layer_uuid"] = layer;
    if (!before.isNull()) {
        result["reference_revision"] = referenceRevision;
        result["changed_pixels"] = count;
        result["changed_bounds"] = paintBounds(changed);
    }
    // Insert only after rendering succeeds. A failed request cannot evict
    // a good reference, and a document switch cannot resurrect an old one.
    if (p["remember"].toBool()) {
        qint64 bytes = current.sizeInBytes();
        for (const auto &ref : std::as_const(m_references)) bytes += ref.pixels.sizeInBytes();
        while (!m_references.isEmpty() && (bytes > maxBytes || m_references.size() >= maxReferences)) {
            bytes -= m_references.front().pixels.sizeInBytes();
            m_references.removeFirst();
        }
        const auto id = QUuid::createUuid().toString(QUuid::Id128);
        m_references.append(StudyReference{id, owner, layer, v->document(), m_documentGeneration,
                                           m_frameRevision, area, current});
        result["reference_id"] = id;
    }
    return result;
} catch (const std::bad_alloc &) {
    throw Error{-32003, "Insufficient memory for canvas study"};
}
}
