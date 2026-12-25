// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentWatchLayers.h"

#include <QAbstractButton>
#include <QJsonObject>
#include <QMouseEvent>
#include <QPainter>
#include <QPainterPath>
#include <QPalette>
#include <QScrollArea>
#include <QScrollBar>
#include <QSet>
#include <QTimer>

namespace KisAgent {
namespace {

constexpr int band = 42;
const QColor surface(0x222329), line(0x373840), hover(0x303137), picked(0x3a394e);
const QColor ink(0xececf2), normal(0xd5d5df), soft(0xa4a5b5), accent(0xbcb3ff);

QFont labelFont(QFont font, int size, QFont::Weight weight = QFont::Normal)
{
    font.setPixelSize(size);
    font.setWeight(weight);
    return font;
}

enum class Icon { Stack, Locate, Reset, Eye, Closed, Folder, Folded, Expanded, Brush };

void glyph(QPainter &p, Icon icon, int x, int y, int size, const QColor &color)
{
    p.save();
    p.translate(x, y);
    p.scale(size / 24., size / 24.);
    p.setPen(QPen(color, 1.72, Qt::SolidLine, Qt::RoundCap, Qt::RoundJoin));
    p.setBrush(Qt::NoBrush);
    QPainterPath g;
    switch (icon) {
    case Icon::Stack:
        g.moveTo(2, 7); g.lineTo(12, 2); g.lineTo(22, 7); g.lineTo(12, 12); g.closeSubpath();
        for (int top : {12, 17}) {
            g.moveTo(2, top); g.lineTo(12, top + 5); g.lineTo(22, top);
        }
        break;
    case Icon::Locate:
        g.moveTo(3, 8); g.lineTo(3, 4); g.lineTo(8, 4);
        g.moveTo(16, 4); g.lineTo(21, 4); g.lineTo(21, 8);
        g.moveTo(21, 16); g.lineTo(21, 20); g.lineTo(16, 20);
        g.moveTo(8, 20); g.lineTo(3, 20); g.lineTo(3, 16);
        g.addEllipse(QPointF(12, 12), 3.5, 3.5);
        break;
    case Icon::Reset:
        g.arcMoveTo(QRectF(3.6, 3.6, 16.8, 16.8), 165);
        g.arcTo(QRectF(3.6, 3.6, 16.8, 16.8), 165, -300);
        g.moveTo(3.6, 4.3); g.lineTo(3.6, 10); g.lineTo(9.3, 10);
        break;
    case Icon::Eye:
        g.moveTo(2, 12); g.quadTo(5.8, 4.7, 12, 4.7); g.quadTo(18.2, 4.7, 22, 12);
        g.quadTo(18.2, 19.3, 12, 19.3); g.quadTo(5.8, 19.3, 2, 12);
        g.addEllipse(QPointF(12, 12), 3.1, 3.1);
        break;
    case Icon::Closed:
        g.moveTo(2.2, 9.5); g.cubicTo(6.4, 17.1, 17.6, 17.1, 21.8, 9.5);
        g.moveTo(5.5, 13.2); g.lineTo(3.6, 16);
        g.moveTo(12, 15); g.lineTo(12, 18.4);
        g.moveTo(18.5, 13.2); g.lineTo(20.4, 16);
        break;
    case Icon::Folder:
        g.moveTo(2.3, 6.2); g.quadTo(2.3, 4.2, 4.3, 4.2);
        g.lineTo(9.3, 4.2); g.lineTo(11.7, 6.8); g.lineTo(19.7, 6.8);
        g.quadTo(21.7, 6.8, 21.7, 8.8); g.lineTo(21.7, 17.8);
        g.quadTo(21.7, 19.8, 19.7, 19.8); g.lineTo(4.3, 19.8);
        g.quadTo(2.3, 19.8, 2.3, 17.8); g.closeSubpath();
        p.setBrush(QColor(255, 255, 255, 22));
        break;
    case Icon::Expanded:
        p.translate(24, 0);
        p.rotate(90);
        [[fallthrough]];
    case Icon::Folded:
        p.setPen(QPen(color, 2.2, Qt::SolidLine, Qt::RoundCap, Qt::RoundJoin));
        g.moveTo(9, 5); g.lineTo(16, 12); g.lineTo(9, 19);
        break;
    case Icon::Brush:
        g.moveTo(9, 13); g.cubicTo(12, 9, 17.2, 3.9, 19.5, 2.9);
        g.cubicTo(21.1, 2.3, 21.8, 3, 21.1, 4.5); g.cubicTo(20, 7.2, 14.8, 13, 11.5, 15.3);
        g.moveTo(11.2, 16.8); g.cubicTo(10.8, 20.5, 6.2, 21.3, 2.2, 20.7);
        g.cubicTo(4.8, 19, 4.4, 18.3, 5.1, 16.1); g.cubicTo(6.1, 12.5, 11.6, 12.4, 11.2, 16.8);
        p.setBrush(QColor(184, 175, 255, 51));
        break;
    }
    p.drawPath(g);
    p.restore();
}

void thumbnail(QPainter &p, const QRect &box, const QImage &image)
{
    p.save();
    QPainterPath clip;
    clip.addRoundedRect(box, 4, 4);
    p.setClipPath(clip);
    p.fillRect(box, QColor(0x393a43));
    for (int y = 0; y < box.height(); y += 5)
        for (int x = y % 10; x < box.width(); x += 10)
            p.fillRect(box.x() + x, box.y() + y, 5, 5, QColor(0x4a4a52));
    if (!image.isNull()) {
        QRect target(QPoint(), image.size().scaled(box.size(), Qt::KeepAspectRatio));
        target.moveCenter(box.center());
        p.setRenderHint(QPainter::SmoothPixmapTransform);
        p.drawImage(target, image);
    }
    p.restore();
}

class Button : public QAbstractButton
{
public:
    Button(QWidget *parent, const QString &id) : QAbstractButton(parent)
    {
        setObjectName(id);
        setFocusPolicy(Qt::NoFocus);
        setContextMenuPolicy(Qt::PreventContextMenu);
        setCursor(Qt::PointingHandCursor);
        setAttribute(Qt::WA_Hover);
    }

