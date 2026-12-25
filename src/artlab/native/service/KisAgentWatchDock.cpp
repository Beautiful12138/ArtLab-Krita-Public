// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentWatchDock.h"
#include "KisAgentWatchLayers.h"
#include "KisAgentWatchStats.h"
#include <QAbstractButton>
#include <QMouseEvent>
#include <QPainter>
#include <QPainterPath>
#include <QPalette>
#include <QPointer>
#include <QTimer>
#include <QWheelEvent>

namespace KisAgent {
namespace {
constexpr int head = 42;
const QColor block(0x222329), edge(0x373840), purple(0xbcb3ff), soft(0xa4a5b5);

class Grip final : public QWidget
{
public:
    explicit Grip(QWidget *parent, const QString &id) : QWidget(parent)
    {
        setObjectName(id);
        setCursor(Qt::SizeVerCursor);
        setAttribute(Qt::WA_Hover);
        setToolTip(QStringLiteral("拖动调整高度，双击复位"));
    }
    std::function<int()> initial;
    std::function<void(int)> changed;
    int direction = 1;

    void mousePressEvent(QMouseEvent *e) override
    {
        if (e->button() != Qt::LeftButton) return;
        start = e->globalPosition().y();
        extent = initial();
    }
    void mouseMoveEvent(QMouseEvent *e) override
    {
        if (extent && e->buttons().testFlag(Qt::LeftButton))
            changed(qMax(1, extent + direction * qRound(e->globalPosition().y() - start)));
    }
    void mouseReleaseEvent(QMouseEvent *) override { extent = 0; update(); }
    void mouseDoubleClickEvent(QMouseEvent *e) override
    {
        if (e->button() != Qt::LeftButton) return;
        extent = 0;
        changed(0);
    }
    void hideEvent(QHideEvent *) override { extent = 0; }
    void paintEvent(QPaintEvent *) override
    {
        if (!underMouse() && !extent) return;
        QPainter p(this);
        p.setOpacity(.65);
        p.fillRect(width() * 38 / 100, 3, width() * 24 / 100, 2, purple);
    }
private:
    qreal start = 0;
    int extent = 0;
};

enum class Tool { Fold, Follow, Pin, Pop, Smaller, Factor, Larger };
enum class Owner { Tip, Pointer, Fixed };

class ToolButton final : public QAbstractButton
{
public:
    ToolButton(QWidget *parent, Tool tool, const QString &id, const QString &label)
        : QAbstractButton(parent), role(tool)
    {
        setObjectName(id);
        setFocusPolicy(Qt::NoFocus);
        setCursor(Qt::PointingHandCursor);
        setContextMenuPolicy(Qt::PreventContextMenu);
        setAttribute(Qt::WA_Hover);
        describe(label);
    }
    void describe(const QString &hint)
    {
        setAccessibleName(hint);
        setToolTip(hint);
    }
    const Tool role;
    bool active = false;

