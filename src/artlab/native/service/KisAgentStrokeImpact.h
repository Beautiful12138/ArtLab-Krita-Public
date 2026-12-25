// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include "KisAgentLayerGeometry.h"
#include "KisAgentWorkspace.h"
#include "kis_image.h"
#include "kis_paint_device.h"
#include "kis_paint_information.h"
#include "kis_node.h"
#include "kis_paintop_preset.h"
#include "kis_resources_snapshot.h"
#include "kis_selection.h"
#include <QImage>
#include <QLineF>
#include <climits>
#include <cmath>
#include <new>

namespace KisAgent {

// One local observation, tied to the same resources as the actual freehand
// stroke. Never paint again to find out what the brush might have done.
class StrokeImpact
{
    struct Changes {
        QRect bounds;
        int count = 0;
        qint64 red = 0, green = 0, blue = 0, alpha = 0;

        void add(QPoint pixel, QRgb color)
        {
            bounds |= QRect(pixel, pixel);
            ++count;
            red += qRed(color);
            green += qGreen(color);
            blue += qBlue(color);
            alpha += qAlpha(color);
        }

        QJsonObject summary() const
        {
            QJsonValue mean = QJsonValue::Null;
            if (count) {
                const double n = count;
                mean = QJsonArray{red / n, green / n, blue / n, alpha / n};
            }
            return {{"changed_pixels", count}, {"bounds", paintBounds(bounds)}, {"mean_after_rgba", mean}};
        }
    };

    struct Section {
        QPointF center, normal;
        QJsonValue selectionAlpha = QJsonValue::Null;
    };

    KisImageSP m_image;
    KisNodeSP m_node;
    QRect m_area;
    QImage m_target, m_visible;
    bool m_selectionActive = false;
    Section m_start, m_middle, m_end;

    QImage read(KisPaintDeviceSP device) const
    {
        if (!device) return {};
        return device->convertToQImage(nullptr, m_area).convertToFormat(QImage::Format_ARGB32);
    }

    // Some brushes stamp RGB into the transparent corners of the dab.
    // These pixels carry no paint and must not count as hidden ink.
    static bool differs(QRgb a, QRgb b)
    {
        return a != b && (qAlpha(a) || qAlpha(b));
    }

