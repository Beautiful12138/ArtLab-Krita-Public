// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentWatchStats.h"

#include <QAbstractButton>
#include <QElapsedTimer>
#include <QHash>
#include <QHelpEvent>
#include <QJsonArray>
#include <QLabel>
#include <QLineF>
#include <QPaintEvent>
#include <QLocale>
#include <QMouseEvent>
#include <QPainter>
#include <QPainterPath>
#include <QPointer>
#include <QScrollArea>
#include <QTimer>
#include <QToolTip>
#include <algorithm>
#include <array>
#include <cmath>

namespace KisAgent {
namespace {
constexpr int paletteSize = 9;
constexpr int binCount = 30;
const QPointF noTip(-1, -1);
const QColor ink("#ececf2"), sub("#c6c7d1"), soft("#a4a5b5"), purple("#bcb3ff"), track("#40414a");

QString number(qint64 value)
{
    return QLocale(QLocale::English).toString(value);
}

void label(QPainter &p, QRect box, const QString &text, const QColor &color = sub,
           int px = 12, Qt::Alignment align = Qt::AlignLeft, QFont::Weight weight = QFont::Normal)
{
    if (box.width() < 1) return;
    auto font = p.font();
    font.setPixelSize(px);
    font.setWeight(weight);
    p.setFont(font);
    p.setPen(color);
    p.drawText(box, int(align | Qt::AlignVCenter) | Qt::TextSingleLine,
               p.fontMetrics().elidedText(text, Qt::ElideRight, box.width()));
}

void rounded(QPainter &p, const QRectF &box, const QColor &fill, qreal r)
{
    p.setPen(Qt::NoPen);
    p.setBrush(fill);
    p.drawRoundedRect(box, r, r);
}

class Control final : public QAbstractButton
{
public:
    enum Kind { Fold, Chart, Swatch, Close, Heat };
    Control(QWidget *parent, Kind k, const QString &title) : QAbstractButton(parent), kind(k)
    {
        setFocusPolicy(Qt::NoFocus);
        setCursor(Qt::PointingHandCursor);
        setToolTip(title);
        setAccessibleName(title);
        setAttribute(Qt::WA_Hover);
    }

    QColor shade;
    bool active = false;
    Kind kind;