    bool alt = false;

protected:
    void mouseReleaseEvent(QMouseEvent *event) override
    {
        alt = event->modifiers().testFlag(Qt::AltModifier);
        QAbstractButton::mouseReleaseEvent(event);
    }
};

class IconButton final : public Button
{
public:
    IconButton(QWidget *parent, const QString &id, Icon kind) : Button(parent, id), icon(kind) {}
    Icon icon;
    int count = 0;
    bool folded = false;

    void paintEvent(QPaintEvent *) override
    {
        QPainter p(this);
        p.setRenderHint(QPainter::Antialiasing);
        const bool hot = isEnabled() && underMouse();
        if (hot) {
            p.setPen(Qt::NoPen);
            p.setBrush(QColor(255, 255, 255, 14));
            p.drawRoundedRect(rect(), 6, 6);
        }
        if (icon == Icon::Stack) {
            glyph(p, icon, 5, 6, 16, normal);
            p.setFont(labelFont(font(), window()->width() > 1080 ? 14 : 13, QFont::DemiBold));
            p.setPen(ink);
            p.drawText(rect().adjusted(29, 0, 0, 0), Qt::AlignLeft | Qt::AlignVCenter, text());
            int x = 37 + p.fontMetrics().horizontalAdvance(text());
            p.setFont(labelFont(font(), 12));
            p.setPen(soft);
            const auto number = QString::number(count);
            p.drawText(rect().adjusted(x, 0, 0, 0), Qt::AlignLeft | Qt::AlignVCenter, number);
            x += p.fontMetrics().horizontalAdvance(number) + 8;
            glyph(p, folded ? Icon::Folded : Icon::Expanded, x, 8, 11, soft);
        } else {
            if (!isEnabled()) p.setOpacity(.38);
            else if (icon == Icon::Closed && !hot) p.setOpacity(.52);
            glyph(p, icon, (width() - 16) / 2, (height() - 16) / 2, 16, hot ? ink : soft);
        }
    }
};

class Row final : public Button
{
public:
    Row(QWidget *parent, const QString &uuid)
        : Button(parent, "watchLayer_" + uuid), id(uuid),
          eye(new IconButton(this, "watchEye_" + uuid, Icon::Eye))
    {
        eye->setToolTip(QStringLiteral("Alt + 单击可单独查看，再次操作还原"));
    }

