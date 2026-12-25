// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentWatch.h"
#include "KisAgentWatchFrames.h"
#include "KisAgentWatchDock.h"
#include "KisAgentWatchStats.h"
#include "KisAgentWatchReference.h"
#include <QKeyEvent>
#include <QMimeData>
#include <QPushButton>
#include <QDropEvent>
#include <QVBoxLayout>
#include <QUrl>
#include <QTimer>
#include "KisAgentWatchLayers.h"
#include "KisAgentWorkspace.h"
#include "KisDocument.h"
#include "KisView.h"
#include "kis_image.h"
#include <KoDocumentInfo.h>
#include <QApplication>
#include <QFileInfo>
#include <QLabel>
#include <QMouseEvent>
#include <QPainter>
#include <QPainterPath>
#include <QTimer>
#include <QToolButton>
#include <QWheelEvent>
#include <cmath>

namespace KisAgent {
namespace {
constexpr int barHeight = 56;
constexpr int footer = 36;
enum class Glyph { Compare, Settings, Snapshot, Stats, Edit, Panel, Note, Pause };

QIcon icon(Glyph glyph)
{
    QPixmap pix(48, 48);
    pix.fill(Qt::transparent);
    QPainter p(&pix);
    p.scale(2, 2);
    p.setRenderHint(QPainter::Antialiasing);
    const QColor ink(glyph == Glyph::Pause ? "#b8afff" : "#d4d4de");
    p.setPen(QPen(ink, 1.75, Qt::SolidLine, Qt::RoundCap, Qt::RoundJoin));
    switch (glyph) {
    case Glyph::Edit:
        p.drawLine(4, 19, 7, 15);
        p.drawLine(7, 15, 17, 4);
        p.drawLine(17, 4, 20, 7);
        p.drawLine(20, 7, 9, 18);
        p.drawLine(9, 18, 4, 19);
        p.drawLine(13, 20, 21, 20);
        break;
    case Glyph::Stats:
        p.drawLine(4, 19, 4, 9);
        p.drawLine(10, 19, 10, 4);
        p.drawLine(16, 19, 16, 13);
        p.drawLine(21, 19, 21, 7);
        break;
    case Glyph::Compare:
        p.drawLine(12, 2, 12, 22);
        for (int i = 0; i < 2; ++i) {
            p.drawLine(8, 5, 3, 5);
            p.drawLine(3, 5, 3, 19);
            p.drawLine(3, 19, 8, 19);
            p.translate(24, 0);
            p.scale(-1, 1);
        }
        break;
    case Glyph::Snapshot:
        p.drawRoundedRect(QRectF(2.5, 7, 19, 13), 2, 2);
        p.drawEllipse(QPoint(12, 13), 3, 3);
        p.drawLine(8, 7, 10, 4);
        p.drawLine(10, 4, 14, 4);
        p.drawLine(14, 4, 16, 7);
        break;
    case Glyph::Settings:
        p.drawLine(3, 7, 7, 7);
        p.drawLine(12, 7, 21, 7);
        p.drawEllipse(QRectF(7, 4.5, 5, 5));
        p.drawLine(3, 17, 12, 17);
        p.drawLine(17, 17, 21, 17);
        p.drawEllipse(QRectF(12, 14.5, 5, 5));
        break;
    case Glyph::Note: {
        QPainterPath path;
        path.moveTo(6, 17);
        path.quadTo(3, 17, 3, 14);
        path.lineTo(3, 7);
        path.quadTo(3, 4, 6, 4);
        path.lineTo(18, 4);
        path.quadTo(21, 4, 21, 7);
        path.lineTo(21, 14);
        path.quadTo(21, 17, 18, 17);
        path.lineTo(12, 17);
        path.lineTo(6, 21);
        path.closeSubpath();
        p.drawPath(path);
        p.drawLine(8, 9, 16, 9);
        p.drawLine(8, 12, 13, 12);
        break;
    }
    case Glyph::Panel:
        p.drawRoundedRect(QRectF(2.5, 4, 19, 16), 2, 2);
        p.drawLine(15, 4, 15, 20);
        break;
    case Glyph::Pause:
        p.setBrush(ink);
        p.setPen(Qt::NoPen);
        for (int x : {5, 14}) p.drawRoundedRect(QRectF(x, 4, 5, 16), 1.5, 1.5);
        break;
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
    b->setIconSize({18, 18});
    b->setCursor(Qt::PointingHandCursor);
    b->setStyleSheet(QStringLiteral(
        "QToolButton {color:#f2f2f6; border:0; border-radius:6px; background:transparent; font-size:13px}"
        "QToolButton:hover {background:#3a3b44} QToolButton:checked {background:#5a5281}"));
    return b;
}
}

WatchWindow::WatchWindow(QWidget *parent, KisView *view)
    : QWidget(parent), m_view(view), m_focus(parent->focusWidget())
{
    setObjectName("artlabWatch");
    setAttribute(Qt::WA_OpaquePaintEvent);
    setAttribute(Qt::WA_NoMousePropagation);
    setFocusPolicy(Qt::StrongFocus);
    setCursor(Qt::ArrowCursor);
    setAcceptDrops(bool(view));
    m_canvas = new WatchCanvas(this);
    m_layers = new WatchLayers(this);
    m_stats = new WatchStats(this);
    m_dock = new WatchDock(this, m_layers, m_stats);
    m_grip = new QWidget(this);
    m_grip->setCursor(Qt::SplitHCursor);
    m_grip->setToolTip(QStringLiteral("拖动调整侧栏宽度，双击复位"));
    m_grip->installEventFilter(this);
    m_frames = new WatchFrames(this);
    m_reader = new WatchReference(this);
    m_oldReader = new WatchReference(this);
    m_expand = button(this, Glyph::Panel, QStringLiteral("切换侧栏"));
    m_note = button(this, Glyph::Note, QStringLiteral("框选批注"));
    m_note->setCheckable(true);
    m_compare = button(this, Glyph::Compare, QStringLiteral("对照"));
    m_options = button(this, Glyph::Settings, QStringLiteral("观赏"));
    m_summary = button(this, Glyph::Stats, QStringLiteral("绘画统计"));
    m_snapshotButton = button(this, Glyph::Snapshot, QStringLiteral("固定快照"));
    for (auto *b : {m_compare, m_options, m_summary, m_snapshotButton}) {
        b->setToolButtonStyle(Qt::ToolButtonTextBesideIcon);
        b->setText(b->accessibleName());
    }
    m_summary->setIconSize({16, 16});
    m_size = new QLabel(this);
    m_size->setStyleSheet("font-size:12px;color:#a6a7b4");
    m_stop = button(this, Glyph::Pause, QStringLiteral("停止并接管"));
    m_stop->setProperty("artlab_stop", true);
    m_stop->setAttribute(Qt::WA_AcceptTouchEvents);
    m_stop->setToolButtonStyle(Qt::ToolButtonTextBesideIcon);
    m_stop->setIconSize({16, 16});
    m_stop->setStyleSheet(QStringLiteral(
        "QToolButton {background:#39384a; color:#c4bbff; border:0; border-radius:8px;"
        "padding-left:9px; font-size:13px; font-weight:600} QToolButton:hover {background:#48455e}"));
    m_hint = new QLabel(this);
    m_hint->setAttribute(Qt::WA_TransparentForMouseEvents);
    m_hint->setTextFormat(Qt::PlainText);
    m_hint->setStyleSheet("color:#f2f2f6;background:#34353d;border-radius:6px;padding:6px 12px;font-size:13px");
    m_hint->hide();
    m_hintTimer = new QTimer(this);
    m_hintTimer->setSingleShot(true);
    connect(m_hintTimer, &QTimer::timeout, m_hint, &QLabel::hide);
    connect(m_stop, &QToolButton::pressed, this, [this] {
        if (connected() && pause) pause();
    });
    // Wait for release before removing the last input shield over the editor.
    connect(m_stop, &QToolButton::clicked, this, [this] {
        if (!connected() && !m_stopping && edit) edit();
    });
    connect(m_note, &QToolButton::clicked, this, [this] {
        if (connected() && notes) notes();
    });
    connect(m_expand, &QToolButton::clicked, this, [this] { m_folded = !m_folded; placeControls(); });
    connect(m_compare, &QToolButton::clicked, this, [this] { showChoices(true); });
    connect(m_options, &QToolButton::clicked, this, [this] { showChoices(false); });
    connect(m_summary, &QToolButton::clicked, this, &WatchWindow::showStats);
    connect(m_snapshotButton, &QToolButton::clicked, this, [this] {
        if (m_snapshot.isNull()) captureSnapshot();
        else compare(m_source == Snapshot ? None : Snapshot);
    });
    m_canvas->hovered = [this](QPointF point) { m_dock->hoverAt(point); };
    m_canvas->togglePure = [this] { setPure(!m_pure); };
    m_canvas->exitCompare = [this] { compare(None); };
    m_dock->layerFocus = [this](const QString &id) { return m_stats->layerFocus(id); };
    m_dock->revealRequested = [this] { m_folded = false; placeControls(); };
    m_stats->showStats = [this] { showStats(); };
    m_stats->toggleHeat = [this] { m_heat = !m_heat; effects(); };
    m_stats->heatEnabled = [this] { return m_heat; };
    m_stats->locateLayer = [this](const QString &id) {
        m_folded = false;
        placeControls();
        m_dock->locateLayer(id);
    };
    m_reader->ready = [this](const QImage &image, const QString &message) {
        if (m_stopping || !m_view) return;
        if (!image.isNull() || message.isEmpty()) {
            m_reference = image;
            if (m_source == Reference) compare(image.isNull() ? None : Reference);
        }
        if (!message.isEmpty()) hint(message);
    };
    m_oldReader->ready = [this](const QImage &image, const QString &message) {
        if (m_stopping || !m_view) return;
        if (image.isNull()) return hint(message);
        m_old = image;
        if (m_source == Previous) compare(Previous);
        hint(QStringLiteral("已载入旧稿，按住 B 查看"));
    };
    m_layers->visibilityChanged = [this] { requestFrame(); };
    m_frames->busy = [this] { return m_stopping || !m_view || (busy && busy()); };
    m_frames->thumbnail = [this](const QString &uuid, const QImage &image) {
        if (m_view && !m_stopping) m_layers->setThumbnail(uuid, image);
    };
    m_frames->ready = [this](const QImage &image, qint64 revision, const QString &warning) {
        if (!m_view || !m_view->image() || m_stopping) return;
        const auto fullSize = m_view->image()->bounds().size();
        const bool first = !m_canvas->hasFrame();
        if (m_old.isNull() && !first && revision > m_canvas->revision() && !image.isNull())
            m_previous = m_canvas->frame();
        m_canvas->setFrame(image, fullSize, revision);
        m_dock->setFrame(m_canvas->frame(), fullSize);
        if (m_source == Previous && m_old.isNull()) compare(Previous);
        if (m_canvas->revision() >= m_tipRevision) m_dock->setTip(m_stats->tip());
        effects();
        if (!warning.isEmpty()) m_layers->clearOverrides();
        if (!warning.isEmpty() || (first && image.size() != fullSize)) {
            hint(image.isNull() ? QStringLiteral("画面暂时无法刷新") :
                 image.size() != fullSize ? QStringLiteral("大画布使用缩小预览，暂不支持单独显隐") :
                 QStringLiteral("无法单独预览这些图层，已恢复原稿显示"));
        }
        m_note->setEnabled(connected() && m_canvas->hasFrame());
        updateFooter();
    };
    auto *clock = new QTimer(this);
    connect(clock, &QTimer::timeout, this, &WatchWindow::updateFooter);
    if (view) clock->start(1000);
    parent->installEventFilter(this);
    setGeometry(parent->rect());
    m_folded = width() <= 810;
    setStatus(view ? WatchState::Local : WatchState::Waiting);
    show();
    raise();
    if (parent->isActiveWindow()) setFocus(Qt::OtherFocusReason);
}

KisView *WatchWindow::view() const { return m_view; }

bool WatchWindow::connected() const
{
    return m_state == WatchState::Connected || m_state == WatchState::Painting;
}

void WatchWindow::hint(const QString &text)
{
    m_hint->setText(m_hint->fontMetrics().elidedText(text, Qt::ElideMiddle, qMax(60, width() - 50)));
    m_hint->adjustSize();
    m_hint->move((width() - m_hint->width()) / 2, barHeight + 10);
    m_hint->raise();
    m_hint->show();
    m_hintTimer->start(3300);
}

void WatchWindow::updateFooter()
{
    if (!m_view) return;
    m_summary->setText(QStringLiteral("%1     ·     %2 笔     ·     %3 层")
                       .arg(m_stats->elapsed()).arg(m_stats->strokeCount()).arg(m_names.size()));
    if (m_canvas->hasFrame()) {
        const auto size = m_canvas->sourceSize();
        m_size->setText(QStringLiteral("%1 × %2 px").arg(size.width()).arg(size.height()));
    }
}

void WatchWindow::record(const QJsonObject &params, const QJsonObject &result, qint64 revision)
{
    if (!m_view || !m_view->image()) return;
    const auto id = result["layer_uuid"].toString(params["target_uuid"].toString());
    auto args = params;
    args["_watch_uuid"] = id;
    args["_watch_image_width"] = m_view->image()->width();
    args["_watch_image_height"] = m_view->image()->height();
    m_stats->record(args, result, m_names.value(id));
    m_layers->setPaintingLayer(id);
    m_tipRevision = revision;
    updateFooter();
}

void WatchWindow::effects()
{
    const bool show = !m_pure && !m_annotating && m_canvas->revision() >= m_tipRevision;
    m_dock->setShowTip(show && m_tip);
    m_canvas->setEffects(show && m_tip ? m_stats->tip() : QPointF(-1, -1), m_stats->brushSize(),
                         m_stats->brushColor(), show && m_last ? m_stats->lastArea() : QRectF(),
                         show && m_heat ? m_stats->heatMap(m_canvas->sourceSize()) : QImage());
}

void WatchWindow::captureSnapshot()
{
    if (!m_canvas->hasFrame()) return;
    m_snapshot = m_canvas->frame();
    m_snapshotButton->setText(QStringLiteral("快照对照"));
    m_snapshotButton->setToolTip(QStringLiteral("与固定快照对照"));
    if (m_source == Snapshot) compare(Snapshot);
    hint(QStringLiteral("已固定当前画面，可在「对照」中查看"));
}

void WatchWindow::compare(Source source)
{
    QImage other;
    QString label;
    switch (source) {
    case Reference: other = m_reference; label = QStringLiteral("参考原图"); break;
    case Previous:
        other = m_old.isNull() ? m_previous : m_old;
        label = m_old.isNull() ? QStringLiteral("上一画面") : QStringLiteral("旧稿");
        break;
    case Snapshot: other = m_snapshot; label = QStringLiteral("固定快照"); break;
    case Away: other = m_away; label = QStringLiteral("离开前"); break;
    case None: break;
    }
    if (source != None && other.isNull()) {
        hint(source == Reference ? QStringLiteral("将本地 PNG、JPEG 或 WebP 拖到观赏画面上作为参考")
                                 : QStringLiteral("暂无可对照的画面"));
        return;
    }
    m_source = source;
    m_canvas->setComparison(other, label, m_sideBySide);
}

void WatchWindow::setPure(bool pure)
{
    if (!m_view || m_annotating) return;
    closePopup();
    m_pure = pure;
    m_canvas->setPure(pure);
    effects();
    placeControls();
}

void WatchWindow::closePopup()
{
    if (!m_popup) return;
    auto *panel = m_popup.data();
    m_popup.clear();
    panel->hide();
    panel->deleteLater();
}

void WatchWindow::outsidePress(QWidget *target)
{
    if (m_popup && !m_popup->isAncestorOf(target) && m_popup != target &&
        target != m_summary && target != m_options && target != m_compare) closePopup();
}

void WatchWindow::showStats()
{
    const bool open = m_popup && m_popup->isVisible() && m_popup->property("watchStats").toBool();
    closePopup();
    if (open || m_stopping) return;
    m_popup = m_stats->createPopup(this);
    m_popup->setProperty("watchStats", true);
    m_popup->move(12, qMax(0, height() - footer - m_popup->height() - 8));
    m_popup->show();
    m_popup->raise();
}

void WatchWindow::showChoices(bool comparison)
{
    const bool open = m_popup && m_popup->isVisible() &&
        m_popup->property("menuKind").toInt() == (comparison ? 1 : 2);
    closePopup();
    if (open || m_stopping) return;
    // An ordinary child, not a QMenu. Native popups block foreground writes.
    auto *menu = new QWidget(this);
    m_popup = menu;
    menu->setObjectName("watchChoices");
    menu->setProperty("menuKind", comparison ? 1 : 2);
    menu->setAttribute(Qt::WA_StyledBackground);
    menu->setStyleSheet(QStringLiteral(
        "#watchChoices{background:#292a32;border:1px solid #454650;border-radius:10px}"
        "#watchChoices QPushButton{text-align:left;padding:2px 10px;border:0;border-radius:6px;"
        "background:transparent;color:#e4e4eb;font-size:13px}"
        "#watchChoices QPushButton:hover{background:#383945}"
        "#watchChoices QPushButton:disabled{color:#838390}"
        "#watchChoices QPushButton[current=true]{color:#c4bbff;background:#39384a}"));
    auto *layout = new QVBoxLayout(menu);
    layout->setContentsMargins(7, 7, 7, 7);
    layout->setSpacing(2);
    const int rowHeight = qBound(22, (height() - barHeight - 40) / 8, 34);
    auto choice = [&](const QString &text, std::function<void()> action, bool selected = false, bool enabled = true) {
        auto *b = new QPushButton((selected ? QStringLiteral("✓   ") : QStringLiteral("     ")) + text, menu);
        b->setFixedHeight(rowHeight);
        b->setFocusPolicy(Qt::NoFocus);
        b->setEnabled(enabled);
        b->setProperty("current", selected);
        b->setCursor(Qt::PointingHandCursor);
        layout->addWidget(b);
        connect(b, &QPushButton::clicked, this, [this, action] { closePopup(); action(); });
    };
    if (comparison) {
        auto select = [this](Source source) { if (m_annotating && notes) notes(); compare(source); };
        const bool hasReference = !m_reference.isNull();
        const bool hasPrevious = !m_old.isNull() || !m_previous.isNull();
        auto fixFrame = [&] {
            choice(m_snapshot.isNull() ? QStringLiteral("固定当前画面") : QStringLiteral("更新快照"),
                   [this] { captureSnapshot(); }, false, m_canvas->hasFrame());
        };
        if (hasReference)
            choice(QStringLiteral("参考原图    R"), [select] { select(Reference); }, m_source == Reference);
        else
            fixFrame();
        choice(m_old.isNull() ? QStringLiteral("上一画面    B") : QStringLiteral("旧稿    B"),
               [select] { select(Previous); }, m_source == Previous, hasPrevious);
        menu->setToolTip(QStringLiteral("拖入图片设置参考图，按住 Shift 拖入设置旧稿"));
        choice(QStringLiteral("固定快照"), [select] { select(Snapshot); }, m_source == Snapshot, !m_snapshot.isNull());
        choice(QStringLiteral("离开前的画面"), [select] { select(Away); }, m_source == Away, !m_away.isNull());
        const Source preferred = m_source != None ? m_source : hasReference ? Reference :
                                 !m_snapshot.isNull() ? Snapshot : hasPrevious ? Previous :
                                 !m_away.isNull() ? Away : None;
        auto layoutMode = [this, select, preferred](bool both) {
            m_sideBySide = both;
            select(preferred);
        };
        choice(QStringLiteral("滑动分割"), [layoutMode] { layoutMode(false); }, m_source != None && !m_sideBySide, preferred != None);
        choice(QStringLiteral("左右同步"), [layoutMode] { layoutMode(true); }, m_source != None && m_sideBySide, preferred != None);
        choice(QStringLiteral("单画布"), [this] { compare(None); }, m_source == None);
        if (hasReference) fixFrame();
        else choice(QStringLiteral("如何添加参考图"), [this] { compare(Reference); });
    } else {
        auto layoutMode = [this](bool deep) {
            m_deep = m_tip = deep;
            m_last = m_heat = m_folded = false;
            m_dock->setDeep(deep);
            compare(None);
            setPure(false);
        };
        choice(QStringLiteral("标准观赏"), [layoutMode] { layoutMode(false); }, !m_deep);
        choice(QStringLiteral("深入观察"), [layoutMode] { layoutMode(true); }, m_deep);
        choice(QStringLiteral("纯净观赏    Tab"), [this] { setPure(true); }, false, !m_annotating);
        choice(QStringLiteral("笔尖位置    P"), [this] { m_tip = !m_tip; effects(); }, m_tip);
        choice(QStringLiteral("最近落笔范围    C"), [this] { m_last = !m_last; effects(); }, m_last);
        choice(QStringLiteral("落笔热力图    H"), [this] { m_heat = !m_heat; effects(); }, m_heat);
        choice(QStringLiteral("绘画统计"), [this] { showStats(); });
    }
    menu->setFixedWidth(qMin(width() - 12, 231));
    menu->adjustSize();
    menu->move(qMax(6, (comparison ? m_compare : m_options)->geometry().right() - menu->width()), barHeight - 4);
    menu->show();
    menu->raise();
}

void WatchWindow::key(QKeyEvent *event)
{
    if (!m_view || m_stopping || m_annotating || event->isAutoRepeat()) return;
    const int key = event->key();
    if (event->type() == QEvent::KeyRelease) {
        if (key == m_peekKey) {
            m_peekKey = 0;
            m_canvas->setPeek({});
        }
        return;
    }
    if (event->modifiers() != Qt::NoModifier) return;
    if (key == Qt::Key_Escape) {
        if (m_popup && m_popup->isVisible()) closePopup();
        else if (m_pure) setPure(false);
        else if (m_source != None) compare(None);
        else if (width() <= 810) { m_folded = true; placeControls(); }
    } else if (key == Qt::Key_Tab) {
        setPure(!m_pure);
    } else if (!m_pure) {
        if (key == Qt::Key_P) m_tip = !m_tip;
        if (key == Qt::Key_C) m_last = !m_last;
        if (key == Qt::Key_H) m_heat = !m_heat;
        if (key == Qt::Key_P || key == Qt::Key_C || key == Qt::Key_H) effects();
        if (key == Qt::Key_R || key == Qt::Key_B) {
            const auto &other = key == Qt::Key_R ? m_reference : m_old.isNull() ? m_previous : m_old;
            if (other.isNull()) compare(key == Qt::Key_R ? Reference : Previous);
            else { m_peekKey = key; m_canvas->setPeek(other); }
        }
    }
}

void WatchWindow::dismiss(bool restoreFocus)
{
    parentWidget()->removeEventFilter(this);
    m_stopping = true;
    m_view.clear();
    m_frames->stop();
    hide();
    if (restoreFocus && m_focus && m_focus->isVisible() && m_focus->window() == window() && window()->isActiveWindow())
        m_focus->setFocus(Qt::OtherFocusReason);
    deleteLater();
}

void WatchWindow::setStatus(WatchState state, bool annotating, int count)
{
    m_state = state;
    if (!connected()) m_layers->setPaintingLayer({});
    m_stats->setRunning(connected());
    if (state == WatchState::Stopping && !m_stopping) {
        m_stopping = true;
        closePopup();
        m_frames->stop();
        m_stop->setEnabled(false);
        m_dock->setEnabled(false);
    }
    m_stop->setIcon(icon(connected() || m_stopping ? Glyph::Pause : Glyph::Edit));
    m_stop->setText(m_stopping ? QStringLiteral("正在停笔…") :
                    connected() ? QStringLiteral("停止并接管") : QStringLiteral("切换到 Krita"));
    m_stop->setAccessibleName(m_stop->text());
    m_stop->setToolTip(connected() ? QStringLiteral("停止并接管（Pause）") : QStringLiteral("返回 Krita 编辑工作区"));
    if (annotating != m_annotating) {
        m_annotating = annotating;
        if (annotating) {
            m_peekKey = 0;
            m_canvas->setPeek({});
            compare(None);
        }
        effects();
    }
    m_canvas->setAnnotating(annotating);
    m_note->setChecked(annotating);
    m_note->setEnabled(connected() && m_canvas->hasFrame());
    m_note->setToolTip(annotating ? QStringLiteral("取消批注（Esc）") :
        count ? QStringLiteral("查看或添加批注 · %1 条待处理").arg(count) : QStringLiteral("框选批注"));
    placeControls();
}

void WatchWindow::requestFrame()
{
    if (m_view && !m_stopping) m_frames->request(m_view, m_revision, m_layers->overrides());
}

void WatchWindow::refresh(qint64 revision)
{
    if (!m_view || !m_view->document() || !m_view->image() || m_stopping) return;
    auto *doc = m_view->document();
    if (m_path != doc->path()) {
        m_path = doc->path();
        m_reader->discover(m_path);
    }
    auto title = QFileInfo(m_path).fileName();
    if (title.isEmpty()) title = doc->documentInfo()->aboutInfo("title");
    if (title.isEmpty()) title = doc->caption();
    if (m_title != title) {
        m_title = title;
        update(0, 0, width(), barHeight);
    }
    if (m_revision == revision) return;
    m_revision = revision;
    const auto layers = layerList(m_view);
    m_names.clear();
    for (const auto &entry : layers) {
        const auto item = entry.toObject();
        m_names.insert(item["uuid"].toString(), item["name"].toString());
    }
    m_layers->setLayers(layers);
    requestFrame();
}

void WatchWindow::dragEnterEvent(QDragEnterEvent *event)
{
    if (!m_view || m_stopping || !event->mimeData()->hasUrls()) return;
    const auto urls = event->mimeData()->urls();
    if (urls.size() == 1 && urls.first().isLocalFile() && event->possibleActions().testFlag(Qt::CopyAction)) {
        event->setDropAction(Qt::CopyAction);
        event->accept();
    }
}

void WatchWindow::dropEvent(QDropEvent *event)
{
    if (!m_view || m_stopping) return;
    const auto urls = event->mimeData()->urls();
    if (urls.size() != 1 || !urls.first().isLocalFile()) return;
    event->setDropAction(Qt::CopyAction);
    event->accept();
    const bool old = event->modifiers().testFlag(Qt::ShiftModifier);
    (old ? m_oldReader : m_reader)->load(urls.first().toLocalFile());
    hint(old ? QStringLiteral("正在读取旧稿…") : QStringLiteral("正在读取参考图…"));
}

bool WatchWindow::eventFilter(QObject *watched, QEvent *event)
{
    if (watched == parentWidget()) {
        if (event->type() == QEvent::Resize) setGeometry(parentWidget()->rect());
        if (event->type() == QEvent::LayoutRequest || event->type() == QEvent::WindowActivate)
            raise();
        if (event->type() == QEvent::WindowDeactivate) {
            if (m_source != Away && m_canvas->hasFrame()) m_away = m_canvas->frame();
            m_peekKey = 0;
            m_canvas->setPeek({});
            closePopup();
        }
    } else if (watched == m_grip) {
        if (event->type() == QEvent::MouseButtonDblClick) {
            m_width = 0;
            placeControls();
            return true;
        }
        if (event->type() == QEvent::MouseButtonPress) {
            m_dragStart = static_cast<QMouseEvent *>(event)->globalPosition().toPoint().x();
            m_dragWidth = m_dock->width();
            return true;
        }
        if (event->type() == QEvent::MouseMove) {
            auto *e = static_cast<QMouseEvent *>(event);
            if (e->buttons() & Qt::LeftButton) {
                m_width = qBound(265, m_dragWidth + m_dragStart - e->globalPosition().toPoint().x(), 540);
                placeControls();
            }
            return true;
        }
    }
    return QWidget::eventFilter(watched, event);
}

void WatchWindow::resizeEvent(QResizeEvent *event)
{
    if (event->oldSize().isValid() && (event->oldSize().width() <= 810) != (width() <= 810))
        m_folded = width() <= 810;
    closePopup();
    placeControls();
}

void WatchWindow::placeControls()
{
    const bool tools = m_view && !m_pure;
    const int side = qMin(qMax(0, width() - 30), m_width ? qMin(m_width, qMax(265, width() * 46 / 100))
                                                          : qBound(290, qRound(width() * .234), 365));
    const int body = qMax(0, height() - barHeight - footer);
    m_stop->setGeometry(width() - 128, m_pure ? 18 : 11, 112, 34);
    m_note->setGeometry(width() - 172, 12, 32, 32);
    m_note->setVisible(tools && connected());
    m_expand->setGeometry(width() - 212, 12, 32, 32);
    m_expand->setVisible(tools);
    const int item = width() >= 880 ? 78 : 36;
    int right = width() - 218;
    for (auto *b : {m_options, m_compare}) {
        b->setGeometry(right - item, 12, item, 32);
        b->setToolButtonStyle(item < 40 ? Qt::ToolButtonIconOnly : Qt::ToolButtonTextBesideIcon);
        b->setVisible(tools && right - item > 95);
        right -= item + 4;
    }
    if (m_pure) m_canvas->setGeometry(rect());
    else m_canvas->setGeometry(0, barHeight, width() - (m_folded || width() <= 810 ? 0 : side), body);
    m_canvas->setVisible(bool(m_view));
    m_dock->setGeometry(width() - side, barHeight, side, body);
    m_dock->setVisible(tools && !m_folded);
    m_dock->setSuspended(!tools || m_stopping);
    m_grip->setGeometry(width() - side - 4, barHeight, 8, body);
    m_grip->setVisible(tools && !m_folded && width() > 810);
    m_summary->setGeometry(10, height() - footer + 3, 244, 30);
    m_summary->setVisible(tools);
    m_size->setGeometry(266, height() - footer, 160, footer);
    m_size->setVisible(tools && width() > 570);
    m_snapshotButton->setGeometry(width() - 130, height() - footer + 3, 115, 30);
    m_snapshotButton->setVisible(tools && width() >= 400);
    m_stop->raise();
    update();
}

void WatchWindow::paintEvent(QPaintEvent *)
{
    QPainter p(this);
    p.fillRect(rect(), QColor("#222328"));
    if (m_pure) return;
    p.fillRect(0, barHeight - 1, width(), 1, QColor("#34353d"));
    p.fillRect(0, height() - footer, width(), 1, QColor("#34353d"));
    p.setRenderHint(QPainter::Antialiasing);
    QFont font = this->font();
    const bool brand = width() >= 605 || !m_view;
    if (brand) {
        p.save();
        p.translate(18, 14);
        p.scale(.84, .84);
        QPainterPath a;
        a.moveTo(1, 30);
        a.cubicTo(6, 24, 13, 12, 17, 4);
        a.cubicTo(19, 0, 25, 1, 25, 6);
        a.cubicTo(25, 14, 28, 23, 34, 30);
        a.cubicTo(25, 29, 22, 23, 20, 10);
        a.cubicTo(14, 20, 10, 28, 1, 30);
        a.moveTo(7, 31);
        a.quadTo(15, 16, 34, 21);
        a.quadTo(25, 21, 7, 31);
        a.setFillRule(Qt::WindingFill);
        p.fillPath(a, QColor("#b8afff"));
        p.restore();
        font.setPixelSize(19);
        font.setWeight(QFont::DemiBold);
        p.setFont(font);
        p.setPen(QColor("#f2f2f6"));
        p.drawText(QRect(54, 0, 85, barHeight), Qt::AlignVCenter, QStringLiteral("ArtLab"));
        p.fillRect(136, 19, 1, 18, QColor("#42434b"));
    }
    font.setPixelSize(13);
    font.setWeight(QFont::Medium);
    p.setFont(font);
    const int dot = brand ? 159 : 16;
    p.setPen(Qt::NoPen);
    QString status;
    QColor color;
    switch (m_state) {
    case WatchState::Waiting: color = QColor("#90909c"); status = QStringLiteral("等待连接"); break;
    case WatchState::Local: color = QColor("#b6adff"); status = QStringLiteral("本地观赏"); break;
    case WatchState::Connected: color = QColor("#65b7fc"); status = QStringLiteral("AI 已连接"); break;
    case WatchState::Painting: color = QColor("#66d5b1"); status = QStringLiteral("AI 创作中"); break;
    case WatchState::Stopping: color = QColor("#e6a254"); status = QStringLiteral("正在停笔…"); break;
    case WatchState::Finished: color = QColor("#b6adff"); status = QStringLiteral("绘画已结束"); break;
    }
    p.setBrush(QColor(color.red(), color.green(), color.blue(), 30));
    p.drawEllipse(QPoint(dot, 28), 8, 8);
    p.setBrush(color);
    p.drawEllipse(QPointF(dot, 28), 3.5, 3.5);
    p.setPen(QColor("#d4d4de"));
    p.drawText(QRect(dot + 12, 0, 90, barHeight), Qt::AlignVCenter, status);
    if (!m_view) {
        p.fillRect(0, barHeight, width(), height() - barHeight, QColor("#16171b"));
        font.setPixelSize(35);
        font.setWeight(QFont::DemiBold);
        p.setFont(font);
        p.setPen(QColor("#b8afff"));
        p.drawText(rect().translated(0, -19), Qt::AlignCenter, QStringLiteral("ArtLab"));
        font.setPixelSize(15);
        font.setWeight(QFont::Normal);
        p.setFont(font);
        p.setPen(QColor("#a6a7b4"));
        p.drawText(rect().translated(0, 28), Qt::AlignCenter, QStringLiteral("等待连接，画布接入后将在这里显示"));
    } else if (width() > 816) {
        const int inset = width() >= 880 ? 385 : 308;
        const QRect title(inset, 0, width() - 2 * inset, barHeight);
        font.setPixelSize(14);
        p.setFont(font);
        p.drawText(title, Qt::AlignCenter, p.fontMetrics().elidedText(m_title, Qt::ElideMiddle, title.width()));
    }
}
}