    void paintEvent(QPaintEvent *) override
    {
        QPainter p(this);
        p.setRenderHint(QPainter::Antialiasing);
        if (kind == Swatch) {
            const auto box = QRectF(rect()).adjusted(2.5, 2.5, -2.5, -2.5);
            p.setPen(QColor(255, 255, 255, 22));
            p.setBrush(shade);
            p.drawRoundedRect(box, 5, 5);
            if (active || underMouse()) {
                p.setBrush(Qt::NoBrush);
                p.setPen(ink);
                p.drawRoundedRect(box.adjusted(-2, -2, 2, 2), 7, 7);
            }
            return;
        }
        if (kind == Heat) {
            rounded(p, rect(), underMouse() ? QColor("#4a4862") : QColor("#3a394e"), 6);
            label(p, rect(), text(), purple, 13, Qt::AlignHCenter);
            return;
        }
        if (underMouse()) rounded(p, rect(), QColor(255, 255, 255, 15), 6);
        p.setPen(QPen(underMouse() ? ink : soft, 1.4, Qt::SolidLine, Qt::RoundCap, Qt::RoundJoin));
        p.setBrush(Qt::NoBrush);
        p.translate(kind == Fold ? 13 : width() / 2, height() / 2);
        if (kind == Close) {
            p.drawLine(-4, -4, 4, 4);
            p.drawLine(-4, 4, 4, -4);
        } else if (kind == Chart) {
            p.drawLine(-6, 6, -6, 0);
            p.drawLine(-2, 6, -2, -6);
            p.drawLine(2, 6, 2, 2);
            p.drawLine(6, 6, 6, -3);
        } else {
            p.setPen(QPen(sub, 1.3, Qt::SolidLine, Qt::RoundCap, Qt::RoundJoin));
            QPainterPath path;
            path.moveTo(-2, 1);
            path.cubicTo(0, -2, 6, -8, 7, -7);
            path.cubicTo(8, -6, 3, 0, 0, 3);
            path.closeSubpath();
            path.moveTo(-2, 1);
            path.cubicTo(-6, 0, -4, 5, -7, 6);
            path.quadTo(-1, 7, 0, 3);
            p.drawPath(path);
            p.translate(108, 0);
            if (active) p.rotate(-90);
            p.drawLine(-3, -1, 0, 2);
            p.drawLine(0, 2, 3, -1);
            p.resetTransform();
            label(p, QRect(29, 0, 84, height()), QStringLiteral("画笔与用色"), ink, 14,
                  Qt::AlignLeft, QFont::DemiBold);
        }
    }
};

struct Stat {
    QString key, name;
    qint64 count = 0;
    QPointF focus = noTip;
};
using Counts = QHash<QString, Stat>;

// Reserve an overflow bucket instead of retaining arbitrary names forever.
Stat &add(Counts &table, QString key, const QString &name, int limit)
{
    if (table.size() >= limit && !table.contains(key)) key.clear();
    auto &entry = table[key];
    entry.key = key;
    entry.name = key.isEmpty() ? QStringLiteral("其他") : name.left(256);
    ++entry.count;
    return entry;
}

QList<Stat> ranked(const Counts &table)
{
    auto items = table.values();
    std::sort(items.begin(), items.end(), [](const Stat &a, const Stat &b) {
        return a.count == b.count ? a.key < b.key : a.count > b.count;
    });
    return items;
}
}

struct WatchStats::Private {
    Control *fold, *chart;
    std::array<Control *, paletteSize> chips;
    bool collapsed = false, erasing = false;
    QElapsedTimer running, lifetime;
    qint64 accumulated = 0, total = 0, colored = 0;
    struct Interval { qint64 index = -1, count = 0; };
    std::array<Interval, binCount> activity;
    qreal length = 0, size = 0, opacity = -1;
    QString preset;
    QColor color, picked;
    QList<QColor> palette;
    Counts layers, brushes, colors;
    QPointF tip = noTip;
    QRectF area;
    QSize canvas;
    QImage mask;
    QVector<qreal> hits;
    mutable QImage heat;
    QPointer<QWidget> popup;
};

WatchStats::WatchStats(QWidget *parent)
    : QWidget(parent), d(std::make_unique<Private>())
{
    setObjectName(QStringLiteral("watchStats"));
    setFocusPolicy(Qt::NoFocus);
    d->lifetime.start();
    d->fold = new Control(this, Control::Fold, QStringLiteral("收起或展开画笔与用色"));
    d->chart = new Control(this, Control::Chart, QStringLiteral("查看绘画统计"));
    connect(d->fold, &QAbstractButton::clicked, this, [this] { if (toggleCollapse) toggleCollapse(); });
    connect(d->chart, &QAbstractButton::clicked, this, [this] { if (showStats) showStats(); });
    for (auto &chip : d->chips) {
        chip = new Control(this, Control::Swatch, {});
        connect(chip, &QAbstractButton::clicked, this, [this, chip] {
            d->picked = chip->shade; // Spectator swatch only, never the artist's foreground.
            arrange();
            update();
        });
    }
    arrange();
}

WatchStats::~WatchStats()
{
    if (d->popup) d->popup->close();
}

void WatchStats::setRunning(bool running)
{
    if (running == d->running.isValid()) return;
    if (running) d->running.start();
    else {
        d->accumulated += d->running.elapsed();
        d->running.invalidate();
    }
}

QString WatchStats::elapsed() const
{
    const auto seconds = (d->accumulated + (d->running.isValid() ? d->running.elapsed() : 0)) / 1000;
    return QStringLiteral("%1:%2:%3").arg(seconds / 3600, 2, 10, QLatin1Char('0'))
        .arg(seconds / 60 % 60, 2, 10, QLatin1Char('0')).arg(seconds % 60, 2, 10, QLatin1Char('0'));
}

qint64 WatchStats::strokeCount() const { return d->total; }
QPointF WatchStats::tip() const { return d->tip; }
qreal WatchStats::brushSize() const { return d->size; }
QColor WatchStats::brushColor() const { return d->color; }
QRectF WatchStats::lastArea() const { return d->area; }
QPointF WatchStats::layerFocus(const QString &uuid) const
{
    return uuid.isEmpty() ? noTip : d->layers.value(uuid).focus;
}

void WatchStats::record(const QJsonObject &params, const QJsonObject &result, const QString &layerName)
{
    const auto points = params["points"].toArray();
    if (points.isEmpty() || !result["ok"].toBool(true)) return;
    ++d->total;
    const auto index = d->lifetime.elapsed() / 2000;
    auto &interval = d->activity[index % binCount];
    if (interval.index != index) interval = {index, 0};
    ++interval.count;

    // Snapshot metadata is optional. A foreground request can omit settings
    // inherited from Krita, so leave unknown values blank.
    const auto brush = result["_artlab_brush"].toObject();
    d->preset = brush["preset_name"].toString(params["preset_name"].toString()).left(256);
    d->size = brush["size"].toDouble(params["size"].toDouble());
    d->opacity = brush["opacity"].toDouble(params["opacity"].toDouble(-1));
    d->erasing = brush["eraser"].toBool(params["pointer_type"] == "eraser") ||
                 brush["blend_mode"].toString(params["blend_mode"].toString()) == "erase";
    if (!d->preset.isEmpty()) add(d->brushes, d->preset, d->preset, 256);
    d->color = QColor(brush["color"].toString(params["color"].toString()).left(7));
    if (!d->erasing && d->color.isValid() && d->color.alpha()) {
        const auto key = d->color.name().toUpper();
        add(d->colors, key, key, 2048);
        ++d->colored;
        d->palette.removeAll(d->color);
        d->palette.prepend(d->color);
        if (d->palette.size() > paletteSize) d->palette.removeLast();
        d->picked = d->color;
    }

    const QSize size(params["_watch_image_width"].toInt(), params["_watch_image_height"].toInt());
    if (d->canvas != size) {
        d->canvas = size;
        for (auto &layer : d->layers) layer.focus = noTip;
        QSize grid = size.isEmpty() ? QSize(0, 0) : size.scaled(160, 160, Qt::KeepAspectRatio).expandedTo(QSize(1, 1));
        d->mask = QImage(grid, QImage::Format_Grayscale8);
        d->hits.fill(0, d->mask.width() * d->mask.height());
    }
    // Count a visited cell only once per stroke, independent of input sampling.
    // No point arrays or recipe resources survive record().
    QPainter raster;
    if (!d->mask.isNull()) {
        d->mask.fill(0);
        if (raster.begin(&d->mask)) {
            raster.scale(qreal(d->mask.width()) / size.width(), qreal(d->mask.height()) / size.height());
            raster.setPen(QPen(Qt::white, 0));
        }
    }
    QPointF first, lo, hi, prev;
    qreal distance = 0;
    for (qsizetype i = 0; i < points.size(); ++i) {
        const auto point = points.at(i).toObject();
        const QPointF pos(point["x"].toDouble(), point["y"].toDouble());
        if (i == 0) {
            first = lo = hi = pos;
            if (raster.isActive()) raster.drawPoint(first);
        } else {
            distance += QLineF(prev, pos).length();
            lo = {qMin(lo.x(), pos.x()), qMin(lo.y(), pos.y())};
            hi = {qMax(hi.x(), pos.x()), qMax(hi.y(), pos.y())};
            if (raster.isActive()) raster.drawLine(prev, pos);
        }
        prev = pos;
    }
    if (raster.isActive()) {
        raster.end();
        for (int y = 0; y < d->mask.height(); ++y) {
            const auto *row = d->mask.constScanLine(y);
            for (int x = 0; x < d->mask.width(); ++x)
                if (row[x]) ++d->hits[y * d->mask.width() + x];
        }
    }
    d->heat = {};
    d->length += result["stroke_length_px"].toDouble(distance);
    const QRectF canvas(QPointF(0, 0), QSizeF(size));
    d->tip = canvas.contains(prev) ? prev : noTip;
    const qreal r = qMax(.5, d->size / 2);
    d->area = QRectF(lo, hi).adjusted(-r, -r, r, r).intersected(canvas);
    const auto impact = result["impact"].toObject();
    if (impact["available"].toBool()) {
        const auto b = impact["target"].toObject()["bounds"].toObject();
        d->area = QRectF(b["x"].toDouble(), b["y"].toDouble(),
                         b["width"].toDouble(), b["height"].toDouble()).intersected(canvas);
    }
    const auto id = params["_watch_uuid"].toString(result["layer_uuid"].toString(params["target_uuid"].toString()));
    if (!id.isEmpty()) {
        auto &layer = add(d->layers, id, layerName, 512);
        if (!d->area.isEmpty()) layer.focus = d->area.center();
        else if (d->tip != noTip) layer.focus = d->tip;
    }
    arrange();
    update();
}

QImage WatchStats::heatMap(QSize imageSize) const
{
    if (imageSize != d->canvas || d->mask.isNull()) return {};
    if (!d->heat.isNull()) return d->heat;
    const int w = d->mask.width(), h = d->mask.height();
    // Separable triangular blur in image space. Alpha is zero outside visits.
    auto data = d->hits;
    QVector<qreal> temp(data.size());
    for (int pass = 0; pass < 2; ++pass) {
        const int stride = pass ? w : 1;
        for (int y = 0; y < h; ++y) {
            for (int x = 0; x < w; ++x) {
                const int idx = y * w + x, pos = pass ? y : x;
                qreal sum = 0;
                for (int k = qMax(-8, -pos); k <= qMin(8, (pass ? h : w) - 1 - pos); ++k)
                    sum += (9 - qAbs(k)) * data.at(idx + k * stride);
                temp[idx] = sum;
            }
        }
        data.swap(temp);
    }
    const auto peak = *std::max_element(data.cbegin(), data.cend());
    d->heat = QImage(d->mask.size(), QImage::Format_ARGB32_Premultiplied);
    if (d->heat.isNull()) return {};
    d->heat.fill(Qt::transparent);
    if (peak <= 0) return d->heat;
    const QRgb ramp[] = {qRgba(98, 85, 237, 0), qRgba(93, 217, 232, 120),
                         qRgba(255, 188, 75, 180), qRgba(255, 89, 56, 229)};
    for (int y = 0; y < h; ++y) {
        auto *row = reinterpret_cast<QRgb *>(d->heat.scanLine(y));
        for (int x = 0; x < w; ++x) {
            const qreal t = 3 * std::sqrt(data.at(y * w + x) / peak);
            if (t <= 0) continue;
            const int n = qMin(2, int(t));
            const auto a = ramp[n], b = ramp[n + 1];
            const auto mix = [t, n](int l, int r) { return qRound(l + (r - l) * (t - n)); };
            row[x] = qPremultiply(qRgba(mix(qRed(a), qRed(b)), mix(qGreen(a), qGreen(b)),
                                        mix(qBlue(a), qBlue(b)), mix(qAlpha(a), qAlpha(b))));
        }
    }
    return d->heat;
}

void WatchStats::setCollapsed(bool collapsed)
{
    d->collapsed = collapsed;
    arrange();
    update();
}

void WatchStats::resizeEvent(QResizeEvent *) { arrange(); }

void WatchStats::arrange()
{
    d->fold->setGeometry(12, 7, 133, 28);
    d->fold->active = d->collapsed;
    d->fold->update();
    d->chart->setGeometry(width() - 39, 7, 28, 28);
    d->chart->setVisible(!d->collapsed);
    const int chipHeight = qBound(25, height() / 6, 40);
    for (int i = 0; i < paletteSize; ++i) {
        auto *chip = d->chips[i];
        const bool show = !d->collapsed && i < d->palette.size() && height() >= 125;
        chip->setVisible(show);
        if (!show) continue;
        const int x = 15 + i * (width() - 30) / paletteSize;
        const int right = 15 + (i + 1) * (width() - 30) / paletteSize;
        chip->setGeometry(x, height() - chipHeight - 12, right - x, chipHeight);
        if (chip->shade != d->palette.at(i)) {
            chip->shade = d->palette.at(i);
            const auto key = chip->shade.name().toUpper();
            chip->setAccessibleName(key);
            chip->setToolTip(key);
        }
        chip->active = chip->shade == d->picked;
        chip->update();
    }
}

void WatchStats::paintEvent(QPaintEvent *)
{
    QPainter p(this);
    p.setRenderHint(QPainter::Antialiasing);
    p.fillRect(rect(), QColor("#222329"));
    p.fillRect(0, 0, width(), 1, QColor("#373840"));
    if (d->collapsed) return;
    const int chipTop = height() - qBound(25, height() / 6, 40) - 12;
    const int top = qMax(42, 42 + (chipTop - 114) / 3);
    rounded(p, QRectF(17, top, 54, 41), QColor("#17181d"), 7);
    const QColor preview = d->picked.isValid() ? d->picked : soft;
    p.save();
    p.translate(18, top + 7);
    p.scale(.78, .78);
    QPainterPath swash;
    swash.moveTo(3, 28);
    swash.cubicTo(11, 21, 26, 7, 36, 6);
    swash.cubicTo(48, 5, 21, 24, 33, 22);
    swash.quadTo(46, 16, 64, 10);
    swash.cubicTo(50, 17, 34, 31, 28, 28);
    swash.cubicTo(18, 23, 44, 6, 31, 12);
    swash.closeSubpath();
    p.fillPath(swash, preview);
    p.restore();
    auto name = d->preset.isEmpty() ? (d->total ? QStringLiteral("当前画笔") : QStringLiteral("等待落笔")) : d->preset;
    if (d->erasing) name = QStringLiteral("擦除 · ") + name;
    label(p, QRect(82, top, width() - 98, 20), name, ink, 14, Qt::AlignLeft, QFont::Medium);
    const auto diameter = d->size > 0 ? QString::number(d->size, 'f', 1) + " px" : QStringLiteral("— px");
    const auto opacity = d->opacity >= 0 ? QString::number(qRound(d->opacity * 100)) + "%" : QStringLiteral("—");
    p.setBrush(Qt::NoBrush);
    p.setPen(QPen(soft, 1));
    p.drawEllipse(QPointF(88, top + 31), 5, 5);
    p.drawLine(84, top + 35, 92, top + 27);
    label(p, QRect(99, top + 20, 65, 21), diameter, soft);
    const int split = 109 + p.fontMetrics().horizontalAdvance(diameter);
    rounded(p, QRectF(split, top + 30, 3, 3), QColor("#666875"), 1.5);
    QPainterPath drop;
    drop.moveTo(split + 20, top + 25);
    drop.cubicTo(split + 7, top + 41, split + 33, top + 41, split + 20, top + 25);
    p.strokePath(drop, QPen(soft, 1));
    label(p, QRect(split + 31, top + 20, 54, 21), opacity, soft);
    if (height() < 125) return;
    const int y = chipTop - 23;
    label(p, QRect(17, y, 110, 21), QStringLiteral("最近用色"), soft);
    if (d->picked.isValid())
        label(p, QRect(width() - 117, y, 100, 21), d->picked.name().toUpper(), ink, 12, Qt::AlignRight);
    else
        label(p, QRect(17, chipTop, width() - 34, 24), QStringLiteral("暂无用色"), soft);
}

class WatchStats::Details final : public QWidget
{
    QPointer<WatchStats> stats;
    QWidget *popup;
    QList<Stat> pens, layers, colors;
    qint64 last = -1;
    int hover = -1;
    QString pressed;
    static constexpr int firstLayer = 346;
    static constexpr int row = 24;