    const QString id;
    IconButton *eye;
    QString name, hint;
    QImage image;
    Row *above = nullptr;
    int depth = 0;
    bool group = false, original = true, folded = false;
    bool shown = true, painting = false, inSolo = false;

    void resizeEvent(QResizeEvent *) override
    {
        eye->setGeometry(width() - 35, (height() - 28) / 2, 30, 28);
    }

    void paintEvent(QPaintEvent *) override
    {
        QPainter p(this);
        p.setRenderHint(QPainter::Antialiasing);
        if (painting || underMouse()) {
            p.setPen(Qt::NoPen);
            p.setBrush(painting ? picked : hover);
            p.drawRoundedRect(rect(), 7, 7);
        }
        if (!shown) p.setOpacity(.48);
        const bool wide = window()->width() > 1080;
        int x = 8 + qMin(depth, 4) * (wide ? 17 : 12);
        if (group) {
            glyph(p, folded ? Icon::Folded : Icon::Expanded, x, height() / 2 - 6, 12, soft);
            glyph(p, Icon::Folder, x + 20, height() / 2 - 8, 17, soft);
            x += 45;
        } else {
            const int h = qMin(35, height() - 10);
            thumbnail(p, QRect(x, (height() - h) / 2, 39, h), image);
            x += 49;
        }
        int right = eye->x() - 4;
        if (painting) {
            glyph(p, Icon::Brush, right - 15, height() / 2 - 7, 15, accent);
            right -= 19;
        }
        p.setFont(labelFont(font(), wide ? 14 : 13, group || painting ? QFont::DemiBold : QFont::Normal));
        p.setPen(painting ? accent : group ? ink : normal);
        if (right > x)
            p.drawText(QRect(x, 0, right - x, height()), Qt::AlignVCenter | Qt::AlignLeft,
                       p.fontMetrics().elidedText(hint.isEmpty() ? name : hint, Qt::ElideRight, right - x));
    }
};

class Stack final : public QWidget
{
public:
    QList<Row *> order;

    void resizeEvent(QResizeEvent *) override
    {
        for (auto *row : order) row->resize(qMax(0, width() - 19), row->height());
    }
};

}

struct WatchLayers::Private {
    explicit Private(WatchLayers *panel)
        : scroll(new QScrollArea(panel)),
          collapse(new IconButton(panel, "watchCollapse", Icon::Stack)),
          locate(new IconButton(panel, "watchLocate", Icon::Locate)),
          reset(new IconButton(panel, "watchReset", Icon::Reset))
    {
        scroll->setFocusPolicy(Qt::NoFocus);
        scroll->setFrameShape(QFrame::NoFrame);
        scroll->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
        scroll->setWidgetResizable(true);
        scroll->setWidget(stack);
        scroll->verticalScrollBar()->setFocusPolicy(Qt::NoFocus);
        scroll->verticalScrollBar()->setContextMenuPolicy(Qt::PreventContextMenu);
        scroll->verticalScrollBar()->setStyleSheet(QStringLiteral(
            "QScrollBar:vertical{background:#222329;width:7px;margin:0;}"
            "QScrollBar::handle:vertical{background:#484954;border-radius:3px;min-height:22px;}"
            "QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0;}"
            "QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical{background:none;}"));
        auto colors = scroll->palette();
        colors.setColor(QPalette::Window, surface);
        colors.setColor(QPalette::Base, surface);
        scroll->setPalette(colors);
        collapse->setText(QStringLiteral("图层"));
        locate->setToolTip(QStringLiteral("定位当前绘制图层"));
        locate->setAccessibleName(locate->toolTip());
        reset->setToolTip(QStringLiteral("恢复图层显示"));
        reset->setAccessibleName(reset->toolTip());
        reset->setEnabled(false);
    }

    QScrollArea *scroll;
    Stack *stack = new Stack;
    IconButton *collapse;
    IconButton *locate;
    IconButton *reset;
    QJsonArray previous;
    QHash<QString, Row *> rows;
    QHash<QString, bool> manual, resolved;
    QString solo, painting;
    Row *active = nullptr;