    QJsonObject section(const Section &probe, const QImage &after) const
    {
        auto changed = [&](QPointF p) {
            const auto pixel = p.toPoint() - m_area.topLeft();
            return after.valid(pixel) && differs(after.pixel(pixel), m_target.pixel(pixel));
        };
        QJsonValue width = QJsonValue::Null;
        if (!probe.normal.isNull() && !probe.selectionAlpha.isNull()) {
            // Count only the connected run through the center. A separated
            // scatter dab or a second crossing is not part of this width.
            double span = 0;
            if (changed(probe.center)) {
                constexpr double step = 0.25;
                for (int sign : {-1, 1}) {
                    for (double d = step / 2; changed(probe.center + sign * d * probe.normal); d += step)
                        span += step;
                }
            }
            width = span;
        }
        return {{"x", probe.center.x()}, {"y", probe.center.y()},
                {"width_px", width}, {"selection_alpha", probe.selectionAlpha}};
    }

public:
    void capture(KisResourcesSnapshotSP snapshot, const QVector<KisPaintInformation> &samples)
    {
        m_image = snapshot->image();
        m_node = snapshot->currentNode();
        const auto brush = brushInfoFromPreset(snapshot->currentPaintOpPreset());
        const double scatter = qMax(brush["scatter_x"].toDouble(), brush["scatter_y"].toDouble());
        const double extent = brush["size"].toDouble() * (1 + scatter);
        require(std::isfinite(extent) && extent >= 0 && extent < INT_MAX / 4, -32003,
                "Cannot determine the feedback margin for this brush");
        const int margin = qMax(16, int(std::ceil(extent)) + 2);
        double length = 0;
        auto previous = samples.front().pos();
        for (const auto &sample : samples) {
            const auto pos = sample.pos();
            m_area |= QRect(pos.toPoint(), pos.toPoint());
            length += QLineF(previous, pos).length();
            previous = pos;
        }
        m_area = m_area.adjusted(-margin, -margin, margin, margin).intersected(m_image->bounds());
        require(!m_area.isEmpty() && qint64(m_area.width()) * m_area.height() <= 4LL * 1024 * 1024,
                -32602, "Stroke feedback needs a nonempty canvas area of at most 4194304 pixels");

        m_image->waitForDone();
        const auto selection = snapshot->activeSelection();
        m_selectionActive = bool(selection);
        auto at = [&](double distance) {
            Section probe;
            probe.center = samples.front().pos();
            double traveled = 0;
            for (int i = 1; i < samples.size(); ++i) {
                const QLineF segment(samples[i - 1].pos(), samples[i].pos());
                const double len = segment.length();
                if (len > 0 && traveled + len >= distance) {
                    probe.center = segment.pointAt((distance - traveled) / len);
                    probe.normal = QPointF(-segment.dy(), segment.dx()) / len;
                    break;
                }
                traveled += len;
            }
            const auto pixel = probe.center.toPoint();
            if (m_area.contains(pixel))
                probe.selectionAlpha = selection ? selection->selected(pixel.x(), pixel.y()) : 255;
            return probe;
        };
        m_start = at(0);
        m_middle = at(length / 2);
        m_end = at(length);
        m_target = read(m_node->paintDevice());
        m_visible = read(m_image->projection());
        require(m_target.size() == m_area.size() && m_visible.size() == m_area.size(), -32003,
                "Could not read the canvas before stroke feedback");
    }

    QJsonObject finish() const
    {
        // The stroke is already committed. Even a failed second observation
        // must return a successful edit to callers and to native history.
        const QJsonObject unavailable{{"available", false}, {"area", paintBounds(m_area)},
                                      {"reason", "Could not read the canvas after the stroke"}};
        try {
            const auto target = read(m_node->paintDevice());
            const auto visible = read(m_image->projection());
            if (target.size() != m_area.size() || visible.size() != m_area.size()) return unavailable;
            Changes paint, merged;
            int hidden = 0;
            for (int y = 0; y < m_area.height(); ++y) {
                const auto *beforePaint = reinterpret_cast<const QRgb *>(m_target.constScanLine(y));
                const auto *afterPaint = reinterpret_cast<const QRgb *>(target.constScanLine(y));
                const auto *beforeView = reinterpret_cast<const QRgb *>(m_visible.constScanLine(y));
                const auto *afterView = reinterpret_cast<const QRgb *>(visible.constScanLine(y));
                for (int x = 0; x < m_area.width(); ++x) {
                    const bool changed = differs(beforePaint[x], afterPaint[x]);
                    const bool seen = differs(beforeView[x], afterView[x]);
                    if (!changed && !seen) continue;
                    const QPoint pixel = m_area.topLeft() + QPoint(x, y);
                    if (changed) paint.add(pixel, afterPaint[x]);
                    if (seen) merged.add(pixel, afterView[x]);
                    if (changed && !seen) ++hidden;
                }
            }
            const auto bounds = paint.bounds | merged.bounds;
            const bool touches = !bounds.isEmpty() && !m_area.contains(bounds, true);
            const QJsonObject sections{{"start", section(m_start, target)}, {"middle", section(m_middle, target)},
                                       {"end", section(m_end, target)}};
            return {{"available", true}, {"area", paintBounds(m_area)}, {"touches_edges", touches},
                    {"target", paint.summary()}, {"visible", merged.summary()}, {"hidden_pixels", hidden},
                    {"selection_active", m_selectionActive}, {"sections", sections}};
        } catch (const std::bad_alloc &) {
            return unavailable;
        }
    }
};
}