    int layerAt(QPoint pos) const
    {
        const int index = (pos.y() - firstLayer) / row;
        if (pos.y() < firstLayer || index >= layers.size() || !stats || !stats->locateLayer ||
            layers.at(index).key.isEmpty()) return -1;
        return index;
    }

public:
    Details(WatchStats *owner, QWidget *panel) : QWidget(panel), stats(owner), popup(panel)
    {
        setMouseTracking(true);
        setFocusPolicy(Qt::NoFocus);
        auto *timer = new QTimer(this);
        connect(timer, &QTimer::timeout, this, [this] { refresh(); });
        timer->start(500);
        refresh();
    }

    void refresh()
    {
        if (!stats) return;
        const auto &s = *stats->d;
        if (last != s.total) {
            last = s.total;
            pens = ranked(s.brushes);
            layers = ranked(s.layers);
            colors = ranked(s.colors);
            setFixedHeight(firstLayer + row * qMax(1, int(layers.size())));
        }
        update();
    }

    void paintEvent(QPaintEvent *event) override
    {
        if (!stats) return;
        const auto &s = *stats->d;
        QPainter p(this);
        p.setRenderHint(QPainter::Antialiasing);
        p.fillRect(rect(), QColor("#292a32"));
        const int w = width();
        auto heading = [&](int y, const QString &title) { label(p, {0, y, w, 22}, title, soft); };
        auto meter = [&](int y, const Stat &item, qint64 max, int left) {
            const int right = qMax(40, p.fontMetrics().horizontalAdvance(number(item.count)) + 6);
            label(p, {0, y, left - 7, row}, item.name);
            label(p, {w - right, y, right, row}, number(item.count), sub, 12, Qt::AlignRight);
            const int length = w - left - right;
            if (length <= 0) return;
            rounded(p, QRectF(left, y + 10, length, 5), track, 2.5);
            rounded(p, QRectF(left, y + 10, length * qreal(item.count) / qMax<qint64>(1, max), 5), purple, 2.5);
        };

        label(p, {0, 0, w / 3, 24}, number(s.total) + QStringLiteral(" 笔"));
        const auto count = s.layers.contains(QString()) ? QStringLiteral("512+ 层") :
                             QStringLiteral("%1 层落笔").arg(s.layers.size());
        label(p, {w / 3, 0, w / 3, 24}, count, sub, 12, Qt::AlignHCenter);
        label(p, {w * 2 / 3, 0, w / 3, 24}, stats->elapsed(), sub, 12, Qt::AlignRight);
        label(p, {0, 25, w / 2, 24}, QStringLiteral("笔迹累计长度"));
        label(p, {w / 2, 25, w - w / 2, 24}, number(qRound64(s.length)) + " px", sub, 12, Qt::AlignRight);
        heading(62, QStringLiteral("近一分钟落笔次数"));
        const auto newest = s.lifetime.elapsed() / 2000;
        qint64 peak = 1;
        for (const auto &bin : s.activity)
            if (bin.index > newest - binCount) peak = qMax(peak, bin.count);
        p.fillRect(0, 141, w, 1, track);
        for (int i = 0; i < binCount; ++i) {
            const auto id = newest - binCount + i + 1;
            if (id < 0) continue;
            const auto &bin = s.activity[id % binCount];
            if (bin.index != id || !bin.count) continue;
            const qreal height = qMax(2., 50. * bin.count / peak);
            rounded(p, QRectF(i * w / binCount, 142 - height, qMax(1, w / binCount - 2), height),
                    QColor("#afa5ff"), 1.5);
        }
        heading(156, QStringLiteral("常用画笔"));
        for (int i = 0; i < 3 && i < pens.size(); ++i)
            meter(180 + i * row, pens.at(i), s.total, qMin(124, w / 2));
        if (pens.isEmpty()) heading(182, QStringLiteral("暂无画笔记录"));
        heading(263, QStringLiteral("用色分布"));
        if (colors.isEmpty()) heading(286, QStringLiteral("暂无用色"));
        else {
            rounded(p, QRectF(0, 290, w, 14), track, 4);
            int x = 0;
            qint64 sum = 0;
            for (int i = 0; i < paletteSize && i < colors.size(); ++i) {
                const auto &c = colors.at(i);
                sum += c.count;
                const int next = qRound(w * qreal(sum) / s.colored);
                if (!c.key.isEmpty() && next > x)
                    rounded(p, QRectF(x, 290, qMax(1, next - x - 1), 14), QColor(c.key), 2);
                x = next;
            }
        }
        heading(319, QStringLiteral("图层笔数"));
        if (layers.isEmpty()) heading(firstLayer, QStringLiteral("暂无落笔图层"));
        for (int i = 0; i < layers.size(); ++i) {
            const int y = firstLayer + row * i;
            if (y > event->rect().bottom()) break;
            if (y + row < event->rect().top()) continue;
            if (hover == i) rounded(p, QRectF(0, y, w, row), QColor("#3a394e"), 5);
            meter(y, layers.at(i), layers.first().count, qMin(112, w / 2));
        }
    }

