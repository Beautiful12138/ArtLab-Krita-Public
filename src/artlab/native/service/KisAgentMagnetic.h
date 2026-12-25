// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "KisAgentWorkspace.h"
#include "kis_image.h"
#include "kis_paint_device.h"
#include <QImage>
#include <QLineF>
#include <QPolygonF>
#include <algorithm>
#include <cmath>

namespace KisAgent {

// Each authored segment defines a narrow search strip. At each station choose
// an offset along the normal, penalising distance and abrupt changes. Only
// evaluate this document's merged paint, never a reference or external image.
inline QPolygonF magneticLasso(KisImageSP image, const QPolygonF &vertices, int radius)
{
    const int pad = radius + 2;
    const QRect area = vertices.boundingRect().toAlignedRect().adjusted(-pad, -pad, pad, pad)
                        .intersected(image->bounds());
    require(!area.isEmpty() && qint64(area.width()) * area.height() <= 32LL * 1024 * 1024,
            -32602, "Reduce the magnetic lasso area to 32 Mi pixels");
    const auto source = image->projection()->convertToQImage(nullptr, area)
                        .convertToFormat(QImage::Format_ARGB32_Premultiplied);
    require(!source.isNull(), -32003, "Cannot read magnetic lasso source");
    auto sample = [&](QPointF p) {
        return source.pixel(qBound(area.left(), int(std::floor(p.x())), area.right()) - area.x(),
                            qBound(area.top(), int(std::floor(p.y())), area.bottom()) - area.y());
    };
    const int width = 2 * radius + 1;
    QPolygonF result;
    for (qsizetype i = 0; i < vertices.size(); ++i) {
        const QLineF edge(vertices[i], vertices[(i + 1) % vertices.size()]);
        if (edge.length() < 0.01) continue;
        const int steps = int(std::ceil(edge.length()));
        require(result.size() + steps + 1 <= 32768, -32602, "Shorten the magnetic lasso perimeter");
        const QPointF normal(-edge.dy() / edge.length(), edge.dx() / edge.length());
        QVector<int> prev(width, 0), next(width, 0);
        QVector<quint8> parent((steps + 1) * width);
        for (int j = 0; j <= steps; ++j) {
            const auto center = edge.pointAt(double(j) / steps);
            for (int k = 0; k < width; ++k) {
                const auto pos = center + normal * (k - radius);
                const auto a = sample(pos - normal * 0.5), b = sample(pos + normal * 0.5);
                const int contrast = std::max({qAbs(qRed(a) - qRed(b)), qAbs(qGreen(a) - qGreen(b)),
                                               qAbs(qBlue(a) - qBlue(b)), qAbs(qAlpha(a) - qAlpha(b))});
                int best = prev[k], from = k;
                for (int h : {k - 1, k + 1}) {
                    if (h >= 0 && h < width && prev[h] + 14 < best) {
                        best = prev[h] + 14;
                        from = h;
                    }
                }
                parent[j * width + k] = quint8(from);
                next[k] = best + 4 * qAbs(k - radius) - qMax(0, contrast - 12);
            }
            prev.swap(next);
        }
        int k = int(std::min_element(prev.cbegin(), prev.cend()) - prev.cbegin());
        const auto start = result.size();
        result.resize(start + steps + 1);
        for (int j = steps; j >= 0; --j) {
            const auto pos = edge.pointAt(double(j) / steps) + normal * (k - radius);
            result[start + j] = QPointF(qBound(0., pos.x(), double(image->width())),
                                        qBound(0., pos.y(), double(image->height())));
            k = parent[j * width + k];
        }
    }
    require(result.size() >= 3, -32602, "Magnetic lasso has no contour");
    return result;
}
}