    void paintEvent(QPaintEvent *) override
    {
        QPainter p(this);
        p.setRenderHint(QPainter::Antialiasing);
        if (!isEnabled()) p.setOpacity(.38);
        const bool selected = active && (role == Tool::Pin || role == Tool::Pop);
        if (selected || (underMouse() && isEnabled())) {
            p.setPen(Qt::NoPen);
            p.setBrush(selected ? QColor(0x3a394e) : QColor(255, 255, 255, 14));
            p.drawRoundedRect(rect(), 6, 6);
        }
        const bool fold = role == Tool::Fold;
        const bool follow = role == Tool::Follow;
        const bool control = role >= Tool::Smaller;
        const QColor color = selected || follow ? purple : (control || underMouse()) ? QColor(Qt::white) : soft;
        QFont f = font();
        f.setPixelSize(fold ? (window()->width() > 1080 ? 14 : 13) : 12);
        if (fold) f.setWeight(QFont::DemiBold);
        p.setFont(f);
        if (role == Tool::Factor) {
            p.setPen(color);
            p.drawText(rect(), Qt::AlignCenter, text());
            return;
        }
        const int size = control ? 13 : follow ? 14 : 16;
        const int left = fold ? 5 : follow ? 7 : (width() - size) / 2;
        p.save();
        p.translate(left, (height() - size) / 2.);
        p.scale(size / 24., size / 24.);
        p.setPen(QPen(fold ? QColor(0xc6c7d1) : color, 1.72, Qt::SolidLine, Qt::RoundCap, Qt::RoundJoin));
        p.setBrush(Qt::NoBrush);
        QPainterPath path;
        switch (follow && active ? Tool::Pin : role) {
        case Tool::Fold:
            path.addEllipse(QPointF(10.5, 10.5), 7.5, 7.5);
            path.moveTo(16, 16); path.lineTo(21, 21);
            path.moveTo(7, 10.5); path.lineTo(14, 10.5);
            path.moveTo(10.5, 7); path.lineTo(10.5, 14);
            break;
        case Tool::Follow:
            path.addEllipse(QPointF(12, 12), 8, 8);
            path.moveTo(1, 12); path.lineTo(6, 12); path.moveTo(18, 12); path.lineTo(23, 12);
            path.moveTo(12, 1); path.lineTo(12, 6); path.moveTo(12, 18); path.lineTo(12, 23);
            path.moveTo(11, 12); path.lineTo(13, 12);
            break;
        case Tool::Pin:
            path.moveTo(14, 3); path.lineTo(21, 10); path.lineTo(19, 11); path.lineTo(17.5, 10.5);
            path.lineTo(13.5, 15.5); path.lineTo(14, 18.5); path.lineTo(5.5, 10);
            path.lineTo(8.5, 10.5); path.lineTo(13.5, 6.5); path.lineTo(13, 5); path.closeSubpath();
            path.moveTo(3, 21); path.lineTo(9.7, 14.3);
            break;
        case Tool::Pop:
            path.moveTo(10, 4); path.lineTo(5, 4); path.quadTo(3, 4, 3, 6);
            path.lineTo(3, 19); path.quadTo(3, 21, 5, 21); path.lineTo(18, 21);
            path.quadTo(20, 21, 20, 19); path.lineTo(20, 14);
            path.moveTo(14, 3); path.lineTo(21, 3); path.lineTo(21, 10);
            path.moveTo(21, 3); path.lineTo(11, 13);
            break;
        case Tool::Larger:
            path.moveTo(12, 5); path.lineTo(12, 19);
            [[fallthrough]];
        case Tool::Smaller:
            path.moveTo(5, 12); path.lineTo(19, 12);
            break;
        case Tool::Factor:
            break;
        }
        p.drawPath(path);
        p.restore();
        if (!fold && !follow) return;
        p.setPen(fold ? QColor(0xececf2) : color);
        const int x = left + size + (fold ? 8 : 5);
        p.drawText(rect().adjusted(x, 0, 0, 0), Qt::AlignVCenter | Qt::AlignLeft, text());
        if (fold) {
            p.translate(x + p.fontMetrics().horizontalAdvance(text()) + 12, height() / 2);
            if (active) p.rotate(-90);
            p.setPen(QPen(soft, 1.25, Qt::SolidLine, Qt::RoundCap));
            p.drawLine(-3, -1, 0, 2);
            p.drawLine(0, 2, 3, -1);
        }
    }
};

// Only a shared preview frame and source-image coordinates enter this widget.
// Neither zooming nor dragging it reads from a Krita image or paint device.
class Lens final : public QWidget
{
public:
    explicit Lens(QWidget *parent) : QWidget(parent)
    {
        setObjectName("watchMagnify");
        setAttribute(Qt::WA_NoMousePropagation);
        setMouseTracking(true);
        fold->setText(QStringLiteral("局部观察"));
        connect(follow, &QAbstractButton::clicked, this, [this] {
            setOwner(owner == Owner::Pointer ? Owner::Tip : Owner::Pointer);
        });
        connect(pin, &QAbstractButton::clicked, this, [this] {
            setOwner(owner == Owner::Fixed ? Owner::Tip : Owner::Fixed);
        });
        connect(smaller, &QAbstractButton::clicked, this, [this] { magnify(scale - .5); });
        connect(larger, &QAbstractButton::clicked, this, [this] { magnify(scale + .5); });
        connect(factor, &QAbstractButton::clicked, this, [this] { magnify(2); });
        setOwner(Owner::Tip);
        magnify(2);
    }