    // layerList is in top-first tree order. Parents are resolved before children.
    // Keep manual choices independently so a second Alt-click also works after
    // unrelated insertions, reparenting or changes to the original visibility.
    void refresh()
    {
        Row *target = rows.value(solo);
        // A targeted stroke need not change the artist's selected node.
        Row *highlight = rows.value(painting);
        for (auto *r = highlight; r; r = r->above)
            if (r->folded) highlight = r;
        QSet<Row *> path;
        for (auto *r = target; r; r = r->above) path.insert(r);

        resolved.clear();
        const int h = scroll->window()->height();
        const int rowHeight = h <= 590 ? 32 : h <= 760 ? 35 : qBound(36, qRound(h * .046), 48);
        int y = 0;
        for (auto *r : stack->order) {
            const auto *parent = r->above;
            r->inSolo = r == target || (parent && parent->inSolo);
            const bool local = target ? r->inSolo || path.contains(r) : manual.value(r->id, r->original);
            if (local != r->original) resolved.insert(r->id, local);
            r->shown = local && (!parent || parent->shown);
            r->painting = r == highlight;
            r->eye->icon = r->shown ? Icon::Eye : Icon::Closed;
            r->eye->setAccessibleName((r->shown ? QStringLiteral("隐藏 ") : QStringLiteral("显示 ")) + r->name);
            r->setAccessibleName(r->painting ? r->name + QStringLiteral("，AI 正在绘制") : r->name);
            r->setVisible(!parent || (!parent->isHidden() && !parent->folded));
            if (r->isHidden()) continue;
            r->setGeometry(10, y, qMax(0, stack->width() - 19), r->group ? qMin(38, rowHeight) : rowHeight);
            r->update();
            r->eye->update();
            y += r->height() + 2;
        }
        stack->setFixedHeight(y + 5);
        locate->setEnabled(highlight || active);
        reset->setEnabled(target || !manual.isEmpty());
    }

