// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentSelection.h"
#include "KisAgentWorkspace.h"
#include "KisAgentMagnetic.h"
#include "KisAgentLayerGeometry.h"
#include "KoCompositeOpRegistry.h"
#include "commands/kis_image_layer_add_command.h"
#include "commands/kis_set_global_selection_command.h"
#include "kis_default_bounds.h"
#include "kis_image.h"
#include "kis_iterator_ng.h"
#include "kis_paint_device.h"
#include "kis_paint_layer.h"
#include "kis_painter.h"
#include "kis_pixel_selection.h"
#include "kis_selection.h"
#include "kis_selection_filters.h"
#include "kis_selection_mask.h"
#include "kis_transaction.h"
#include "kis_undo_adapter.h"
#include <QPainter>

namespace KisAgent {
namespace {
KisSelectionSP emptySelection(KisImageSP image)
{
    return new KisSelection(new KisDefaultBounds(image), nullptr);
}

KisSelectionSP canvasSelection(KisImageSP image)
{
    const auto current = image->globalSelection();
    require(bool(current), -32003, "An active global selection is required");
    const auto area = current->selectedExactRect().intersected(image->bounds());
    require(!area.isEmpty(), -32003, "The selection is outside the canvas");
    // Work on an independent raster copy. Undo must restore the original,
    // including vector shapes or data extending beyond the image bounds.
    auto result = emptySelection(image);
    KisPainter::copyAreaOptimized(area.topLeft(), current->projection(), result->pixelSelection(), area);
    result->pixelSelection()->invalidateOutlineCache();
    return result;
}

void feather(KisPixelSelectionSP pixels, int radius, const QRect &bounds)
{
    if (!radius) return;
    KisFeatherSelectionFilter filter(radius);
    const auto area = filter.changeRect(pixels->selectedExactRect(), pixels->defaultBounds());
    filter.process(pixels, area.intersected(bounds));
    pixels->invalidateOutlineCache();
}

void drawPolygon(KisImageSP image, KisPixelSelectionSP pixels, const QJsonObject &p)
{
    const auto size = image->size();
    QPolygonF points;
    for (const auto &value : p["points"].toArray()) {
        const auto point = value.toObject();
        const double x = point["x"].toDouble(), y = point["y"].toDouble();
        require(x >= 0 && y >= 0 && x <= size.width() && y <= size.height(),
                -32602, "Selection vertices must be inside the canvas");
        points.append(QPointF(x, y));
    }
    QPainterPath path;
    if (p["curve"] == "bezier") {
        path.moveTo(points.first());
        for (qsizetype i = 1; i < points.size(); i += 3)
            path.cubicTo(points[i], points[i + 1], points[i + 2]);
    } else if (p["curve"] == "freehand") {
        // Round the sampled contour, including the join at the pen lift.
        if (points.last() == points.first()) points.removeLast();
        require(points.size() >= 3, -32602, "Too few freehand vertices");
        path.moveTo((points.last() + points.first()) * 0.5);
        for (qsizetype i = 0; i < points.size(); ++i)
            path.quadTo(points[i], (points[i] + points[(i + 1) % points.size()]) * 0.5);
    } else if (p["curve"] == "magnetic") {
        path.addPolygon(magneticLasso(image, points, p["snap_radius"].toInt(6)));
    } else {
        path.addPolygon(points);
    }
    path.closeSubpath();
    // Match Krita's polygon tool. Feathering already smooths the boundary.
    KisPainter painter(pixels);
    painter.setPaintColor(KoColor(Qt::black, pixels->colorSpace()));
    painter.setAntiAliasPolygonFill(p["antialias"].toBool(true) && !p["feather"].toInt());
    painter.setFillStyle(KisPainter::FillStyleForegroundColor);
    painter.setStrokeStyle(KisPainter::StrokeStyleNone);
    painter.paintPainterPath(path);
    painter.end();
    pixels->invalidateOutlineCache();
    require(!pixels->selectedExactRect().isEmpty(), -32602, "Polygon must cover at least one pixel");
}

void selectAlpha(KisImageSP image, KisPixelSelectionSP pixels, const QJsonObject &p)
{
    const auto layer = p.contains("binding") ? foregroundLayer(image, p["target_uuid"].toString())
                                             : namedLayer(image, p["name"].toString());
    require(qobject_cast<const KisPaintLayer *>(layer.data()) && !layer->isAnimated(), -32003,
            "Alpha selection requires a static paint layer");
    // Use the original paint, even for a hidden source. Masks, layer opacity
    // and the canvas background must not turn soft coverage into a silhouette.
    const auto device = layer->paintDevice();
    const auto area = device->exactBounds().intersected(image->bounds());
    require(!area.isEmpty(), -32003, "The layer has no paint inside the canvas");
    require(qint64(area.width()) * area.height() <= 64LL * 1024 * 1024, -32003, "Alpha selection too large");
    const auto *space = device->colorSpace();
    {
        auto src = device->createHLineConstIteratorNG(area.x(), area.y(), area.width());
        auto dst = pixels->createHLineIteratorNG(area.x(), area.y(), area.width());
        for (int row = 0; row < area.height(); ++row) {
            do {
                *dst->rawData() = space->opacityU8(src->oldRawData());
            } while (src->nextPixel() && dst->nextPixel());
            src->nextRow();
            dst->nextRow();
        }
    }
    pixels->invalidateOutlineCache();
    require(!pixels->selectedExactRect().isEmpty(), -32003, "The layer has no selectable alpha");
}

KisSelectionSP shapeSelection(KisImageSP image, const QString &method, const QJsonObject &p)
{
    auto shape = emptySelection(image);
    if (method == "selection.rectangle") {
        const int x = p["x"].toInt(-1), y = p["y"].toInt(-1);
        const int w = p["width"].toInt(), h = p["height"].toInt();
        require(x >= 0 && y >= 0 && w > 0 && h > 0 &&
                w <= image->width() - x && h <= image->height() - y,
                -32602, "Selection must be inside the canvas");
        shape->pixelSelection()->select(QRect(x,y,w,h));
    } else if (method == "selection.alpha") {
        selectAlpha(image, shape->pixelSelection(), p);
    } else {
        require(method == "selection.polygon", -32601, "Unknown selection operation");
        drawPolygon(image, shape->pixelSelection(), p);
    }
    feather(shape->pixelSelection(), p["feather"].toInt(), image->bounds());
    const auto mode = p["mode"].toString("replace");
    if (mode == "replace" || (mode == "add" && !image->globalSelection())) return shape;
    auto result = canvasSelection(image);
    const auto action = mode == "add" ? SELECTION_ADD :
                        mode == "subtract" ? SELECTION_SUBTRACT : SELECTION_INTERSECT;
    result->pixelSelection()->applySelection(shape->pixelSelection(), action);
    return result;
}
}

void changeSelection(KisImageSP image, const QString &method, const QJsonObject &p)
{
    KisSelectionSP next;
    if (method == "selection.clear") {
        if (!image->globalSelection()) return;
    } else {
        if (method == "selection.invert") {
            const auto current = canvasSelection(image);
            next = emptySelection(image);
            next->pixelSelection()->select(image->bounds());
            next->pixelSelection()->applySelection(current->pixelSelection(), SELECTION_SUBTRACT);
        } else if (method == "selection.feather") {
            next = canvasSelection(image);
            feather(next->pixelSelection(), p["radius"].toInt(), image->bounds());
        } else if (method == "selection.adjust") {
            next = canvasSelection(image);
            auto pixels = next->pixelSelection();
            const int radius = p["radius"].toInt();
            const auto rect = pixels->selectedExactRect();
            require(!rect.isEmpty(), -32003, "Cannot resize an empty selection");
            if (p["action"] == "grow") {
                KisGrowSelectionFilter filter(radius, radius);
                // The filter primes a radius of rows. Keep the zero padding
                // even when the whole document is smaller than the radius.
                filter.process(pixels, filter.changeRect(rect, pixels->defaultBounds()));
                pixels->crop(image->bounds());
            } else {
                // Pixels outside the canvas count as unselected.
                require(rect.width() > 2 * radius && rect.height() > 2 * radius, -32003,
                        "Empty result. Previous selection preserved");
                KisShrinkSelectionFilter filter(radius, radius, false);
                filter.process(pixels, rect);
            }
            pixels->invalidateOutlineCache();
        } else {
            next = shapeSelection(image, method, p);
        }
        // An absent global selection would let the next stroke paint everywhere.
        require(!next->selectedExactRect().isEmpty(), -32003, "Empty result. Previous selection preserved");
    }
    image->undoAdapter()->addCommand(new KisSetGlobalSelectionCommand(image, next));
}

QJsonObject previewSelection(KisImageSP image, const QJsonObject &p)
{
    const auto area = cropArea(image->size(), p["crop_rect"].toObject());
    require(qint64(area.width()) * area.height() <= 32LL * 1024 * 1024, -32602, "Reduce the preview crop");
    const bool candidate = p.contains("points"), mask = p["view"] == "mask";
    const auto selection = candidate ? shapeSelection(image, "selection.polygon", p) : image->globalSelection();
    require(bool(selection), -32003, "Supply a contour or an active global selection");
    const auto bounds = selection->selectedExactRect().intersected(image->bounds());
    require(!bounds.isEmpty(), -32003, "Empty selection");
    QImage frame(area.size(), mask ? QImage::Format_Grayscale8 : QImage::Format_RGB32);
    require(!frame.isNull(), -32003, "Cannot allocate selection preview");
    if (!mask) {
        frame.fill(Qt::white);
        QPainter painter(&frame);
        painter.drawImage(0, 0, image->projection()->convertToQImage(nullptr, area));
    }
    const auto coverage = selection->projection();
    QByteArray row(area.width(), '\0');
    for (int y = 0; y < area.height(); ++y) {
        auto *line = frame.scanLine(y);
        auto *alpha = mask ? line : reinterpret_cast<quint8 *>(row.data());
        coverage->readBytes(alpha, area.left(), area.top() + y, area.width(), 1);
        if (mask) continue;
        auto *rgb = reinterpret_cast<QRgb *>(line);
        for (int x = 0; x < area.width(); ++x) {
            const int a = alpha[x] / 2;
            auto mix = [a](int base, int tint) { return (base * (255-a) + tint * a + 127) / 255; };
            rgb[x] = qRgb(mix(qRed(rgb[x]), 255), mix(qGreen(rgb[x]), 36), mix(qBlue(rgb[x]), 110));
        }
    }
    const int limit = p["max_side"].toInt(1024);
    if (qMax(frame.width(), frame.height()) > limit) {
        const double scale = double(limit) / qMax(frame.width(), frame.height());
        frame = frame.scaled(qMax(1, qRound(frame.width() * scale)), qMax(1, qRound(frame.height() * scale)),
                             Qt::IgnoreAspectRatio, Qt::SmoothTransformation);
    }
    auto result = pngBlock(frame);
    result["area"] = paintBounds(area);
    result["bounds"] = paintBounds(bounds);
    result["candidate"] = candidate;
    result["view"] = mask ? "mask" : "overlay";
    return result;
}

QJsonObject storeSelection(KisImageSP image, KisNodeSP parent, const QJsonObject &p)
{
    auto *layer = qobject_cast<KisPaintLayer *>(parent.data());
    require(layer && !layer->isAnimated(), -32003, "Store selections on a static paint layer");
    const QString name = p["mask_name"].toString();
    KisSelectionMaskSP mask;
    if (p["action"] == "save") {
        const auto selection = canvasSelection(image);
        require(!selection->selectedExactRect().isEmpty(), -32003, "Cannot save an empty selection");
        for (const auto &node : layersOf(image->root()))
            require(node->name() != name, -32602, "Duplicate layer or selection name");
        mask = new KisSelectionMask(image, name);
        require(parent->allowAsChild(mask), -32003, "Parent cannot accept a selection mask");
        mask->initSelection(KisPaintDeviceSP(selection->projection()), layer);
        mask->setActive(false);
        mask->setVisible(false);
        using Add = KisImageLayerAddCommand;
        image->undoAdapter()->addCommand(new Add(image, mask, parent, parent->lastChild(),
            Add::DoRedoUpdates | Add::DoUndoUpdates | Add::DontActivateOnAddition));
    } else {
        for (auto n = parent->firstChild(); n; n = n->nextSibling()) {
            if (n->name() != name) continue;
            require(!mask, -32003, "Ambiguous selection name");
            mask = qobject_cast<KisSelectionMask *>(n.data());
            require(bool(mask), -32003, "Expected a selection mask");
        }
        require(mask && !mask->active() && !mask->isAnimated() && mask->selection() &&
                !mask->selection()->hasShapeSelection(), -32003, "Expected a saved inactive raster selection");
        auto next = emptySelection(image);
        const auto area = mask->selection()->selectedExactRect().intersected(image->bounds());
        require(!area.isEmpty(), -32003, "Saved selection is outside the canvas");
        KisPainter::copyAreaOptimized(area.topLeft(), mask->selection()->projection(), next->pixelSelection(), area);
        next->pixelSelection()->invalidateOutlineCache();
        require(!next->selectedExactRect().isEmpty(), -32003, "Empty saved selection");
        image->undoAdapter()->addCommand(new KisSetGlobalSelectionCommand(image, next));
    }
    return {{"ok", true}, {"mask_name", name}, {"mask_uuid", mask->uuid().toString()}};
}

QJsonObject fillSelection(KisImageSP image, KisNodeSP target, const QJsonObject &p)
{
    auto *layer = qobject_cast<KisPaintLayer *>(target.data());
    require(layer && !layer->isAnimated() && !image->wrapAroundModeActive() &&
            !layer->channelLockFlags().count(false) && layer->selection() == image->globalSelection(),
            -32003, "Fill requires a static paint layer without wraparound, channel locks or local selection");
    KisSelectionSP selected;
    if (p.contains("points")) {
        auto shape = p;
        // A direct lasso is a temporary clip. Never replace an artist's active selection.
        if (image->globalSelection()) shape["mode"] = "intersect";
        selected = shapeSelection(image, "selection.polygon", shape);
    } else {
        selected = canvasSelection(image);
    }
    const auto area = selected->selectedExactRect().intersected(image->bounds());
    require(!area.isEmpty() && qint64(area.width()) * area.height() <= 64LL * 1024 * 1024,
            -32003, "Empty or too large fill area");
    auto device = layer->paintDevice();
    KisPaintDeviceSP solid = new KisPaintDevice(device->colorSpace());
    solid->fill(area, KoColor(QColor(p["color"].toString()), device->colorSpace()));
    KisTransaction transaction(kundo2_i18n("Lasso Fill"), device);
    KisPainter painter(device, selected);
    painter.setCompositeOpId(COMPOSITE_OVER);
    painter.setOpacityF(p["opacity"].toDouble(1));
    painter.bitBlt(area.topLeft(), solid, area);
    painter.end();
    transaction.commit(image->undoAdapter());
    device->setDirty(area);
    return {{"ok", true}, {"layer_uuid", layer->uuid().toString()}, {"bounds", paintBounds(area)}};
}

QJsonObject selectionInfo(KisImageSP image, const QJsonObject &p)
{
    const auto selection = image->globalSelection();
    QJsonObject result{{"active", bool(selection)}, {"bounds", QJsonValue::Null}};
    if (selection) {
        const auto rect = selection->selectedExactRect();
        result["bounds"] = QJsonObject{{"x",rect.x()}, {"y",rect.y()},
                                      {"width",rect.width()}, {"height",rect.height()}};
    }
    if (p.contains("samples")) {
        QJsonArray values;
        for (const auto &value : p["samples"].toArray()) {
            const auto pt = value.toObject();
            const int x = pt["x"].toInt(-1), y = pt["y"].toInt(-1);
            require(image->bounds().contains(x,y), -32602, "Selection sample must be inside the canvas");
            values.append(selection ? int(selection->selected(x,y)) : 0);
        }
        result["values"] = values;
    }
    return result;
}
}
