// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "KisAgentWorkspace.h"
#include "kis_paint_device.h"
#include <QPolygonF>
#include <cmath>

namespace KisAgent {
namespace Warp {

inline QPointF point(const QJsonObject &p) { return {p["x"].toDouble(), p["y"].toDouble()}; }
inline QPointF delta(const QJsonObject &p) { return {p["dx"].toDouble(), p["dy"].toDouble()}; }
inline double cross(QPointF a, QPointF b) { return a.x()*b.y() - a.y()*b.x(); }

// A source rectangle maps to a convex bilinear patch a + b*u + c*v + d*u*v.
// Keeping the outside ring fixed makes the warp meet the untouched image.
struct Patch {
    QRectF from;
    QRect bounds;
    QPointF a, b, c, d;

    bool inverse(QPointF &p) const
    {
        // Solve cross(p-a-c*v, b+d*v) = 0 for the positive-Jacobian root.
        const auto q = p - a;
        const double A = cross(d, c), B = cross(q, d) + cross(b, c), C = cross(q, b);
        const double disc = B*B - 4*A*C;
        if (disc < 0) return false;
        const double den = B + std::sqrt(disc);
        if (den <= 0) return false;
        const double v = -2*C / den;
        constexpr double epsilon = 1e-8;
        if (v < -epsilon || v > 1 + epsilon) return false;
        const auto row = b + d*v;
        const double u = QPointF::dotProduct(q - c*v, row) / QPointF::dotProduct(row, row);
        if (!std::isfinite(u) || u < -epsilon || u > 1 + epsilon) return false;
        p = from.topLeft() + QPointF(from.width()*u, from.height()*v);
        return true;
    }
};

struct Push {
    QPointF end, displacement;
    double radiusSquared;
    void inverse(QPointF &p) const
    {
        const auto diff = p - end;
        const double weight = 1.0 - QPointF::dotProduct(diff, diff) / radiusSquared;
        if (weight > 0) p -= displacement * (weight*weight);
    }
};

struct Field {
    QVector<Patch> patches;
    QVector<Push> pushes;
    QRect area;

    void mesh(const QJsonArray &values, const QRect &canvas)
    {
        QVector<QPointF> src, dest;
        int columns = 0;
        bool changed = false;
        for (const auto &value : values) {
            const auto p = value.toObject();
            const auto a = point(p);
            if (!src.isEmpty() && !columns && a.y() != src[0].y()) columns = int(src.size());
            const auto b = a + delta(p);
            require(QRectF(canvas).contains(a) && QRectF(canvas).contains(b), -32602, "Mesh exceeds canvas");
            src.append(a);
            dest.append(b);
            changed |= a != b;
        }
        const int count = int(src.size());
        require(changed && columns >= 3 && count % columns == 0 && count / columns >= 3, -32602,
                "Expected a changed rectangular mesh of at least 3 x 3 points");
        for (int i = 0; i < count; ++i) {
            const int col = i % columns;
            require(src[i].x() == src[col].x() && src[i].y() == src[i-col].y()
                    && (!col || src[i].x() - src[i-1].x() >= 1)
                    && (i < columns || src[i].y() - src[i-columns].y() >= 1),
                    -32602, "Expected a row-major mesh with at least one pixel between source lines");
            if (!col || col == columns - 1 || i < columns || i >= count-columns)
                require(src[i] == dest[i], -32602, "Keep the outside mesh ring fixed");
            if (!col || i < columns) continue;
            const int j = i-columns-1;
            const QPolygonF quad{dest[j], dest[j+1], dest[i], dest[i-1]};
            for (int k = 0; k < 4; ++k)
                require(cross(quad[(k+1)%4]-quad[k], quad[(k+2)%4]-quad[(k+1)%4]) > 1e-5,
                        -32602, "Mesh would fold or collapse a cell");
            const auto a = quad[0], b = quad[1]-a, c = quad[3]-a;
            const auto bounds = quad.boundingRect().toAlignedRect();
            patches.append(Patch{QRectF(src[j],src[i]), bounds, a, b, c, quad[2]-a-b-c});
            area |= bounds;
        }
    }

    void liquify(const QJsonArray &values, const QRect &canvas)
    {
        for (const auto &value : values) {
            const auto p = value.toObject();
            const auto shift = delta(p), end = point(p) + shift;
            const double r = p["radius"].toDouble();
            // The radial falloff has a maximum slope of 8/(3*sqrt(3)*r).
            // A half-radius push keeps the inverse one-to-one.
            require(!shift.isNull() && QPointF::dotProduct(shift, shift) <= .25*r*r
                    && QRectF(canvas).contains(point(p)) && QRectF(canvas).contains(end),
                    -32602, "Keep push endpoints on the canvas and move by up to half the radius");
            pushes.append(Push{end, shift, r*r});
            area |= QRectF(end.x()-r, end.y()-r, 2*r, 2*r).toAlignedRect();
        }
    }

    QRect apply(KisPaintDeviceSP output, const QRect &canvas) const
    {
        const auto rect = area.adjusted(-1,-1,1,1);
        const qint64 pixels = qint64(rect.width())*rect.height();
        require(!area.isEmpty() && pixels <= 16*1024*1024 && pixels*(patches.size()+pushes.size()) <= 64*1024*1024,
                -32003, "Reduce local warp area or number of controls");
        QByteArray data(pixels*4, Qt::Uninitialized);
        output->readBytes(reinterpret_cast<quint8 *>(data.data()), rect);
        auto result = data;
        auto *dst = reinterpret_cast<quint8 *>(result.data());
        const auto *src = reinterpret_cast<const quint8 *>(data.constData());
        const int stride = rect.width()*4;
        const auto affected = area & canvas;
        for (int y = affected.top(); y <= affected.bottom(); ++y) {
            for (int x = affected.left(); x <= affected.right(); ++x) {
                const QPointF center(x+.5, y+.5);
                QPointF s = center;
                for (const auto &cell : patches)
                    if (cell.bounds.contains(x,y) && cell.inverse(s)) break;
                for (auto it = pushes.crbegin(); it != pushes.crend(); ++it) it->inverse(s);
                if (s == center) continue;
                s -= QPointF(rect.left()+.5, rect.top()+.5);
                const int i = int(std::floor(s.x())), j = int(std::floor(s.y()));
                require(i >= 0 && j >= 0 && i+1 < rect.width() && j+1 < rect.height(),
                        -32003, "Warp sample outside the working region");
                const double u = s.x()-i, v = s.y()-j;
                const double weight[4] = {(1-u)*(1-v), u*(1-v), (1-u)*v, u*v};
                const auto *a = src + j*stride + i*4;
                const quint8 *neighbors[4] = {a, a+4, a+stride, a+stride+4};
                // Sample the original only once, in premultiplied RGBA.
                double channels[4]{};
                for (int k = 0; k < 4; ++k) {
                    const double alpha = weight[k] * neighbors[k][3];
                    channels[3] += alpha;
                    for (int ch = 0; ch < 3; ++ch) channels[ch] += alpha * neighbors[k][ch];
                }
                auto *pixel = dst + (y-rect.top())*stride + (x-rect.left())*4;
                if (!pixel[3] && channels[3] < 0.5) continue;
                pixel[3] = quint8(qRound(channels[3]));
                for (int ch = 0; ch < 3; ++ch)
                    pixel[ch] = pixel[3] ? quint8(qRound(channels[ch]/channels[3])) : 0;
            }
        }
        require(result != data, -32003, "Local warp did not change any pixels");
        output->writeBytes(dst, rect);
        return affected;
    }
};
}
}