    bool event(QEvent *event) override
    {
        if (event->type() != QEvent::ToolTip || !stats) return QWidget::event(event);
        auto *help = static_cast<QHelpEvent *>(event);
        const int x = help->pos().x(), y = help->pos().y();
        const auto &s = *stats->d;
        QString text;
        if (y >= 88 && y <= 144) {
            const int interval = binCount - 1 - qBound(0, x * binCount / qMax(1, width()), binCount - 1);
            const auto id = s.lifetime.elapsed() / 2000 - interval;
            const auto &bin = s.activity[qMax<qint64>(0, id) % binCount];
            text = QStringLiteral("%1–%2 秒前 · %3 笔").arg(interval * 2).arg(interval * 2 + 2)
                   .arg(id >= 0 && bin.index == id ? bin.count : 0);
        } else if (y >= 289 && y <= 305 && s.colored) {
            qint64 sum = 0;
            text = QStringLiteral("其他用色");
            for (int i = 0; i < paletteSize && i < colors.size(); ++i) {
                const auto &c = colors.at(i);
                sum += c.count;
                if (x < qRound(width() * qreal(sum) / s.colored)) {
                    text = c.name + QStringLiteral(" · %1%").arg(100. * c.count / s.colored, 0, 'f', 1);
                    break;
                }
            }
        } else if (y >= firstLayer && (y - firstLayer) / row < layers.size()) {
            text = layers.at((y - firstLayer) / row).name.toHtmlEscaped();
        } else if (y >= 180 && y < 180 + 3 * row && (y - 180) / row < pens.size()) {
            text = pens.at((y - 180) / row).name.toHtmlEscaped();
        }
        if (text.isEmpty()) QToolTip::hideText();
        else QToolTip::showText(help->globalPos(), text, this);
        return true;
    }