    void toggle(Row *row, bool only)
    {
        if (only) {
            solo = solo == row->id ? QString() : row->id;
        } else {
            if (!solo.isEmpty()) {
                manual = resolved;
                solo.clear();
            }
            auto set = [this](Row *r, bool visible) {
                if (r->original == visible) manual.remove(r->id);
                else manual.insert(r->id, visible);
            };
            if (row->shown) set(row, false);
            else {
                // Clicking a dimmed child reveals its ancestors as well.
                for (auto *r = row; r; r = r->above) set(r, true);
                if (row->group) {
                    bool allHidden = true;
                    for (auto *r : stack->order)
                        if (r->above == row && manual.value(r->id, r->original)) allHidden = false;
                    if (allHidden)
                        for (auto *r : stack->order)
                            if (r->above == row) manual.remove(r->id);
                }
            }
        }
        refresh();
    }
};

WatchLayers::WatchLayers(QWidget *parent) : QWidget(parent), d(new Private(this))
{
    setObjectName(QStringLiteral("watchLayers"));
    setAccessibleName(QStringLiteral("观赏图层"));
    setContextMenuPolicy(Qt::PreventContextMenu);
    setFocusPolicy(Qt::NoFocus);
    setAttribute(Qt::WA_NoMousePropagation);
    connect(d->collapse, &QAbstractButton::clicked, this, [this] {
        if (collapseRequested) collapseRequested();
    });
    connect(d->locate, &QAbstractButton::clicked, this, [this] {
        if (followRequested) followRequested();
        locate();
    });
    connect(d->reset, &QAbstractButton::clicked, this, [this] {
        clearOverrides();
        if (visibilityChanged) visibilityChanged();
    });
    setCollapsed(false);
}

WatchLayers::~WatchLayers() = default;

void WatchLayers::setLayers(const QJsonArray &layers)
{
    if (d->previous == layers) return;
    d->previous = layers;
    // An insertion above a scrolled viewport must not displace the inspected row.
    auto *bar = d->scroll->verticalScrollBar();
    QString anchor;
    int offset = 0;
    if (bar->value() > 0) {
        for (auto *row : d->stack->order) {
            if (row->isHidden() || row->geometry().bottom() < bar->value()) continue;
            anchor = row->id;
            offset = bar->value() - row->y();
            break;
        }
    }
    d->collapse->count = 0;
    d->active = nullptr;
    d->stack->order.clear();
    QHash<QString, Row *> next;
    for (const auto &item : layers) {
        const auto layer = item.toObject();
        const auto id = layer["uuid"].toString();
        const auto parentId = layer["parent_uuid"].toString();
        const bool group = layer["group"].toBool();
        // Attached masks participate in the projection, never as independent eyes.
        if (!group && layer["type"] != "KisPaintLayer") {
            if (layer["active"].toBool()) d->active = next.value(parentId);
            continue;
        }
        if (id.isEmpty() || next.contains(id)) continue;
        auto *row = d->rows.take(id);
        if (!row) {
            row = new Row(d->stack, id);
            for (Button *button : {static_cast<Button *>(row), static_cast<Button *>(row->eye)}) {
                connect(button, &QAbstractButton::clicked, this, [this, row, button] {
                    if (d->rows.value(row->id) != row) return;
                    if (button == row && !button->alt) {
                        if (row->group) {
                            row->folded = !row->folded;
                            d->refresh();
                        } else if (!row->shown || !focusRequested || !focusRequested(row->id)) {
                            row->hint = row->shown ? QStringLiteral("暂无落笔位置") : QStringLiteral("已隐藏，请点眼睛显示");
                            row->update();
                            QTimer::singleShot(1600, row, [row] { row->hint.clear(); row->update(); });
                        }
                        return;
                    }
                    d->toggle(row, button->alt);
                    if (visibilityChanged) visibilityChanged();
                });
            }
        }
        row->name = layer["name"].toString();
        row->setToolTip(QStringLiteral("<qt>") + row->name.toHtmlEscaped() + QStringLiteral("</qt>"));
        row->group = group;
        row->above = next.value(parentId);
        row->depth = layer["depth"].toInt();
        row->original = layer["visible"].toBool(true);
        if (layer["active"].toBool()) d->active = row;
        if (!group) ++d->collapse->count;
        d->stack->order.append(row);
        next.insert(id, row);
    }
    for (auto *removed : d->rows) {
        if (removed->id == d->painting) d->painting.clear();
        d->manual.remove(removed->id);
        removed->hide();
        removed->deleteLater();
    }
    d->rows.swap(next);
    if (!d->rows.contains(d->solo)) d->solo.clear();
    d->refresh();
    if (auto *row = d->rows.value(anchor); row && !row->isHidden())
        bar->setValue(row->y() + offset);
    d->collapse->update();
}

void WatchLayers::setPaintingLayer(const QString &uuid)
{
    if (d->painting == uuid) return;
    d->painting = uuid;
    d->refresh();
}

void WatchLayers::setCollapsed(bool collapsed)
{
    d->collapse->folded = collapsed;
    d->collapse->setToolTip(collapsed ? QStringLiteral("展开图层") : QStringLiteral("收起图层"));
    d->collapse->update();
    d->scroll->setVisible(!collapsed);
    d->reset->setVisible(!collapsed);
    d->locate->setVisible(!collapsed);
}

bool WatchLayers::locate(const QString &uuid)
{
    Row *row = uuid.isEmpty() ? d->rows.value(d->painting, d->active) : d->rows.value(uuid);
    if (!row) return false;
    for (auto *p = row->above; p; p = p->above) p->folded = false;
    d->refresh();
    d->scroll->verticalScrollBar()->setValue(row->geometry().center().y() - d->scroll->viewport()->height() / 2);
    return row->shown;
}

void WatchLayers::setThumbnail(const QString &uuid, const QImage &image)
{
    auto *row = d->rows.value(uuid);
    if (!row || row->group || row->image.cacheKey() == image.cacheKey()) return;
    row->image = image;
    row->update();
}

void WatchLayers::clearOverrides()
{
    d->manual.clear();
    d->solo.clear();
    d->refresh();
}

QHash<QString, bool> WatchLayers::overrides() const
{
    return d->resolved;
}

void WatchLayers::resizeEvent(QResizeEvent *)
{
    d->collapse->setGeometry(13, 7, 126, 28);
    d->scroll->setGeometry(1, band, width() - 1, qMax(0, height() - band));
    d->locate->setGeometry(width() - 68, 7, 28, 28);
    d->reset->setGeometry(width() - 38, 7, 28, 28);
    d->refresh();
}

void WatchLayers::paintEvent(QPaintEvent *)
{
    QPainter p(this);
    p.fillRect(rect(), surface);
    p.fillRect(0, 0, 1, height(), line);
}

}
