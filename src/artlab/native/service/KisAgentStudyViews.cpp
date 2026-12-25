// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentStudyViews.h"
#include "KisAgentLayerGeometry.h"
#include "KisAgentWorkspace.h"
#include "kis_image.h"
#include "kis_paint_device.h"
#include <array>
#include <cstring>

namespace KisAgent {
void studyDifference(QImage &image, const QImage &before, const QPoint &offset)
{
    // Difference at source resolution, before averaging thumbnail pixels.
    // Show a change to alpha alone as neutral gray on the opaque black map.
    for (int y = 0; y < image.height(); ++y) {
        auto *now = image.scanLine(y);
        const auto *old = before.constScanLine(y + offset.y()) + 4 * offset.x();
        for (int x = 0; x < image.width(); ++x, now += 4, old += 4) {
            const int alpha = qAbs(now[3] - old[3]);
            for (int c = 0; c < 3; ++c) now[c] = qMax(alpha, qAbs(now[c] - old[c]));
            now[3] = 255;
        }
    }
}

namespace {
struct Panel {
    QString source, mode;
    bool mirror;
    QRect area, rect;
};

QRect viewport(const QRect &area, const QRect &changed, const QJsonObject &view, int padding)
{
    const auto crop = view["crop_rect"].toObject();
    if (crop.isEmpty() && (!view["focus_changes"].toBool() || changed.isEmpty())) return area;
    // Intersect before narrowing. A requested crop may extend past INT_MAX.
    const qint64 x = crop.isEmpty() ? qint64(changed.x()) - padding : crop["x"].toInt();
    const qint64 y = crop.isEmpty() ? qint64(changed.y()) - padding : crop["y"].toInt();
    const qint64 w = crop.isEmpty() ? changed.width() + 2LL * padding : crop["width"].toInt();
    const qint64 h = crop.isEmpty() ? changed.height() + 2LL * padding : crop["height"].toInt();
    const auto left = qMax<qint64>(area.left(), x), top = qMax<qint64>(area.top(), y);
    const auto right = qMin<qint64>(area.right(), x + w - 1), bottom = qMin<qint64>(area.bottom(), y + h - 1);
    require(left <= right && top <= bottom, -32602, "View is outside the study area");
    return QRect(QPoint(int(left), int(top)), QPoint(int(right), int(bottom)));
}

int luma(const uchar *p)
{
    return (2126 * p[0] + 7152 * p[1] + 722 * p[2] + 5000) / 10000;
}

int contrast(const uchar *a, const uchar *b)
{
    // Ignore hidden RGB in transparent paint, but outline the silhouette.
    return qMax(qAbs(a[3] - b[3]), qAbs(luma(a) * a[3] - luma(b) * b[3]) / 255);
}

void visualize(QImage &image, const QString &mode)
{
    if (mode == "color") return;
    if (mode == "blur") {
        const QSize small(qMax(1, image.width() / 5), qMax(1, image.height() / 5));
        image = image.scaled(small, Qt::IgnoreAspectRatio, Qt::SmoothTransformation)
                     .scaled(image.size(), Qt::IgnoreAspectRatio, Qt::SmoothTransformation);
        return;
    }
    const QStringList channels{"red", "green", "blue", "alpha"};
    const int channel = channels.indexOf(mode);
    const bool saturation = mode == "saturation", edges = mode == "edges", values = mode == "values";
    require(channel >= 0 || saturation || edges || values || mode == "grayscale", -32602, "Unknown study mode");
    for (int y = 0; y < image.height(); ++y) {
        auto *p = image.scanLine(y);
        // Right and lower neighbors are still unmodified in this traversal.
        const auto *below = image.constScanLine(qMin(y + 1, image.height() - 1));
        for (int x = 0; x < image.width(); ++x, p += 4, below += 4) {
            int value;
            if (channel >= 0) {
                value = p[channel];
                if (channel == 3) p[3] = 255;
            } else if (saturation) {
                const auto low = qMin(p[0], qMin(p[1], p[2]));
                const auto high = qMax(p[0], qMax(p[1], p[2]));
                value = high ? (255 * (high - low) + high / 2) / high : 0;
            } else if (edges) {
                const auto *right = x + 1 < image.width() ? p + 4 : p;
                value = qMin(255, 4 * qMax(contrast(p, right), contrast(p, below)));
                p[3] = 255;
            } else {
                value = luma(p);
                // Five equally spaced levels: 0, 64, 128, 191, 255.
                if (values) value = (((4 * value + 127) / 255) * 255 + 2) / 4;
            }
            p[0] = p[1] = p[2] = value;
        }
    }
}

QImage renderPanel(const Panel &panel, const QImage &current, const QImage &before, const QPoint &origin)
{
    const auto crop = panel.area.translated(-origin);
    const auto &source = panel.source == "before" ? before : current;
    QImage frame = crop == source.rect() ? source : source.copy(crop);
    require(!frame.isNull(), -32003, "Could not crop the study image");
    if (panel.source == "difference") studyDifference(frame, before, crop.topLeft());
    const QSize size = panel.rect.size();
    if (size.width() < frame.width() || size.height() < frame.height())
        frame = frame.scaled(size, Qt::IgnoreAspectRatio, Qt::SmoothTransformation).convertToFormat(QImage::Format_RGBA8888);
    visualize(frame, panel.mode);
    frame = frame.convertToFormat(QImage::Format_RGBA8888);
    require(!frame.isNull(), -32003, "Could not render the study image");
    if (!panel.mirror && size == frame.size()) return frame;
    // Qt's fast scaling can premultiply alpha and lose RGB at alpha=0.
    // A close-up must expose the same four bytes as the original pixel.
    QImage detail(size, QImage::Format_RGBA8888);
    require(!detail.isNull(), -32003, "Could not allocate the study detail");
    auto sample = [](int pos, int input, int output) {
        return int((2LL * pos + 1) * input / (2LL * output));
    };
    for (int y = 0; y < size.height(); ++y) {
        const auto *line = reinterpret_cast<const QRgb *>(frame.constScanLine(sample(y, frame.height(), size.height())));
        auto *dest = reinterpret_cast<QRgb *>(detail.scanLine(y));
        for (int x = 0; x < size.width(); ++x) {
            const int srcX = sample(x, frame.width(), size.width());
            dest[panel.mirror ? size.width() - 1 - x : x] = line[srcX];
        }
    }
    return detail;
}
}

QJsonObject renderStudyViews(KisImageSP image, const QImage &current, const QImage &before, const QRect &area,
                             const QRect &changed, const QJsonObject &p)
{
    require(!current.isNull() && current.size() == area.size() && current.format() == QImage::Format_RGBA8888,
            -32003, "Invalid study image");
    require(before.isNull() || (before.size() == area.size() && before.format() == current.format()),
            -32003, "Mismatched reference image");
    const auto views = p["views"].toArray(QJsonArray{QJsonObject{}});
    require(!views.isEmpty() && views.size() <= 6, -32602, "Expected one to six views");
    const int count = views.size();
    const int columns = qMin(count, p["columns"].toInt(count == 4 ? 2 : 3));
    const int limit = p["max_side"].toInt(640);
    require(columns >= 1 && columns <= 3 && limit >= 32 && limit <= 4096, -32602, "Invalid study layout");
    const int rows = (count + columns - 1) / columns;
    std::array<int, 3> widths{};
    std::array<int, 6> heights{};
    QVector<Panel> panels;
    qint64 layerPixels = 0;
    // Plan the entire board before allocating or scaling any panel.
    for (int i = 0; i < count; ++i) {
        const auto view = views.at(i).toObject();
        const auto source = view["source"].toString("current");
        require((source == "current" && !view["focus_changes"].toBool()) || !before.isNull(),
                -32602, "A comparison reference is required");
        const auto region = viewport(area, changed, view, p["padding"].toInt(24));
        if (view.contains("layers") || view.contains("overrides")) {
            layerPixels += qint64(region.width()) * region.height();
            require(layerPixels <= 64LL * 1024 * 1024, -32602, "Reduce the layer view crops");
        }
        const double factor = qMin<double>(view["view_scale"].toInt(1), double(limit) / qMax(region.width(), region.height()));
        const QSize size(qMax(1, qRound(region.width() * factor)), qMax(1, qRound(region.height() * factor)));
        widths[i % columns] = qMax(widths[i % columns], size.width());
        heights[i / columns] = qMax(heights[i / columns], size.height());
        panels.append(Panel{source, view["mode"].toString("color"), view["mirror"].toBool(), region, QRect(QPoint(), size)});
    }
    constexpr int gap = 4;
    int width = (columns - 1) * gap, height = (rows - 1) * gap;
    for (int w : widths) width += w;
    for (int h : heights) height += h;
    require(qint64(width) * height <= 16LL * 1024 * 1024, -32602, "Study board too large. Reduce max_side");
    QImage board(width, height, QImage::Format_RGBA8888);
    require(!board.isNull(), -32003, "Could not allocate the study board");
    board.fill(Qt::transparent);
    QJsonArray layout;
    for (int i = 0; i < count; ++i) {
        auto &panel = panels[i];
        const int col = i % columns, row = i / columns;
        int x = (widths[col] - panel.rect.width()) / 2, y = (heights[row] - panel.rect.height()) / 2;
        for (int j = 0; j < col; ++j) x += widths[j] + gap;
        for (int j = 0; j < row; ++j) y += heights[j] + gap;
        panel.rect.moveTo(x, y);
        const auto view = views.at(i).toObject();
        QImage frame;
        if (view.contains("overrides")) {
            const auto preview = renderStudyOverrides(image, view["overrides"].toArray(), panel.area,
                                                      current, panel.area.topLeft() - area.topLeft());
            frame = renderPanel(panel, preview, before, panel.area.topLeft());
        } else if (view.contains("layers")) {
            const auto device = observationDevice(image, view, panel.area);
            const auto subset = device->convertToQImage(nullptr, panel.area).convertToFormat(QImage::Format_RGBA8888);
            require(!subset.isNull(), -32003, "Could not composite the study layers");
            frame = renderPanel(panel, subset, before, panel.area.topLeft());
        } else {
            frame = renderPanel(panel, current, before, area.topLeft());
        }
        // Copy straight RGBA bytes, including RGB held under zero alpha.
        for (int j = 0; j < frame.height(); ++j)
            std::memcpy(board.scanLine(y + j) + 4 * x, frame.constScanLine(j), frame.width() * 4);
        QJsonObject info{{"source", panel.source}, {"mode", panel.mode}, {"mirror", panel.mirror},
                         {"area", paintBounds(panel.area)}, {"rect", paintBounds(panel.rect)},
                         {"scale_x", double(frame.width()) / panel.area.width()},
                         {"scale_y", double(frame.height()) / panel.area.height()}};
        if (view.contains("layers")) info["layers"] = view["layers"];
        if (view.contains("overrides")) info["overrides"] = view["overrides"];
        layout.append(info);
    }
    auto response = pngBlock(board);
    response["panels"] = layout;
    return response;
}
}