    void mouseMoveEvent(QMouseEvent *e) override
    {
        hover = layerAt(e->pos());
        setCursor(hover >= 0 ? Qt::PointingHandCursor : Qt::ArrowCursor);
        update();
    }
    void leaveEvent(QEvent *) override { hover = -1; update(); }
    void mousePressEvent(QMouseEvent *e) override
    {
        const int i = layerAt(e->pos());
        pressed = i >= 0 && e->button() == Qt::LeftButton ? layers.at(i).key : QString();
    }
    void mouseReleaseEvent(QMouseEvent *e) override
    {
        const int i = layerAt(e->pos());
        if (e->button() != Qt::LeftButton || i < 0 || pressed != layers.at(i).key) return;
        const auto callback = stats->locateLayer;
        const auto id = pressed;
        pressed.clear();
        popup->close();
        if (stats && callback) callback(id);
    }
};

QWidget *WatchStats::createPopup(QWidget *parent)
{
    if (d->popup) d->popup->close();
    auto *panel = new QWidget(parent);
    d->popup = panel;
    panel->setObjectName(QStringLiteral("watchStatsPopup"));
    panel->setAttribute(Qt::WA_DeleteOnClose);
    panel->setAttribute(Qt::WA_NoMousePropagation);
    panel->setAttribute(Qt::WA_StyledBackground);
    panel->setStyleSheet(
        "#watchStatsPopup {background:#292a32;border:1px solid #454650;border-radius:12px;}"
        "QScrollArea {background:transparent;border:0;}"
        "QScrollBar:vertical {width:6px;background:transparent;}"
        "QScrollBar::handle:vertical {background:#50515e;border-radius:3px;min-height:20px;}"
        "QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;}"
        "QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {background:transparent;}");
    const int w = qMin(335, qMax(1, parent->width() - 16));
    const int h = qMin(615, qMax(1, parent->height() - 66));
    panel->setFixedSize(w, h);
    auto *heading = new QLabel(QStringLiteral("绘画统计　<span style='color:#a4a5b5;font-size:12px;font-weight:400'>本次观赏</span>"), panel);
    heading->setStyleSheet("color:#ececf2;font-size:14px;font-weight:600;background:transparent;border:none");
    heading->setGeometry(18, 13, w - 60, 28);
    auto *close = new Control(panel, Control::Close, QStringLiteral("关闭绘画统计"));
    close->setGeometry(w - 45, 13, 28, 28);
    connect(close, &QAbstractButton::clicked, panel, &QWidget::close);
    auto *scroll = new QScrollArea(panel);
    scroll->setGeometry(18, 52, w - 36, qMax(1, h - 114));
    scroll->setFocusPolicy(Qt::NoFocus);
    scroll->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    scroll->setWidgetResizable(true);
    scroll->setWidget(new Details(this, panel));
    scroll->viewport()->setAutoFillBackground(false);
    auto *jump = new Control(panel, Control::Heat, QStringLiteral("切换落笔热力图"));
    jump->setText(heatEnabled && heatEnabled() ? QStringLiteral("关闭落笔热力图") : QStringLiteral("查看落笔热力图"));
    jump->setGeometry(18, h - 48, w - 36, 32);
    connect(jump, &QAbstractButton::clicked, this, [this, panel] {
        const auto callback = toggleHeat;
        panel->close();
        if (callback) callback();
    });
    return panel;
}
}
