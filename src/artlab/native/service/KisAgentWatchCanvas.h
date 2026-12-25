// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <QBrush>
#include <QImage>
#include <QTransform>
#include <QWidget>
#include <functional>

class QLabel;
class QToolButton;

namespace KisAgent {

// All transforms and decorations belong to the spectator. Image coordinates
// always refer to the original document, even for a reduced preview frame.
class WatchCanvas final : public QWidget
{
public:
    explicit WatchCanvas(QWidget *parent);
    void setFrame(const QImage &image, QSize sourceSize, qint64 revision);
    void setAnnotating(bool enabled);
    QTransform imageToWidget() const;
    qint64 revision() const { return m_revision; }
    bool hasFrame() const { return !m_frame.isNull(); }
    const QImage &frame() const { return m_frame; }
    QSize sourceSize() const { return m_source; }

    void setComparison(const QImage &other, const QString &label, bool sideBySide);
    void setPeek(const QImage &other);
    void setPure(bool enabled);
    void setEffects(QPointF tip, qreal size, QColor color, QRectF area, const QImage &heat);
    std::function<void(QPointF)> hovered;
    std::function<void()> togglePure;
    std::function<void()> exitCompare;

protected:
    void resizeEvent(QResizeEvent *) override;
    void paintEvent(QPaintEvent *) override;
    void wheelEvent(QWheelEvent *) override;
    void mousePressEvent(QMouseEvent *) override;
    void mouseReleaseEvent(QMouseEvent *) override;
    void mouseMoveEvent(QMouseEvent *) override;
    void mouseDoubleClickEvent(QMouseEvent *) override;
    bool event(QEvent *) override;

private:
    bool comparing() const;
    bool onDivider(QPointF position) const;
    int paneOrigin() const;
    QPointF paneCenter() const;
    QPointF mainPosition(QPointF position) const;
    void layoutCanvas();
    void zoom(qreal scale, QPointF pivot);
    void resetDrag();
    void drawEffects(QPainter &painter, const QRectF &target) const;

    QImage m_frame;
    QSize m_source;
    qint64 m_revision = -1;
    qreal m_scale = 1.0;
    qreal m_fitScale = 1.0;
    QPointF m_offset;
    QPointF m_drag;
    Qt::MouseButton m_button = Qt::NoButton;
    bool m_fit = true;
    bool m_annotating = false;
    bool m_pure = false;
    QBrush m_checker;

    QImage m_comparison;
    QImage m_peek;
    QString m_label;
    bool m_sideBySide = false;
    bool m_splitting = false;
    qreal m_split = .48;

    QPointF m_tip{-1, -1};
    qreal m_tipSize = 0;
    QColor m_tipColor;
    QRectF m_area;
    QImage m_heat;

    QWidget *m_lens;
    QToolButton *m_percent;
    QToolButton *m_minus;
    QToolButton *m_plus;
    QToolButton *m_quiet;
    QToolButton *m_back;
    QLabel *m_sourceName;
    QToolButton *m_exit;
};

}
