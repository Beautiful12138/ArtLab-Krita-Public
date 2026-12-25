// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentWorkspace.h"
#include "KisAgentFilterMask.h"
#include "KisAgentLayerGeometry.h"
#include "KisAgentStudyViews.h"
#include "KisView.h"
#include "kis_image.h"
#include "kis_filter_mask.h"
#include "kis_group_layer.h"
#include "kis_mask.h"
#include "kis_memory_statistics_server.h"
#include "kis_painter.h"
#include "kis_paint_device.h"
#include "kis_paint_layer.h"
#include "kis_selection.h"
#include "kis_selection_mask.h"
#include "kis_transparency_mask.h"
#include <QBuffer>
#include <QPainter>
#include <QDir>
#include <QFileInfo>
#include <QSaveFile>
#include <array>
#include <cstring>
#include <new>

namespace KisAgent {
QJsonObject pngBlock(const QImage &image)
{
    QByteArray bytes;
    QBuffer buffer(&bytes);
    buffer.open(QIODevice::WriteOnly);
    require(image.save(&buffer, "PNG"), -32003, "PNG encoding failed");
    return {{"mimeType","image/png"},{"base64",QString::fromLatin1(bytes.toBase64())},
            {"width",image.width()},{"height",image.height()}};
}

QString savePng(const QImage &image, const QString &path)
{
    const QFileInfo file(path);
    QSaveFile out(file.absoluteFilePath());
    require(file.absoluteDir().mkpath(".") && out.open(QIODevice::WriteOnly) && image.save(&out, "PNG") && out.commit(),
            -32003, "Could not write " + file.absoluteFilePath());
    return file.absoluteFilePath();
}

QRect cropArea(QSize size, const QJsonObject &rect, int unit, bool grid)
{
    if (rect.isEmpty()) return QRect(QPoint(0,0), size);
    const qint64 x = qint64(rect[grid ? "gx" : "x"].toInt()) * unit;
    const qint64 y = qint64(rect[grid ? "gy" : "y"].toInt()) * unit;
    const qint64 right = qMin<qint64>(size.width(), x + qint64(rect[grid ? "gwidth" : "width"].toInt()) * unit);
    const qint64 bottom = qMin<qint64>(size.height(), y + qint64(rect[grid ? "gheight" : "height"].toInt()) * unit);
    const auto left = qMax<qint64>(0,x), top = qMax<qint64>(0,y);
    require(right > left && bottom > top, -32602, "Crop is outside the canvas");
    return QRect(left,top,right-left,bottom-top);
}

namespace {
KisPaintDeviceSP renderNodeDevice(KisImageSP image, KisNodeSP node, const QRect &area);

void compositeNode(KisImageSP image, KisPaintDeviceSP into, KisNodeSP node, const QRect &area)
{
    auto source = renderNodeDevice(image, node, area);
    KisPainter painter(into);
    painter.setOpacityU8(node->opacity());
    painter.setCompositeOpId(node->compositeOpId());
    if (auto *layer = qobject_cast<KisLayer *>(node.data()); layer && layer->alphaChannelDisabled())
        painter.setChannelFlags(image->colorSpace()->channelFlags(true, false));
    painter.bitBlt(area.topLeft(), source, area);
}

KisPaintDeviceSP renderNodeDevice(KisImageSP image, KisNodeSP node, const QRect &area)
{
    // The raw paint device ignores transparency masks. Use the same masked
    // projection as the canvas before applying the layer's own opacity.
    if (auto *layer = qobject_cast<KisLayer *>(node.data()); layer && layer->hasEffectMasks()) {
        auto projection = layer->projection();
        require(bool(projection), -32003, "Layer has no masked projection");
        return projection;
    }
    if (auto device = node->paintDevice()) return device;
    if (qobject_cast<KisGroupLayer *>(node.data())) {
        KisPaintDeviceSP result = new KisPaintDevice(image->colorSpace());
        for (auto c = node->firstChild(); c; c = c->nextSibling())
            if (!c->isFakeNode() && !qobject_cast<KisMask *>(c.data())) compositeNode(image, result, c, area);
        return result;
    }
    auto projection = node->projection();
    require(bool(projection), -32003, "Layer has no paint device");
    return projection;
}

KisPaintDeviceSP compositeNodeSubset(KisImageSP image, const QList<KisNodeSP> &selected, const QRect &area)
{
    KisPaintDeviceSP result = new KisPaintDevice(image->colorSpace());
    const auto stack = layersOf(image->root());
    for (auto it = stack.crbegin(); it != stack.crend(); ++it) {
        if (!selected.contains(*it)) continue;
        auto parent = (*it)->parent();
        while (parent && !selected.contains(parent)) parent = parent->parent();
        if (!parent) compositeNode(image, result, *it, area);
    }
    return result;
}
}

KisPaintDeviceSP observationDevice(KisImageSP image, const QJsonObject &p, const QRect &area)
{
    if (p["layers"].isArray()) {
        KisNodeList selected;
        for (const auto &name : p["layers"].toArray()) {
            auto node = namedLayer(image, name.toString());
            require(!qobject_cast<KisMask *>(node.data()), -32003, "Select the parent layer to composite a mask");
            selected << node;
        }
        return compositeNodeSubset(image, selected, area);
    }
    if (p["layer_name"].isString()) return renderNodeDevice(image, namedLayer(image, p["layer_name"].toString()), area);
    return image->projection();
}

QJsonObject canvasHistogram(KisImageSP image, const QJsonObject &p)
{
    const int bins = p["bins"].toInt(16);
    require(bins == 16 || bins == 64 || bins == 256, -32602, "Expected 16, 64 or 256 bins");
    const auto area = cropArea(image->size(), p["crop_rect"].toObject());
    const qint64 count = qint64(area.width()) * area.height();
    require(count <= 64LL * 1024 * 1024, -32602, "Histogram exceeds 64 Mi pixels. Supply a smaller crop");

    // Convert like canvas.observe, before zoom or overlays. Bound both the
    // temporary group composite and the native-to-RGB conversion by tile.
    constexpr int edge = 512;
    std::array<int, 256> red{}, green{}, blue{}, luma{};
    int pixels = 0;
    for (int y = 0; y < area.height(); y += edge) {
        for (int x = 0; x < area.width(); x += edge) {
            const QRect tile(area.x() + x, area.y() + y, qMin(edge, area.width() - x), qMin(edge, area.height() - y));
            const auto device = observationDevice(image, p, tile);
            const auto block = device->convertToQImage(nullptr, tile).convertToFormat(QImage::Format_ARGB32);
            require(!block.isNull(), -32003, "Histogram read failed");
            for (int row = 0; row < block.height(); ++row) {
                const auto *line = reinterpret_cast<const QRgb *>(block.constScanLine(row));
                for (int col = 0; col < block.width(); ++col) {
                    const auto pixel = line[col];
                    if (!qAlpha(pixel)) continue;
                    ++pixels;
                    const int r = qRed(pixel), g = qGreen(pixel), b = qBlue(pixel);
                    ++red[r];
                    ++green[g];
                    ++blue[b];
                    ++luma[(2126 * r + 7152 * g + 722 * b + 5000) / 10000];
                }
            }
        }
    }
    auto channel = [bins](const std::array<int, 256> &values) {
        QJsonArray result;
        const int step = 256 / bins;
        for (int i = 0; i < 256; i += step) {
            int sum = 0;
            for (int j = i; j < i + step; ++j) sum += values[j];
            result.append(sum);
        }
        return result;
    };
    const QJsonObject bounds{{"x", area.x()}, {"y", area.y()}, {"width", area.width()}, {"height", area.height()}};
    return {{"bounds", bounds}, {"bins", bins}, {"pixels", pixels}, {"transparent", count - pixels},
            {"red", channel(red)}, {"green", channel(green)}, {"blue", channel(blue)}, {"luma", channel(luma)}};
}

namespace {
KisNodeList comparisonNodes(KisImageSP image)
{
    // clone(true) snapshots the entire graph, even for a one-pixel query.
    const auto nodes = layersOf(image->root());
    require(!image->isolationRootNode() && !image->wrapAroundModeActive() && !image->hasOverlaySelectionMask(),
            -32003, "Disable isolation, wrap-around and selection overlay before comparing layers");
    require(qint64(image->width()) * image->height() <= (64LL << 20) && nodes.size() <= 512,
            -32003, "Layer comparison requires a document of at most 64 Mi pixels and 512 nodes");
    for (auto node : nodes) {
        auto *paint = qobject_cast<KisPaintLayer *>(node.data());
        auto *group = qobject_cast<KisGroupLayer *>(node.data());
        auto *filter = qobject_cast<KisFilterMask *>(node.data());
        require(!node->isAnimated() && (paint || group || qobject_cast<KisTransparencyMask *>(node.data()) ||
                qobject_cast<KisSelectionMask *>(node.data()) || (filter && !serializeFilterMask(filter).isEmpty())),
                -32003, "Unsupported node for layer comparison: " + node->name());
        if (!paint && !group) continue;
        auto *layer = qobject_cast<KisLayer *>(node.data());
        require(!layer->layerStyle(), -32003, "Layer styles are unsupported for comparison");
    }
    const auto stats = KisMemoryStatisticsServer::instance()->fetchMemoryStatistics(image);
    require(stats.imageSize >= 0 && stats.imageSize <= (1LL << 30), -32003,
            "Layer comparison exceeds the 1 GiB document estimate");
    return nodes;
}

KisNodeList contributionStack(KisImageSP image, KisNodeSP target, const QRect &area)
{
    KisNodeList stack;
    for (const auto &node : comparisonNodes(image)) {
        const auto *layer = qobject_cast<const KisLayer *>(node.data());
        if (!layer) continue;
        if (node == target || qobject_cast<const KisGroupLayer *>(node.data()) ||
            layer->hasEffectMasks() || node->paintDevice()->extent().intersects(area))
            stack.append(node);
    }
    return stack;
}

QJsonObject contributionInfo(KisNodeSP node)
{
    const auto *layer = qobject_cast<KisLayer *>(node.data());
    const auto *group = qobject_cast<KisGroupLayer *>(node.data());
    return {{"name", node->name()}, {"uuid", node->uuid().toString()}, {"type", group ? "group" : "paint"},
            {"parent_uuid", node->parent()->parent() ? QJsonValue(node->parent()->uuid().toString()) : QJsonValue::Null},
            {"visible", node->visible()}, {"effective_visible", node->visible(true)}, {"opacity", node->opacity()/255.0},
            {"blend_mode", node->compositeOpId()}, {"inherit_alpha", layer->alphaChannelDisabled()},
            {"pass_through", group && group->passThroughMode()}, {"has_effect_masks", layer->hasEffectMasks()}};
}

QImage comparisonFrame(KisPaintDeviceSP device, const QRect &area, QImage::Format format = QImage::Format_ARGB32)
{
    require(bool(device), -32003, "Missing layer comparison device");
    const auto frame = device->convertToQImage(nullptr, area).convertToFormat(format);
    require(!frame.isNull() && frame.size() == area.size(), -32003, "Could not read layer comparison crop");
    return frame;
}

void refreshComparison(KisImageSP copy, const QRect &area)
{
    copy->refreshGraphAsync(copy->root(), area);
    copy->waitForDone();
}

// Always use the full native projection, including ancestor masks, alpha
// inheritance and sibling blend modes. No command enters the source graph.
KisImageSP comparisonCopy(KisImageSP image, const QRect &area, const QImage &current, const QPoint &offset = {})
{
    KisImageSP copy = image->clone(true);
    refreshComparison(copy, area);
    const auto frame = comparisonFrame(copy->projection(), area, current.format());
    // Study panels may cover only part of the reference. Compare the exact
    // 32-bit rows without allocating another full-resolution crop.
    require(current.rect().contains(QRect(offset, area.size())), -32003, "Invalid comparison crop");
    for (int y = 0; y < frame.height(); ++y) {
        const auto *original = current.constScanLine(y + offset.y()) + 4 * offset.x();
        if (std::memcmp(frame.constScanLine(y), original, size_t(frame.width()) * 4))
            throw Error{-32003, "The comparison copy could not reproduce the current crop"};
    }
    return copy;
}

void compareOnCopy(KisImageSP image, KisNodeSP target, const QRect &area, const QImage &current,
                   QImage &projected, QImage &without)
{
    const auto copy = comparisonCopy(image, area, current);
    auto probe = foregroundLayer(copy, target->uuid().toString());
    if (!target->visible(true)) {
        // Hidden nodes may have stale mask projections. Reveal only on the
        // copy for the target tile. Excluding this layer changes nothing.
        without = current;
        for (auto n = probe; n && n != copy->root(); n = n->parent())
            if (!n->visible()) n->setVisible(true, true);
        refreshComparison(copy, area);
        projected = comparisonFrame(probe->projection(), area);
    } else {
        projected = comparisonFrame(probe->projection(), area);
        probe->setVisible(false, true);
        refreshComparison(copy, area);
        without = comparisonFrame(copy->projection(), area);
    }
}

int contributionDelta(QRgb a, QRgb b)
{
    if (a == b || (!qAlpha(a) && !qAlpha(b))) return 0;
    // Count even a one-unit change. The display map boosts weak changes
    // while avoiding bright fringes due to RGB under transparent paint.
    a = qPremultiply(a);
    b = qPremultiply(b);
    const int delta = qMax(qMax(qAbs(qRed(a) - qRed(b)), qAbs(qGreen(a) - qGreen(b))),
                           qMax(qAbs(qBlue(a) - qBlue(b)), qAbs(qAlpha(a) - qAlpha(b))));
    return qBound(16, 4 * delta, 255);
}

QJsonObject contributionBoard(const std::array<QImage, 4> &frames, int limit)
{
    const QStringList labels{"current", "target", "without", "difference"};
    const auto size = frames.front().size();
    const double scale = qMin(1.0, double(limit) / qMax(size.width(), size.height()));
    const QSize tile(qMax(1, qRound(size.width()*scale)), qMax(1, qRound(size.height()*scale)));
    constexpr int gap = 4;
    QImage board(2 * tile.width() + gap, 2 * tile.height() + gap, QImage::Format_ARGB32);
    require(!board.isNull(), -32003, "Could not allocate layer comparison board");
    board.fill(Qt::transparent);
    QJsonArray layout;
    for (int i = 0; i < 4; ++i) {
        const int x = (i%2)*(tile.width()+gap), y = (i/2)*(tile.height()+gap);
        const auto panel = frames[i].scaled(tile, Qt::IgnoreAspectRatio, Qt::SmoothTransformation)
                               .convertToFormat(QImage::Format_ARGB32);
        require(!panel.isNull(), -32003, "Could not scale layer comparison panel");
        for (int j = 0; j < tile.height(); ++j)
            std::memcpy(board.scanLine(y + j) + 4*x, panel.constScanLine(j), 4*tile.width());
        layout.append(QJsonObject{{"source", labels[i]}, {"rect", paintBounds(QRect(QPoint(x,y),tile))}});
    }
    auto result = pngBlock(board);
    result["panels"] = layout;
    return result;
}
}

void checkWatchGraph(KisImageSP image)
{
    comparisonNodes(image);
}

void validateStudyOverrides(KisImageSP image, const QJsonArray &views, bool pixelMode)
{
    // Validate the document once, and all requested targets before cloning.
    bool checked = false;
    for (const auto &view : views) {
        const auto overrides = view.toObject()["overrides"].toArray();
        if (overrides.isEmpty()) continue;
        if (!checked) {
            require(!pixelMode, -32003, "Layer overrides require paint mode");
            comparisonNodes(image);
            checked = true;
        }
        for (const auto &item : overrides) {
            const auto properties = item.toObject();
            const auto node = namedLayer(image, properties["layer_name"].toString());
            require(qobject_cast<const KisPaintLayer *>(node.data()) || qobject_cast<const KisGroupLayer *>(node.data()),
                    -32003, "Layer overrides require a paint layer or group");
            require(!properties.contains("blend_mode") ||
                    validBlend(properties["blend_mode"].toString(), image->colorSpace()),
                    -32602, "Unknown layer blend mode");
        }
    }
}

QImage renderStudyOverrides(KisImageSP image, const QJsonArray &overrides, const QRect &area,
                            const QImage &current, const QPoint &offset)
{
    const auto copy = comparisonCopy(image, area, current, offset);
    for (const auto &item : overrides) {
        const auto properties = item.toObject();
        const auto node = namedLayer(copy, properties["layer_name"].toString());
        // Use layer.update's exact property conversions but defer the single
        // native projection refresh until the entire panel is configured.
        applyLayerProperties(node, properties, true);
    }
    refreshComparison(copy, area);
    return comparisonFrame(copy->projection(), area, QImage::Format_RGBA8888);
}

QJsonObject layerContribution(KisImageSP image, const QJsonObject &p)
try
{
    const auto crop = p["crop_rect"].toObject();
    const int x = crop["x"].toInt(-1), y = crop["y"].toInt(-1);
    const int w = crop["width"].toInt(), h = crop["height"].toInt();
    require(x >= 0 && y >= 0 && w > 0 && h > 0 && w <= image->width()-x && h <= image->height()-y &&
            qint64(w)*h <= (4LL << 20), -32602, "Expected a crop of at most 4 Mi pixels inside the canvas");
    const QRect area(x,y,w,h);
    const int limit = p["max_side"].toInt(512);
    const bool summary = p["summary_only"].toBool();
    const auto samples = p["samples"].toArray();
    require(limit >= 32 && limit <= 1024 && samples.size() <= 16 && !p["layer_name"].toString().isEmpty(),
            -32602, "Invalid layer comparison parameters");
    QVector<QPoint> points;
    for (const auto &sample : samples) {
        const auto s = sample.toObject();
        const QPoint point(s["x"].toInt(-1), s["y"].toInt(-1));
        require(area.contains(point), -32602, "Expected integer sample coordinates inside crop_rect");
        points.append(point);
    }

    auto target = namedLayer(image, p["layer_name"].toString());
    auto *paint = qobject_cast<KisPaintLayer *>(target.data());
    require(paint, -32003, "Layer comparison requires a paint layer");
    const auto candidates = contributionStack(image, target, area);
    const int index = candidates.indexOf(target);
    constexpr int maxStack = 17;
    const int start = qBound(0, index - maxStack/2, qMax(0, int(candidates.size()) - maxStack));
    const auto stack = candidates.mid(start, maxStack);
    QJsonArray order, masks;
    for (const auto &node : stack) order.append(contributionInfo(node));
    QVector<KisPixelSelectionSP> maskDevices;
    for (auto child = target->lastChild(); child; child = child->prevSibling()) {
        auto *mask = qobject_cast<KisMask *>(child.data());
        if (!mask || child->isFakeNode()) continue;
        masks.append(QJsonObject{{"name", child->name()}, {"uuid", child->uuid().toString()},
                                 {"type", child->metaObject()->className()}, {"visible", child->visible()}});
        maskDevices.append(mask->selection() ? mask->selection()->projection() : KisPixelSelectionSP());
    }
    const auto selection = paint->selection();
    const auto coverage = selection ? selection->projection() : KisPixelSelectionSP();
    require(!selection || (coverage && coverage->pixelSize() == 1), -32003, "Unsupported selection format");
    const auto raw = comparisonFrame(target->paintDevice(), area);
    const auto current = comparisonFrame(image->projection(), area);
    QImage projected, without;
    compareOnCopy(image, target, area, current, projected, without);
    QImage difference;
    if (!summary) {
        difference = QImage(area.size(), QImage::Format_ARGB32);
        require(!difference.isNull(), -32003, "Could not allocate layer difference map");
    }
    int painted = 0, masked = 0, changed = 0, unchanged = 0, selected = 0;
    QRect bounds;
    QByteArray row(w, '\0');
    for (int j = 0; j < h; ++j) {
        const auto *original = reinterpret_cast<const QRgb *>(raw.constScanLine(j));
        const auto *layer = reinterpret_cast<const QRgb *>(projected.constScanLine(j));
        const auto *a = reinterpret_cast<const QRgb *>(current.constScanLine(j));
        const auto *b = reinterpret_cast<const QRgb *>(without.constScanLine(j));
        auto *out = summary ? nullptr : reinterpret_cast<QRgb *>(difference.scanLine(j));
        if (coverage) coverage->readBytes(reinterpret_cast<quint8 *>(row.data()), x, y+j, w, 1);
        int first = w, last = -1;
        for (int i = 0; i < w; ++i) {
            const int d = contributionDelta(a[i], b[i]);
            painted += qAlpha(original[i]) != 0;
            masked += qAlpha(layer[i]) != 0;
            selected += row.at(i) != 0;
            if (d) {
                ++changed;
                first = qMin(first, i);
                last = i;
            } else if (qAlpha(original[i])) ++unchanged;
            if (out) out[i] = qRgb(d,d,d);
        }
        if (last >= first) bounds |= QRect(x+first,y+j,last-first+1,1);
    }

    QJsonArray readings;
    for (const auto &point : points) {
        const auto local = point - area.topLeft();
        auto alpha = [&](KisPaintDeviceSP device) -> QJsonValue {
            if (!device) return QJsonValue::Null;
            return device->pixel(point).opacityU8();
        };
        QJsonArray layerAlpha, maskAlpha;
        for (int i = 0; i < stack.size(); ++i) {
            const auto node = stack[i];
            QJsonValue projection = QJsonValue::Null;
            if (node == target) projection = qAlpha(projected.pixel(local));
            else if (node->visible(true) && !order.at(i).toObject()["pass_through"].toBool())
                projection = alpha(node->projection());
            layerAlpha.append(QJsonObject{{"index", i}, {"raw_alpha", alpha(node->paintDevice())},
                                          {"projected_alpha", projection}});
        }
        for (const auto &device : maskDevices) maskAlpha.append(alpha(device));
        readings.append(QJsonObject{{"x", point.x()}, {"y", point.y()}, {"raw_alpha", qAlpha(raw.pixel(local))},
                                    {"projected_alpha", qAlpha(projected.pixel(local))}, {"selection_alpha", alpha(coverage)},
                                    {"mask_alpha", maskAlpha}, {"stack", layerAlpha},
                                    {"changed", contributionDelta(current.pixel(local), without.pixel(local)) != 0}});
    }
    auto result = contributionInfo(target);
    result["layer_name"] = result.take("name");
    result["target_uuid"] = result.take("uuid");
    result["area"] = paintBounds(area);
    result["stack"] = order;
    result["stack_truncated"] = candidates.size() > maxStack;
    result["target_index"] = index - start;
    result["masks"] = masks;
    result["raw_pixels"] = painted;
    result["projected_pixels"] = masked;
    result["raw_unchanged_pixels"] = unchanged;
    result["changed_pixels"] = changed;
    result["changed_bounds"] = paintBounds(bounds);
    result["selection_scope"] = !selection ? "none" : selection == image->globalSelection() ? "global" : "local";
    result["selected_pixels"] = coverage ? QJsonValue(selected) : QJsonValue::Null;
    result["samples"] = readings;
    if (!summary) {
        const auto board = contributionBoard({current, projected, without, difference}, limit);
        for (auto it = board.begin(); it != board.end(); ++it) result.insert(it.key(), it.value());
    } else result["summary_only"] = true;
    return result;
} catch (const std::bad_alloc &) {
    throw Error{-32003, "Insufficient memory for layer comparison"};
}

QImage Workspace::projection() const
{
    if (!m_main->activeView()) return {};
    const auto im = view()->image();
    return im->projection()->convertToQImage(nullptr, im->bounds());
}

QJsonObject Workspace::observe(const QJsonObject &p)
{
    flushCanvas();
    const auto image = view()->image();
    const auto state = pixelState();
    const bool grid = p["show_grid"].toBool(), rulers = p["show_rulers"].toBool();
    const bool gridCrop = p["crop_grid_rect"].isObject();
    require(state || !gridCrop, -32602, "Grid coordinates require true_pixel");
    const int scale = state ? state->scale : 1;
    const QRect area = cropArea(image->size(), p[gridCrop ? "crop_grid_rect" : "crop_rect"].toObject(), gridCrop ? scale : 1, gridCrop);
    const auto name = p["layer_name"];
    const auto device = observationDevice(image, p, area);
    const int requested = p["view_scale"].toInt(1);
    const int zoom = state && (grid || rulers) ? qMax(requested, int((7LL + scale) / scale)) : requested;
    const qint64 cell = qint64(state ? scale : p["grid_step_px"].toInt(100)) * zoom;
    const int left = rulers ? 44 : 0, top = rulers ? 22 : 0;
    const qint64 w = qint64(area.width()) * zoom + left, h = qint64(area.height()) * zoom + top;
    require(w <= INT_MAX && h <= INT_MAX && w * h <= INT_MAX / 4, -32602, "Observation exceeds the image buffer limit");
    QImage content = device->convertToQImage(nullptr, area);
    require(!content.isNull(), -32003, "Canvas read failed");
    if (zoom != 1) content = content.scaled(area.width()*zoom, area.height()*zoom, Qt::IgnoreAspectRatio, Qt::FastTransformation);
    if (grid) {
        content = content.convertToFormat(QImage::Format_ARGB32);
        auto contrast = [](QRgb pixel) { return qAlpha(pixel) > 127 && qGray(pixel) > 127 ? qRgb(40,40,40) : qRgb(216,216,216); };
        for (int y = 0; y < content.height(); ++y) {
            auto *line = reinterpret_cast<QRgb *>(content.scanLine(y));
            if ((qint64(area.y()) * zoom + y) % cell == 0) {
                for (int x = 0; x < content.width(); ++x) line[x] = contrast(line[x]);
            } else {
                for (qint64 x = (cell - qint64(area.x()) * zoom % cell) % cell; x < content.width(); x += cell)
                    line[x] = contrast(line[x]);
            }
        }
    }
    QImage frame = content;
    if (rulers) {
        frame = QImage(w, h, QImage::Format_ARGB32);
        require(!frame.isNull(), -32003, "Ruler image allocation failed");
        frame.fill(QColor(44,44,44));
        QPainter painter(&frame);
        painter.setCompositionMode(QPainter::CompositionMode_Source);
        painter.drawImage(left, top, content);
        painter.setPen(Qt::white);
        QFont font = painter.font();
        font.setPixelSize(10);
        painter.setFont(font);
        auto ruler = [&](bool horizontal, int start, int end) {
            if (!state) {
                int major = 1;
                for (int step : {1,2,5,10,20,25,50,100,200,250,500,1000}) {
                    major = step;
                    if (major * zoom >= 48) break;
                }
                // Half steps may fall between integer coordinates; label only integer major ticks.
                for (qint64 g = (start / major) * qint64(major); g <= end; g += major) {
                    const int pos = (g - start) * zoom + (horizontal ? left : top);
                    auto tick = [&](int at, int length) {
                        if (at < (horizontal ? left : top)) return;
                        if (horizontal) painter.drawLine(at, top-1, at, top-1-length);
                        else painter.drawLine(left-1, at, left-1-length, at);
                    };
                    if (g >= start) {
                        tick(pos, 7);
                        if (horizontal) painter.drawText(pos+1, top-8, QString::number(g));
                        else painter.drawText(2, pos+10, QString::number(g));
                    }
                    if (major * zoom / 2 >= 10) tick(pos + major * zoom / 2, 3);
                }
                return;
            }
            for (int g = start / scale; g <= end / scale; ++g) {
                const int pos = (qint64(g)*scale - start)*zoom + (horizontal ? left : top);
                if (pos < (horizontal ? left : top)) continue;
                const int tick = g % 10 == 0 ? 7 : g % 5 == 0 ? 5 : 2;
                if (horizontal) painter.drawLine(pos, top-1, pos, top-1-tick);
                else painter.drawLine(left-1, pos, left-1-tick, pos);
                if (g % 5 == 0 || cell >= 24) {
                    if (horizontal) painter.drawText(pos+1, top-8, QString::number(g));
                    else painter.drawText(2, pos+10, QString::number(g));
                }
            }
        };
        ruler(true, area.left(), area.right());
        ruler(false, area.top(), area.bottom());
    }
    auto result = pngBlock(frame);
    result["origin_x"] = area.x();
    result["origin_y"] = area.y();
    result["canvas_width"] = image->width();
    result["canvas_height"] = image->height();
    result["view_scale"] = zoom;
    result["effective_cell_px"] = state ? QJsonValue(cell) : QJsonValue::Null;
    result["content_offset_x"] = left;
    result["content_offset_y"] = top;
    result["layer_name"] = name.isString() ? name : QJsonValue::Null;
    result["frame_revision"] = m_frameRevision;
    result["document_generation"] = m_documentGeneration;
    if (p.contains("layers")) result["layers"] = p["layers"];
    return result;
}
}