    ToolButton *fold = new ToolButton(this, Tool::Fold, "watchFoldZoom", QStringLiteral("收起局部观察"));
    ToolButton *follow = new ToolButton(this, Tool::Follow, "watchFollow", {});
    ToolButton *pin = new ToolButton(this, Tool::Pin, "watchPin", {});
    ToolButton *pop = new ToolButton(this, Tool::Pop, "watchDetach", QStringLiteral("浮动放大镜"));
    ToolButton *smaller = new ToolButton(this, Tool::Smaller, "watchDetailOut", QStringLiteral("减小倍率"));
    ToolButton *factor = new ToolButton(this, Tool::Factor, "watchFactor", QStringLiteral("重置倍率"));
    ToolButton *larger = new ToolButton(this, Tool::Larger, "watchDetailIn", QStringLiteral("增大倍率"));
    QImage frame;
    QSize source;
    QPointF tip{-1, -1}, focal{-1, -1};
    bool floating = false, folded = false, showTip = false;
    Owner owner = Owner::Tip;
    qreal scale = 2, radius = 0;
    std::function<void(QPoint)> moved;

    bool valid(QPointF point) const
    {
        return !source.isEmpty() && QRectF(QPointF(), source).contains(point);
    }

    QPointF center() const
    {
        const auto point = owner == Owner::Tip ? tip : focal;
        return valid(point) ? point : QPointF(source.width() / 2., source.height() / 2.);
    }

    void setOwner(Owner next)
    {
        focal = center();
        owner = next;
        pin->active = follow->active = owner == Owner::Fixed;
        follow->setText(pin->active ? QStringLiteral("已固定") :
                        owner == Owner::Pointer ? QStringLiteral("随指针") : QStringLiteral("落笔处"));
        follow->describe(owner == Owner::Pointer ? QStringLiteral("回到落笔处") : QStringLiteral("切换至指针跟随"));
        pin->describe(pin->active ? QStringLiteral("取消固定") : QStringLiteral("固定当前区域"));
        pin->update();
        update();
    }

    void magnify(qreal value)
    {
        scale = qBound(1., value, 6.);
        factor->setText(QString::number(scale) + QStringLiteral("×"));
        smaller->setEnabled(scale > 1.);
        larger->setEnabled(scale < 6.);
        update();
    }

    void arrange()
    {
        fold->active = folded;
        fold->describe(folded ? QStringLiteral("展开局部观察") : QStringLiteral("收起局部观察"));
        fold->setGeometry(13, 7, 105, 28);
        follow->setGeometry(width() - 144, 7, 72, 28);
        pin->setGeometry(width() - 68, 7, 28, 28);
        pop->setGeometry(width() - 38, 7, 28, 28);
        pop->active = floating;
        pop->describe(floating ? QStringLiteral("放回侧栏") : QStringLiteral("浮动放大镜"));
        for (auto *b : {follow, pin, pop}) b->setVisible(!folded);
        const int margin = floating ? 8 : 15;
        body = rect().adjusted(margin, head, -margin, floating ? -8 : -14);
        controls = QRect(body.right() - 90, body.bottom() - 33, 83, 26);
        smaller->setGeometry(controls.x() + 2, controls.y() + 2, 22, 22);
        factor->setGeometry(controls.x() + 24, controls.y() + 2, 35, 22);
        larger->setGeometry(controls.x() + 59, controls.y() + 2, 22, 22);
        for (auto *b : {smaller, factor, larger}) b->setVisible(!folded && body.height() >= 36);
        update();
    }

