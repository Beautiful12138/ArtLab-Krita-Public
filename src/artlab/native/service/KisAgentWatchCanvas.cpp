// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentWatchCanvas.h"

#include <QLabel>
#include <QMouseEvent>
#include <QPainter>
#include <QToolButton>
#include <QWheelEvent>
#include <cmath>

namespace KisAgent {
namespace {
enum class Glyph { Minus, Plus, Fit, Expand, Shrink, Close };

QIcon icon(Glyph glyph)
{
    QPixmap pix(48, 48);
    pix.fill(Qt::transparent);
    QPainter p(&pix);
    p.scale(2, 2);
    p.setRenderHint(QPainter::Antialiasing);
    p.setPen(QPen(QColor("#e1e1e9"), 1.75, Qt::SolidLine, Qt::RoundCap, Qt::RoundJoin));
    switch (glyph) {
    case Glyph::Plus:
        p.drawLine(12, 5, 12, 19);
        [[fallthrough]];
    case Glyph::Minus:
        p.drawLine(5, 12, 19, 12);
        break;
    case Glyph::Close:
        p.drawLine(6, 6, 18, 18);
        p.drawLine(18, 6, 6, 18);
        break;
    case Glyph::Fit:
    case Glyph::Expand:
    case Glyph::Shrink: {
        if (glyph == Glyph::Fit) p.drawRect(QRect(8, 7, 8, 10));
        const int corner = glyph == Glyph::Shrink ? -3 : -9;
        const int end = glyph == Glyph::Shrink ? -9 : -4;
        p.translate(12, 12);
        for (int i = 0; i < 4; ++i) {
            p.drawLine(corner, corner, corner, end);
            p.drawLine(corner, corner, end, corner);
            p.rotate(90);
        }
        break;
    }
    }
    p.end();
    return QIcon(pix);
}

QToolButton *button(QWidget *parent, Glyph glyph, const QString &label)
{
    auto *b = new QToolButton(parent);
    b->setFocusPolicy(Qt::NoFocus);
    b->setAccessibleName(label);
    b->setToolTip(label);
    b->setIcon(icon(glyph));
    b->setIconSize({17, 17});
    b->setCursor(Qt::PointingHandCursor);
    return b;
}

void divider(QPainter &p, int x, int height)
{
    p.fillRect(x - 2, 0, 4, height, QColor(0, 0, 0, 48));
    p.fillRect(x - 1, 0, 2, height, QColor("#f8f7ff"));
    p.save();
    p.translate(x, height / 2);
    p.setRenderHint(QPainter::Antialiasing);
    p.setPen(Qt::NoPen);
    p.setBrush(QColor(0, 0, 0, 36));
    p.drawEllipse(QPoint(0, 1), 20, 20);
    p.setBrush(QColor("#f6f4ff"));
    p.drawEllipse(QPoint(), 18, 18);
    p.setPen(QPen(QColor("#363548"), 1.4, Qt::SolidLine, Qt::RoundCap, Qt::RoundJoin));
    for (int side : {-1, 1}) {
        p.drawLine(6 * side, 0, 2 * side, -4);
        p.drawLine(6 * side, 0, 2 * side, 4);
    }
    p.restore();
}
}

WatchCanvas::WatchCanvas(QWidget *parent) : QWidget(parent)
{
    setObjectName("artlabWatchCanvas");
    setAttribute(Qt::WA_OpaquePaintEvent);
    setCursor(Qt::OpenHandCursor);
    setMouseTracking(true);
    QPixmap squares(16, 16);
    squares.fill(QColor("#393a43"));
    QPainter tile(&squares);
    tile.fillRect(0, 0, 8, 8, QColor("#4a4a52"));
    tile.fillRect(8, 8, 8, 8, QColor("#4a4a52"));
    tile.end();
    m_checker = QBrush(squares);

    const auto floating = QStringLiteral("background:rgba(43,44,51,242); border:1px solid #44454e; border-radius:10px;");
    const auto badge = QStringLiteral("background:rgba(33,34,43,232); border:1px solid #44454e; border-radius:6px;"
                                      "font-size:12px; color:#f4f3fb;");
    m_lens = new QWidget(this);
    m_lens->setObjectName("artlabLens");
    m_lens->setCursor(Qt::ArrowCursor);
    m_lens->setAttribute(Qt::WA_NoMousePropagation);
    m_lens->setStyleSheet(QStringLiteral(
        "#artlabLens {%1} QToolButton {color:#e1e1e9; background:transparent; border:0; border-radius:6px;"
        "font-size:13px; font-weight:500} QToolButton:hover {background:#3a3b44}").arg(floating));
    m_lens->resize(166, 40);
    m_minus = button(m_lens, Glyph::Minus, QStringLiteral("缩小"));
    m_minus->setGeometry(4, 4, 32, 32);
    m_percent = button(m_lens, Glyph::Fit, QStringLiteral("原始尺寸"));
    m_percent->setIcon(QIcon());
    m_percent->setToolButtonStyle(Qt::ToolButtonTextOnly);
    m_percent->setGeometry(36, 4, 52, 32);
    m_plus = button(m_lens, Glyph::Plus, QStringLiteral("放大"));
    m_plus->setGeometry(88, 4, 32, 32);
    auto *separator = new QWidget(m_lens);
    separator->setGeometry(124, 12, 1, 16);
    separator->setStyleSheet("background:#40414a");
    auto *fit = button(m_lens, Glyph::Fit, QStringLiteral("适应窗口（双击）"));
    fit->setGeometry(130, 4, 32, 32);
    connect(m_minus, &QToolButton::clicked, this, [this] { zoom(m_scale / 1.25, paneCenter()); });
    connect(m_plus, &QToolButton::clicked, this, [this] { zoom(m_scale * 1.25, paneCenter()); });
    connect(m_percent, &QToolButton::clicked, this, [this] { zoom(1, paneCenter()); });
    connect(fit, &QToolButton::clicked, this, [this] { m_fit = true; layoutCanvas(); });

    m_quiet = button(this, Glyph::Expand, QStringLiteral("纯净观赏（Tab）"));
    m_back = button(this, Glyph::Shrink, QStringLiteral("退出纯净（Esc）"));
    m_back->setText(QStringLiteral("退出纯净"));
    m_back->setToolButtonStyle(Qt::ToolButtonTextBesideIcon);
    for (auto *b : {m_quiet, m_back}) {
        b->setStyleSheet(QStringLiteral("QToolButton {%1 color:#e1e1e9; font-size:13px;}"
                                        "QToolButton:hover {background:#3a3b44}").arg(floating));
        connect(b, &QToolButton::clicked, this, [this] { if (togglePure) togglePure(); });
    }

    m_sourceName = new QLabel(this);
    m_sourceName->setTextFormat(Qt::PlainText);
    m_sourceName->setAlignment(Qt::AlignCenter);
    m_sourceName->setAttribute(Qt::WA_TransparentForMouseEvents);
    m_sourceName->setStyleSheet(badge);
    m_exit = button(this, Glyph::Close, QStringLiteral("退出对照"));
    m_exit->setText(QStringLiteral("当前画面"));
    m_exit->setToolButtonStyle(Qt::ToolButtonTextBesideIcon);
    m_exit->setLayoutDirection(Qt::RightToLeft);
    m_exit->setStyleSheet(QStringLiteral("QToolButton {%1} QToolButton:hover {background:#3a3b44}").arg(badge));
    connect(m_exit, &QToolButton::clicked, this, [this] { if (exitCompare) exitCompare(); });
    layoutCanvas();
}

void WatchCanvas::setFrame(const QImage &image, QSize sourceSize, qint64 revision)
{
    if (image.isNull() || sourceSize.isEmpty() || revision < m_revision) return;
    if (sourceSize != m_source) m_fit = true;
    m_source = sourceSize;
    m_frame = image;
    m_revision = revision;
    layoutCanvas();
}

void WatchCanvas::setComparison(const QImage &other, const QString &label, bool sideBySide)
{
    resetDrag();
    m_comparison = other;
    m_label = label;
    m_sideBySide = sideBySide;
    layoutCanvas();
}

void WatchCanvas::setPeek(const QImage &other)
{
    resetDrag();
    m_peek = other;
    layoutCanvas();
}

void WatchCanvas::setPure(bool enabled)
{
    if (m_pure == enabled) return;
    m_pure = enabled;
    resetDrag();
    layoutCanvas();
}

void WatchCanvas::setAnnotating(bool enabled)
{
    if (m_annotating == enabled) return;
    m_annotating = enabled;
    resetDrag();
    layoutCanvas();
}

void WatchCanvas::setEffects(QPointF tip, qreal size, QColor color, QRectF area, const QImage &heat)
{
    m_tip = tip;
    m_tipSize = size;
    m_tipColor = color;
    m_area = area;
    m_heat = heat;
    update();
}

bool WatchCanvas::comparing() const
{
    return hasFrame() && !m_pure && !m_annotating && !m_comparison.isNull() && m_peek.isNull();
}

bool WatchCanvas::onDivider(QPointF position) const
{
    return comparing() && !m_sideBySide && qAbs(position.x() - m_split * width()) <= 16;
}

int WatchCanvas::paneOrigin() const
{
    return comparing() && m_sideBySide ? width() / 2 : 0;
}

QPointF WatchCanvas::paneCenter() const
{
    return {(width() + paneOrigin()) / 2., height() / 2.};
}

QPointF WatchCanvas::mainPosition(QPointF position) const
{
    const int origin = paneOrigin();
    if (position.x() < origin) position.rx() += origin;
    return position;
}

QTransform WatchCanvas::imageToWidget() const
{
    const QPointF topLeft = paneCenter() + m_offset - QPointF(m_source.width(), m_source.height()) * (m_scale / 2);
    return QTransform(m_scale, 0, 0, m_scale, topLeft.x(), topLeft.y());
}

void WatchCanvas::layoutCanvas()
{
    const int margin = window()->width() > 1100 ? 18 : window()->width() > 590 ? 12 : 9;
    const int bottom = height() - margin - 40;
    const bool toolbar = hasFrame() && !m_pure && !m_annotating && bottom >= 0;
    m_lens->move(margin, bottom);
    m_lens->setVisible(toolbar && width() >= 166 + margin);
    m_quiet->setGeometry(margin + 175, bottom, 40, 40);
    m_quiet->setVisible(toolbar && width() >= 215 + margin);
    m_back->setGeometry(width() - 240, 16, 104, 40);
    m_back->setVisible(m_pure);
    m_exit->setGeometry(width() - 116, 16, 100, 30);
    m_exit->setVisible(comparing());
    m_sourceName->setVisible(comparing() && width() > 190);
    if (!hasFrame()) return;

    const int w = width() - paneOrigin();
    const int h = height();
    const qreal pad = qBound(9, qRound(qMin(w, h) * .038), 32);
    const qreal full = qMin((w - 2 * pad) / m_source.width(), (h - 2 * pad) / m_source.height());
    const bool dock = !m_pure && (w - full * m_source.width()) / 2 < 228 &&
                      (h - full * m_source.height()) / 2 < 66;
    const int reserve = dock ? 50 : 0;
    const int head = comparing() ? 36 : 0;
    if (comparing()) {
        const auto metrics = m_sourceName->fontMetrics();
        const auto label = metrics.elidedText(m_label, Qt::ElideRight, qMax(0, width() - 176));
        m_sourceName->setText(label);
        m_sourceName->setGeometry(16, 16, metrics.horizontalAdvance(label) + 26, 30);
    }
    m_fitScale = qBound(.0001, qMin(full, (h - 2 * pad - reserve - head) / m_source.height()), 8.);
    if (m_fit) {
        m_scale = m_fitScale;
        m_offset = QPointF(0, (head - reserve) / 2.);
    }
    const auto limit = [](qreal value, qreal extent, qreal image) {
        const qreal edge = qMax(0., (extent + image) / 2 - qMin(55., image));
        return qBound(-edge, value, edge);
    };
    m_offset.setX(limit(m_offset.x(), w, m_source.width() * m_scale));
    m_offset.setY(limit(m_offset.y(), h, m_source.height() * m_scale));
    m_percent->setText(QString::number(m_scale * 100, 'f', m_scale < .1 ? 1 : 0) + "%");
    m_minus->setEnabled(m_scale > qMin(.1, m_fitScale));
    m_plus->setEnabled(m_scale < 8);
    update();
}

void WatchCanvas::resizeEvent(QResizeEvent *) { layoutCanvas(); }

void WatchCanvas::drawEffects(QPainter &p, const QRectF &target) const
{
    if (m_pure || !m_peek.isNull()) return;
    p.setClipRect(target, Qt::IntersectClip);
    if (!m_heat.isNull()) {
        p.fillRect(target, QColor(20, 20, 40, 83));
        p.setRenderHint(QPainter::SmoothPixmapTransform);
        p.drawImage(target, m_heat);
    }
    p.setRenderHint(QPainter::Antialiasing);
    if (!m_area.isEmpty()) {
        const auto box = imageToWidget().mapRect(m_area).adjusted(-3, -3, 3, 3);
        p.setPen(QPen(QColor(53, 36, 25, 85), 4));
        p.drawRoundedRect(box, 8, 8);
        QPen outline(QColor("#ffdca2"), 2);
        outline.setDashPattern({4., 2.5});
        p.setPen(outline);
        p.drawRoundedRect(box, 8, 8);
    }
    if (m_tip.x() >= 0 && m_tip.y() >= 0) {
        const QPointF point = imageToWidget().map(m_tip);
        const qreal radius = qMax(4.5, m_tipSize * m_scale / 2);
        p.setPen(QPen(QColor(48, 48, 67, 190), 3.5));
        p.drawEllipse(point, radius, radius);
        p.setPen(QPen(Qt::white, 1.5));
        p.drawEllipse(point, radius, radius);
        p.setPen(QPen(QColor("#f6f5ff"), 1));
        p.setBrush(m_tipColor.isValid() ? m_tipColor : QColor("#f6f5ff"));
        p.drawEllipse(point, qMin(3., radius * .34), qMin(3., radius * .34));
    }
}

void WatchCanvas::paintEvent(QPaintEvent *)
{
    QPainter p(this);
    p.fillRect(rect(), QColor("#16171b"));
    if (!hasFrame()) return;
    const int origin = paneOrigin();
    const int cut = !comparing() ? 0 : m_sideBySide ? origin : qRound(m_split * width());
    const QRectF target = imageToWidget().mapRect(QRectF(QPointF(), m_source));
    // Paint disjoint clips so transparent reference pixels cannot reveal
    // the current document behind them. The preview may be downsampled.
    auto pane = [&](const QImage &image, const QRect &clip, const QRectF &area, bool current) {
        p.save();
        p.setClipRect(clip);
        if (image.hasAlphaChannel()) p.fillRect(area, m_checker);
        p.setRenderHint(QPainter::SmoothPixmapTransform, area.width() < image.width() * 2.);
        p.drawImage(area, image);
        if (current) drawEffects(p, area);
        p.restore();
    };
    if (comparing())
        pane(m_comparison, QRect(0, 0, cut, height()), target.translated(-origin, 0), false);
    pane(m_peek.isNull() ? m_frame : m_peek, QRect(cut, 0, width() - cut, height()), target, true);
    if (comparing()) {
        if (m_sideBySide) p.fillRect(cut, 0, 1, height(), QColor("#373840"));
        else divider(p, cut, height());
    }
}

void WatchCanvas::zoom(qreal requested, QPointF pivot)
{
    if (!hasFrame()) return;
    const QPointF distance = pivot - paneCenter();
    const qreal next = qBound(qMin(.1, m_fitScale), requested, 8.);
    m_offset = distance - (distance - m_offset) * (next / m_scale);
    m_scale = next;
    m_fit = false;
    layoutCanvas();
}

void WatchCanvas::wheelEvent(QWheelEvent *e)
{
    const int delta = e->angleDelta().y() ? e->angleDelta().y() : e->pixelDelta().y();
    if (!m_splitting && delta)
        zoom(m_scale * std::pow(1.25, qBound(-4., delta / 120., 4.)), mainPosition(e->position()));
    e->accept();
}

void WatchCanvas::resetDrag()
{
    m_button = Qt::NoButton;
    m_splitting = false;
    setCursor(m_annotating ? Qt::CrossCursor : Qt::OpenHandCursor);
}

bool WatchCanvas::event(QEvent *e)
{
    if (e->type() == QEvent::WindowDeactivate || e->type() == QEvent::UngrabMouse || e->type() == QEvent::Hide)
        resetDrag();
    return QWidget::event(e);
}

void WatchCanvas::mousePressEvent(QMouseEvent *e)
{
    if (!hasFrame() || m_button != Qt::NoButton ||
        (e->button() != Qt::MiddleButton && e->button() != Qt::LeftButton)) return;
    m_button = e->button();
    m_drag = e->position();
    m_splitting = m_button == Qt::LeftButton && onDivider(m_drag);
    setCursor(m_splitting ? Qt::SizeHorCursor : Qt::ClosedHandCursor);
}

void WatchCanvas::mouseReleaseEvent(QMouseEvent *e)
{
    if (m_button != e->button()) return;
    resetDrag();
    if (onDivider(e->position())) setCursor(Qt::SizeHorCursor);
}

void WatchCanvas::mouseMoveEvent(QMouseEvent *e)
{
    if (!hasFrame()) return;
    const auto pos = e->position();
    if (m_button != Qt::NoButton && !(e->buttons() & m_button)) resetDrag();
    if (m_button != Qt::NoButton) {
        const auto delta = pos - m_drag;
        m_drag = pos;
        if (m_splitting) {
            m_split = qBound(.025, m_split + delta.x() / qMax(1, width()), .975);
            update();
        } else {
            m_fit = false;
            m_offset += delta;
            layoutCanvas();
        }
        return;
    }
    const auto cursor = onDivider(pos) ? Qt::SizeHorCursor : m_annotating ? Qt::CrossCursor : Qt::OpenHandCursor;
    if (this->cursor().shape() != cursor) setCursor(cursor);
    if (hovered && !onDivider(pos)) {
        const auto point = imageToWidget().inverted().map(mainPosition(pos));
        if (point.x() >= 0 && point.y() >= 0 && point.x() < m_source.width() && point.y() < m_source.height())
            hovered(point);
    }
}

void WatchCanvas::mouseDoubleClickEvent(QMouseEvent *e)
{
    if (e->button() != Qt::LeftButton || m_annotating) return;
    resetDrag();
    if (onDivider(e->position())) {
        m_split = .5;
        update();
    } else {
        m_fit = true;
        layoutCanvas();
    }
}

}
