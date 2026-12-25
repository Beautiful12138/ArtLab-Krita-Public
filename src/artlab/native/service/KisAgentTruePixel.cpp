// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentWorkspace.h"
#include "KisView.h"
#include "kis_canvas_resource_provider.h"
#include "kis_image.h"
#include "kis_paint_layer.h"
#include "kis_transaction.h"
#include <QBitArray>
#include <QQueue>
#include <QScopeGuard>
#include <memory>
#include <cmath>

namespace KisAgent {
namespace {
// Integer Bresenham error at an arbitrary major-axis step. Skipping the
// off-canvas prefix preserves the raster phase even for distant endpoints.
QVector<QPoint> segment(QPoint a, QPoint b, const TruePixelState &s, int margin)
{
    const qint64 dx = qint64(b.x())-a.x(), dy = qint64(b.y())-a.y();
    const bool steep = qAbs(dy) > qAbs(dx);
    const qint64 major = steep ? dy : dx, minor = steep ? dx : dy;
    const qint64 steps = qAbs(major), origin = steep ? a.y() : a.x();
    const qint64 low = -margin, high = qint64(steep ? s.height : s.width) + margin;
    const qint64 begin = qMax<qint64>(0, major < 0 ? origin-high : low-origin);
    const qint64 end = qMin(steps, major < 0 ? origin-low : high-origin);
    QVector<QPoint> path;
    for (qint64 i = begin; i <= end; ++i) {
        const qint64 offset = steps ? (quint64(i)*quint64(qAbs(minor)) + steps/2) / quint64(steps) : 0;
        const qint64 u = origin + (major < 0 ? -i : i);
        const qint64 v = (steep ? a.x() : a.y()) + (minor < 0 ? -offset : offset);
        if (v >= low && v <= qint64(steep ? s.width : s.height) + margin)
            path.append(steep ? QPoint(v,u) : QPoint(u,v));
    }
    return path;
}

QSet<int> strokeCells(const QJsonObject &p, const TruePixelState &s, QVector<RecordedCell> *ordered)
{
    QVector<QPoint> points, path;
    for (const auto &v : p["points"].toArray()) {
        const auto pt = v.toObject();
        points << QPoint(pt["gx"].toInt(), pt["gy"].toInt());
    }
    if (points.isEmpty())
        points = {{p["from_gx"].toInt(),p["from_gy"].toInt()}, {p["to_gx"].toInt(),p["to_gy"].toInt()}};
    const int size = p["brush_size"].toInt(1);
    const bool perfect = size == 1 && p["pixel_perfect"].toBool();
    auto previous = points.first();
    for (const auto &point : points) {
        for (const auto &next : segment(previous, point, s, size)) {
            if (!path.isEmpty() && path.last() == next) continue;
            if (perfect && path.size() >= 2) {
                const QPoint a = path[path.size()-2], b = path.last(), diagonal = next-a;
                if ((b-a).manhattanLength()==1 && (next-b).manhattanLength()==1 &&
                    qAbs(diagonal.x())==1 && qAbs(diagonal.y())==1) path.removeLast();
            }
            path.append(next);
        }
        previous = point;
    }
    const bool circle = p["brush_shape"] == "circle";
    QSet<int> cells;
    for (const auto &center : path) {
        for (int j = 0; j < size; ++j) for (int i = 0; i < size; ++i) {
            const int dx = 2*i+1-size, dy = 2*j+1-size;
            if (circle && dx*dx+dy*dy > size*size) continue;
            const qint64 x = qint64(center.x())+i-size/2, y = qint64(center.y())+j-size/2;
            if (x >= 0 && x < s.width && y >= 0 && y < s.height) {
                const int cell = y*s.width+x;
                if (ordered && !cells.contains(cell)) ordered->append({cell,center});
                cells.insert(cell);
            }
        }
    }
    return cells;
}

QSet<int> rectangle(const QJsonObject &p, const TruePixelState &s)
{
    const qint64 x0 = p["gx"].toInt(), y0 = p["gy"].toInt();
    const qint64 x1 = x0 + p["gwidth"].toInt(), y1 = y0 + p["gheight"].toInt();
    const int width = p["stroke_width"].toInt(1);
    QSet<int> cells;
    for (int y = qMax<qint64>(0,y0); y < qMin<qint64>(y1,s.height); ++y)
        for (int x = qMax<qint64>(0,x0); x < qMin<qint64>(x1,s.width); ++x)
            if (p["filled"].toBool() || x-x0 < width || x1-x <= width || y-y0 < width || y1-y <= width)
                cells.insert(y*s.width+x);
    return cells;
}

QSet<int> flood(const QJsonObject &p, const TruePixelState &s, KisImageSP image, KisNodeSP node)
{
    const int x = p["gx"].toInt(), y = p["gy"].toInt();
    require(x >= 0 && x < s.width && y >= 0 && y < s.height, -32602, "Fill seed outside grid");
    const bool merged = p["sample_merged"].toBool();
    const auto dev = merged ? image->projection() : node->paintDevice();
    auto color = [&](int cell) {
        if (!merged) return s.cellColor(node->uuid(), cell);
        QColor c;
        dev->pixel((cell%s.width)*s.scale, (cell/s.width)*s.scale, &c);
        return c.rgba();
    };
    const int start = y*s.width+x;
    const QRgb target = color(start);
    QSet<int> cells;
    if (!p["contiguous"].toBool(true)) {
        for (int i = 0; i < s.cellCount(); ++i) if (color(i) == target) cells.insert(i);
    } else {
        QQueue<int> pending;
        QBitArray visited(s.cellCount());
        auto visit = [&](int i) {
            if (visited.testBit(i)) return;
            visited.setBit(i);
            if (color(i) == target) pending.enqueue(i);
        };
        visit(start);
        while (!pending.isEmpty()) {
            const int i = pending.dequeue();
            cells.insert(i);
            if (i%s.width) visit(i-1);
            if (i%s.width < s.width-1) visit(i+1);
            if (i >= s.width) visit(i-s.width);
            if (i < s.cellCount()-s.width) visit(i+s.width);
        }
    }
    return cells;
}

using Edits = QHash<QUuid, QSet<int>>;
void commit(KisImageSP image, PixelState state, const TruePixelState &after, const Edits &edits)
{
    if (after.limit && !after.overrides.isEmpty())
        require(after.usedColors() <= after.limit, -32003, "Operation would exceed max_colors on canvas");
    image->barrierLock();
    const auto unlock = qScopeGuard([&] { image->unlock(); });
    auto command = std::make_unique<KUndo2Command>(kundo2_i18n("Edit Pixel Grid"));
    for (auto node : layersOf(image->root())) {
        const auto cells = edits.constFind(node->uuid());
        if (cells == edits.cend() || cells->isEmpty()) continue;
        auto device = node->paintDevice();
        KisTransaction transaction(device, command.get());
        QRect dirty;
        for (int cell : *cells) {
            const auto block = after.block(cell);
            const auto rgba = after.cellColor(node->uuid(), cell);
            device->fill(block, KoColor(QColor::fromRgba(rgba), device->colorSpace()));
            dirty |= block;
        }
        transaction.endAndTake(); // The parent owns the finished pixel transaction.
        node->setDirty(dirty);
    }
    attachPixelState(command.get(), state, after);
    image->undoAdapter()->addCommand(command.release());
}

QJsonObject paletteEdit(const QJsonObject &p, KisImageSP image, PixelState state, bool &canvasChanged)
{
    const auto action = p["action"].toString();
    TruePixelState next = *state;
    Edits edits;
    int index = p["index"].toInt();
    const QRgb rgb = parseColor(p["color"].toString("#000000")).rgb();
    bool added = false;
    if (action == "add") {
        index = registerColor(next, rgb);
        added = next.palette.size() != state->palette.size();
    } else if (action == "remove_slot") {
        require(index < next.palette.size(), -32602, "Unknown palette slot");
        for (const auto &grid : next.bindings) require(!grid.contains(index), -32003, "Palette slot is in use");
        next.palette.removeAt(index);
        for (auto &grid : next.bindings)
            for (auto &slot : grid) if (slot > index) --slot;
        if (next.active == index) {
            next.unboundForeground = QColor::fromRgb(state->palette[index]);
            next.active = -1;
        } else if (next.active > index) --next.active;
    } else {
        require(index <= next.palette.size(), -32602, "Unknown palette slot");
        if (index == next.palette.size()) {
            require(!next.limit || index < next.limit, -32003, "Color limit reached");
            next.palette.append(rgb);
            added = true;
        } else {
            next.palette[index] = rgb;
            const bool sync = next.indexed && p["sync_canvas"].toBool(true);
            for (auto it = state->bindings.cbegin(); it != state->bindings.cend(); ++it) {
                for (int i = 0; i < it->size(); ++i) {
                    if (it.value()[i] != index) continue;
                    const auto old = state->cellColor(it.key(), i);
                    next.setCell(it.key(), i, index, sync ? rgb : old);
                    if (sync && old != rgb) edits[it.key()].insert(i);
                }
            }
        }
    }
    if (added || action != "add") commit(image, state, next, edits);
    canvasChanged = !edits.isEmpty();
    auto result = paletteInfo(*state);
    result["ok"] = true;
    result["index"] = index;
    result["added"] = added;
    return result;
}
}

QJsonObject Workspace::pixel(const QString &method, const QJsonObject &p)
{
    auto state = pixelState();
    require(bool(state), -32003, "Pixel tools require a true_pixel document");
    auto image = view()->image();
    flushCanvas();
    if (method == "pixel.palette" && p["action"] == "get") return paletteInfo(*state);
    const auto node = p.contains("target_layer") ? namedLayer(image,p["target_layer"].toString()) : view()->currentNode();
    require(node && qobject_cast<const KisPaintLayer *>(node.data()) && node->isEditable() && node->visible(true),
            -32003, "Target paint layer must be visible and unlocked");
    if (method == "pixel.palette") {
        bool canvasChanged = false;
        auto result = paletteEdit(p, image, state, canvasChanged);
        if (canvasChanged) ++m_frameRevision;
        syncForeground();
        return result;
    }
    TruePixelState next = *state;
    int index = -1;
    QRgb color = 0;
    if (!p["eraser"].toBool()) {
        if (p.contains("palette_index")) {
            index = p["palette_index"].toInt();
            require(index < next.palette.size(), -32602, "Unknown palette slot");
        } else if (!p.contains("color") && next.active >= 0) index = next.active;
        else {
            const auto c = p.contains("color") ? parseColor(p["color"].toString()) : view()->resourceProvider()->fgColor().toQColor();
            require(c.alpha() == 255, -32602, "Pixel foreground must be opaque");
            index = registerColor(next, c.rgb());
        }
        color = next.palette[index];
    }
    QSet<int> cells;
    QVector<RecordedCell> ordered;
    if (method == "pixel.fill") cells = flood(p, next, image, node);
    else if (method == "pixel.rect") cells = rectangle(p, next);
    else cells = strokeCells(p, next, m_recording.running() ? &ordered : nullptr);
    const auto id = node->uuid();
    QSet<int> changed;
    for (int i : cells) {
        if (state->bindings.constFind(id).value()[i] == index && state->cellColor(id,i) == color) continue;
        next.setCell(id,i,index,color);
        changed.insert(i);
    }
    if (!changed.isEmpty() || next.palette != state->palette) commit(image, state, next, {{id,changed}});
    if (m_recording.running() && !changed.isEmpty()) {
        flushCanvas();
        auto row = Recording::event(method,"stroke",node->name());
        row["brush_size"] = p["brush_size"].toInt(1);
        row["brush_shape"] = p["brush_shape"].toString("square");
        row["pixel_scale"] = next.scale;
        QJsonArray path;
        if (method == "pixel.stroke") {
            for (const auto &pt : p["points"].toArray()) {
                const auto xy = pt.toObject();
                path.append(QJsonArray{xy["gx"],xy["gy"]});
            }
        } else if (method == "pixel.line") {
            path.append(QJsonArray{p["from_gx"],p["from_gy"]});
            path.append(QJsonArray{p["to_gx"],p["to_gy"]});
        } else path.append(QJsonArray{p["gx"],p["gy"]});
        double length = 0;
        for (int i = 1; i < path.size(); ++i) {
            const auto a = path[i-1].toArray(), b = path[i].toArray();
            length += std::hypot(b[0].toDouble()-a[0].toDouble(), b[1].toDouble()-a[1].toDouble()) * next.scale;
        }
        row["path_len_px"] = length;
        row["path_points"] = path;
        row["cursor"] = path.last();
        ordered.removeIf([&](const RecordedCell &cell) { return !changed.contains(cell.index); });
        m_recording.pixelFrames(projection().convertToFormat(QImage::Format_RGBA8888), row, ordered);
    }
    return {{"ok",true},{"modified_cells",changed.size()},{"palette_index",nullableIndex(index)},
            {"color",index >= 0 ? hexColor(QColor::fromRgb(color)) : "transparent"}};
}
}