    void paintEvent(QPaintEvent *) override
    {
        QPainter p(this);
        p.setRenderHint(QPainter::Antialiasing);
        if (floating) {
            p.setPen(QColor(0x40414a));
            p.setBrush(block);
            p.drawRoundedRect(QRectF(rect()).adjusted(.5, .5, -.5, -.5), 12, 12);
        } else {
            p.fillRect(rect(), block);
            p.fillRect(0, 0, 1, height(), edge);
            p.fillRect(0, height() - 1, width(), 1, edge);
        }
        if (folded || body.isEmpty()) return;
        p.save();
        QPainterPath clip;
        clip.addRoundedRect(body, 7, 7);
        p.setClipPath(clip);
        QPixmap tile(16, 16);
        tile.fill(QColor(0x393a43));
        QPainter squares(&tile);
        squares.fillRect(0, 0, 8, 8, QColor(0x4a4a52));
        squares.fillRect(8, 8, 8, 8, QColor(0x4a4a52));
        squares.end();
        p.fillRect(body, QBrush(tile));
        if (!frame.isNull() && !source.isEmpty()) {
            const auto point = center();
            const QSizeF extent = (QSizeF(body.size()) / scale).boundedTo(source);
            const QPointF origin(qBound(0., point.x() - extent.width()/2, source.width() - extent.width()),
                                 qBound(0., point.y() - extent.height()/2, source.height() - extent.height()));
            QRectF dest(QPointF(), extent * scale);
            dest.moveCenter(QRectF(body).center());
            const auto map = QTransform::fromScale(qreal(frame.width()) / source.width(),
                                                   qreal(frame.height()) / source.height());
            p.setRenderHint(QPainter::SmoothPixmapTransform, scale < 4);
            p.drawImage(dest, frame, map.mapRect(QRectF(origin, extent)));
            if (showTip && valid(tip)) {
                const auto c = dest.topLeft() + (tip - origin) * scale;
                const qreal r = qMax(4., radius * scale);
                p.setBrush(Qt::NoBrush);
                p.setPen(QPen(QColor(0, 0, 0, 98), 2.5));
                p.drawEllipse(c, r, r);
                p.setPen(QColor(255, 255, 255, 222));
                p.drawEllipse(c, r, r);
            }
        }
        p.restore();
        if (!smaller->isHidden()) {
            p.setBrush(QColor(25, 26, 35, 205));
            p.setPen(QColor(255, 255, 255, 38));
            p.drawRoundedRect(controls, 6, 6);
        }
    }

    void resizeEvent(QResizeEvent *) override { arrange(); }

    void wheelEvent(QWheelEvent *e) override
    {
        if (body.contains(e->position().toPoint()) && e->angleDelta().y())
            magnify(scale + (e->angleDelta().y() > 0 ? .5 : -.5));
        e->accept();
    }

    void mousePressEvent(QMouseEvent *e) override
    {
        if (e->button() != Qt::LeftButton) return;
        moving = floating && e->position().y() < head;
        dragging = !moving && !folded && !frame.isNull() && body.contains(e->position().toPoint());
        if (dragging) setOwner(Owner::Fixed);
        start = e->globalPosition();
        initial = moving ? QPointF(pos()) : center();
        if (dragging) setCursor(Qt::ClosedHandCursor);
    }

    void mouseMoveEvent(QMouseEvent *e) override
    {
        if (!e->buttons().testFlag(Qt::LeftButton)) {
            dragging = moving = false;
            setCursor(body.contains(e->position().toPoint()) ? Qt::OpenHandCursor :
                      floating ? Qt::SizeAllCursor : Qt::ArrowCursor);
            return;
        }
        const auto delta = e->globalPosition() - start;
        if (moving) moved((initial + delta).toPoint());
        if (!dragging) return;
        const auto point = initial - delta / scale;
        focal = QPointF(qBound(0., point.x(), qreal(source.width())), qBound(0., point.y(), qreal(source.height())));
        update();
    }

    void mouseReleaseEvent(QMouseEvent *) override
    {
        moving = dragging = false;
        unsetCursor();
    }
    void hideEvent(QHideEvent *) override { moving = dragging = false; }
private:
    QRect body, controls;
    QPointF start, initial;
    bool moving = false, dragging = false;
};
}

struct WatchDock::Private {
    WatchDock *dock;
    WatchLayers *layers;
    WatchStats *stats;
    QPointer<Lens> lens;
    Grip *top;
    Grip *bottom;
    int requestedZoom = 0, requestedStats = 0;
    bool deep = false, suspended = false, layersFolded = false, statsFolded = false;
    QPoint floatAt{-1, -1};

    void detach(bool floating)
    {
        if (lens->floating == floating) return;
        lens->floating = floating;
        lens->setParent(floating ? dock->parentWidget() : dock);
        top->setParent(floating ? static_cast<QWidget *>(lens.data()) : dock);
        floatAt = QPoint(-1, -1);
    }

    void moveLens(QPoint to)
    {
        // On a narrow screen the sidebar overlays the stage itself. Keep the
        // lens reachable at the left even if it has to overlap that sidebar.
        auto *host = dock->parentWidget();
        const int right = dock->isHidden() || dock->x() < 284 ? host->width() : dock->x();
        const int lower = qMin(host->height(), dock->y() + dock->height());
        const int x = qBound(4, to.x(), qMax(4, right - lens->width() - 4));
        const int y = qBound(dock->y() + 4, to.y(), qMax(dock->y() + 4, lower - lens->height() - 4));
        lens->move(x, y);
    }

    void arrange()
    {
        const int w = dock->width(), h = dock->height();
        const int full = dock->parentWidget()->height();
        const bool free = lens->floating;
        const int ideal = deep ? qMin(390, qRound(full * .41)) :
                          h < 530 ? 144 : qBound(174, qRound(full * .278), 318);
        const int zoom = requestedZoom > 0 ? requestedZoom : ideal;
        const int brush = requestedStats > 0 ? requestedStats : h < 678 ? 151 : 180;
        const int upperMin = free ? 0 : lens->folded ? head : 132;
        const int middleMin = layersFolded ? head : 145;
        const int maxBrush = qMax(146, qMin(240, h - upperMin - middleMin));
        const int statsH = statsFolded ? head : qMin(qBound(146, brush, maxBrush),
                                                    qMax(head, h - head - (free ? 0 : head)));
        const int remaining = h - statsH;
        const int maxZoom = qMax(head, remaining - qBound(head, remaining - upperMin, middleMin));
        const int z = free ? 0 : lens->folded ? head : layersFolded ? qMax(head, remaining - head) :
                      qMin(maxZoom, qMax(132, zoom));
        const int middle = layersFolded ? head : qMax(head, remaining - z);
        layers->setGeometry(0, z, w, middle);
        stats->setGeometry(0, z + middle, w, statsH);
        bottom->setGeometry(1, z + middle - 4, w - 1, 8);
        bottom->setVisible(!statsFolded && (!layersFolded || (!free && !lens->folded)));
        bottom->raise();

        if (free) {
            const bool narrow = !dock->isHidden() && dock->x() < 284;
            const int right = dock->isHidden() || narrow ? dock->parentWidget()->width() : dock->x();
            const int width = qMin(310, qMax(0, right - 24));
            const int height = lens->folded ? head : qMin(qMax(132, zoom), qRound(h * .78));
            lens->resize(width, height);
            const QPoint corner(narrow ? 10 : right - width - 16, dock->y() + h - height - 16);
            moveLens(floatAt.x() < 0 ? corner : floatAt);
            lens->setVisible(!suspended && width >= 260 && height >= head);
            lens->raise();
            top->setGeometry(8, height - 8, qMax(0, width - 16), 8);
        } else {
            lens->setGeometry(0, 0, w, z);
            lens->show();
            top->setGeometry(1, z - 4, w - 1, 8);
        }
        lens->arrange();
        top->setVisible(!lens->folded && (free || !layersFolded));
        top->raise();
    }
};

WatchDock::WatchDock(QWidget *parent, WatchLayers *layers, WatchStats *stats)
    : QWidget(parent), d(new Private{this, layers, stats, new Lens(this),
                                     new Grip(this, "watchHeightGrip"), new Grip(this, "watchBrushGrip")})
{
    setObjectName("watchDock");
    setFocusPolicy(Qt::NoFocus);
    setContextMenuPolicy(Qt::PreventContextMenu);
    setAttribute(Qt::WA_NoMousePropagation);
    auto colors = palette();
    colors.setColor(QPalette::Window, block);
    setPalette(colors);
    setAutoFillBackground(true);
    layers->setParent(this);
    stats->setParent(this);
    layers->show();
    stats->show();

    d->top->initial = [this] {
        if (d->lens->floating) d->floatAt = d->lens->pos();
        return d->lens->height();
    };
    d->top->changed = [this](int n) { d->requestedZoom = n; d->arrange(); };
    d->bottom->initial = [stats] { return stats->height(); };
    d->bottom->direction = -1;
    d->bottom->changed = [this](int n) { d->requestedStats = n; d->arrange(); };
    d->lens->moved = [this](QPoint p) {
        d->moveLens(p);
        d->floatAt = d->lens->pos();
    };
    connect(d->lens->fold, &QAbstractButton::clicked, this, [this] {
        d->lens->folded = !d->lens->folded;
        d->arrange();
    });
    connect(d->lens->pop, &QAbstractButton::clicked, this, [this] {
        d->detach(!d->lens->floating);
        if (!d->lens->floating && isHidden() && revealRequested) revealRequested();
        d->arrange();
    });
    layers->collapseRequested = [this] {
        d->layersFolded = !d->layersFolded;
        d->layers->setCollapsed(d->layersFolded);
        d->arrange();
    };
    layers->followRequested = [this] {
        d->lens->setOwner(Owner::Tip);
        d->lens->folded = false;
        d->arrange();
    };
    layers->focusRequested = [this](const QString &id) {
        const auto point = layerFocus ? layerFocus(id) : QPointF(-1, -1);
        if (!d->lens->valid(point)) return false;
        focusAt(point);
        return true;
    };
    stats->toggleCollapse = [this] {
        d->statsFolded = !d->statsFolded;
        d->stats->setCollapsed(d->statsFolded);
        d->arrange();
    };
    parent->installEventFilter(this);
    d->arrange();
}

WatchDock::~WatchDock()
{
    // A detached lens is parented to the viewer, not the dock.
    if (d->lens && d->lens->floating) delete d->lens.data();
}

void WatchDock::setFrame(const QImage &image, QSize sourceSize)
{
    d->lens->frame = image;
    d->lens->source = sourceSize;
    d->lens->update();
}

void WatchDock::setTip(QPointF tip)
{
    d->lens->tip = tip;
    d->lens->radius = d->stats->brushSize() / 2.;
    if (d->lens->owner == Owner::Tip || d->lens->showTip) d->lens->update();
}

void WatchDock::hoverAt(QPointF point)
{
    if (d->lens->owner != Owner::Pointer || !d->lens->valid(point)) return;
    d->lens->focal = point;
    d->lens->update();
}

void WatchDock::focusAt(QPointF point)
{
    if (!d->lens->valid(point)) return;
    d->lens->setOwner(Owner::Fixed);
    d->lens->focal = point;
    d->lens->folded = false;
    d->arrange();
}

void WatchDock::locateLayer(const QString &uuid)
{
    if (isHidden() && revealRequested) revealRequested();
    d->layersFolded = false;
    d->layers->setCollapsed(false);
    d->arrange();
    if (d->layers->locate(uuid) && layerFocus) {
        const bool folded = d->lens->folded;
        focusAt(layerFocus(uuid));
        if (folded && !d->lens->folded) d->layers->locate(uuid);
    }
}

void WatchDock::setShowTip(bool value)
{
    if (d->lens->showTip == value) return;
    d->lens->showTip = value;
    d->lens->update();
}

void WatchDock::setDeep(bool deep)
{
    d->deep = deep;
    d->requestedZoom = d->requestedStats = 0;
    d->detach(false);
    d->layersFolded = d->statsFolded = d->lens->folded = false;
    d->layers->setCollapsed(false);
    d->stats->setCollapsed(false);
    d->lens->magnify(deep ? 3 : 2);
    d->lens->setOwner(Owner::Tip);
    setShowTip(deep);
    d->arrange();
}

void WatchDock::setSuspended(bool value)
{
    if (d->suspended == value) return;
    d->suspended = value;
    if (d->lens->floating) d->arrange();
}

void WatchDock::resizeEvent(QResizeEvent *) { d->arrange(); }
void WatchDock::moveEvent(QMoveEvent *) { if (d->lens->floating) d->arrange(); }
void WatchDock::showEvent(QShowEvent *) { d->arrange(); }
void WatchDock::hideEvent(QHideEvent *) { if (d->lens->floating) d->arrange(); }

bool WatchDock::eventFilter(QObject *target, QEvent *event)
{
    // A hidden dock does not receive resize events until it becomes visible.
    if (event->type() == QEvent::Resize && target == parentWidget() && d->lens->floating)
        QTimer::singleShot(0, this, [this] { d->arrange(); });
    return QWidget::eventFilter(target, event);
}
}
