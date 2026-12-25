// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentViewing.h"
#include "KisAgentWatch.h"
#include "KisDocument.h"
#include "KisMainWindow.h"
#include "KisView.h"
#include "kis_canvas2.h"
#include "kis_canvas_controller.h"
#include "kis_coordinates_converter.h"
#include "kis_image.h"
#include <QApplication>
#include <QKeyEvent>
#include <QLineEdit>
#include <QMouseEvent>
#include <QJsonObject>
#include <QPainter>
#include <QTimer>
#include <QUuid>
#include <QWheelEvent>

namespace KisAgent {
// A child widget, never a node, selection or paint device. Image coordinates
// remain stable across changes to the zoom, pan, rotation and mirror state.
class NoteOverlay final : public QWidget
{
public:
    NoteOverlay(KisView *v, WatchCanvas *canvas)
        : QWidget(canvas ? static_cast<QWidget *>(canvas) : v->canvasBase()->canvasWidget()),
          view(v), spectator(canvas)
    {
        setAttribute(Qt::WA_TransparentForMouseEvents);
        setAttribute(Qt::WA_NoSystemBackground);
        setGeometry(parentWidget()->rect());
        auto *timer = new QTimer(this);
        connect(timer, &QTimer::timeout, this, [this] {
            if (!valid()) return;
            const auto next = mapping();
            if (next != transform || geometry() != parentWidget()->rect()) {
                setGeometry(parentWidget()->rect());
                transform = next;
                update();
            }
        });
        timer->start(40);
    }

    bool valid() const
    {
        return view && (spectator || (view->canvasBase() && view->canvasBase()->canvasWidget() == parentWidget()));
    }

    QTransform mapping() const
    {
        return spectator ? spectator->imageToWidget() :
                           view->canvasBase()->coordinatesConverter()->imageToWidgetTransform();
    }

    void paintEvent(QPaintEvent *) override
    {
        if (!valid()) return;
        transform = mapping();
        QPainter painter(this);
        auto box = [&](QRect rect, QColor color) {
            painter.setPen(QPen(color, 2));
            painter.setBrush(QColor(color.red(), color.green(), color.blue(), 30));
            painter.drawPolygon(transform.map(QPolygonF(QRectF(rect))));
        };
        for (const auto &note : notes) {
            const auto r = note.toObject()["crop_rect"].toObject();
            box({r["x"].toInt(), r["y"].toInt(), r["width"].toInt(), r["height"].toInt()}, QColor("#ffb951"));
        }
        if (!draft.isEmpty()) box(draft, QColor("#2dd4bf"));
    }

    QPointer<KisView> view;
    QPointer<WatchCanvas> spectator;
    QJsonArray notes;
    QTransform transform;
    QPoint anchor;
    QRect draft;
    bool dragging = false;
};

void ViewingInput::setWatch(WatchWindow *watch)
{
    reset();
    m_watch = watch;
}

void ViewingInput::cancelDraft()
{
    if (m_editor) {
        m_editor->hide();
        m_editor->deleteLater();
        m_editor.clear();
    }
    if (m_overlay) {
        m_overlay->draft = {};
        m_overlay->dragging = false;
        m_overlay->update();
    }
}

void ViewingInput::reset()
{
    m_drag.clear();
    m_space = false;
    cancelDraft();
    if (m_overlay) {
        m_overlay->hide();
        m_overlay->deleteLater();
        m_overlay.clear();
    }
}

void ViewingInput::clearNotes()
{
    reset();
    m_notes = {};
}

bool ViewingInput::annotating() const { return m_overlay; }

void ViewingInput::toggleNotes(KisView *view)
{
    if (m_overlay) { reset(); return; }
    if (!view || !view->canvasBase() || !view->canvasBase()->canvasWidget()) return;
    m_overlay = new NoteOverlay(view, m_watch ? m_watch->canvas() : nullptr);
    m_overlay->notes = m_notes;
    m_overlay->show();
}

bool ViewingInput::acknowledge(const QString &id)
{
    for (qsizetype i = 0; i < m_notes.size(); ++i) {
        if (m_notes.at(i).toObject()["note_id"] == id) {
            m_notes.removeAt(i);
            if (m_overlay) {
                m_overlay->notes = m_notes;
                m_overlay->update();
            }
            return true;
        }
    }
    return false;
}

void ViewingInput::finishBox(qint64 revision)
{
    m_overlay->dragging = false;
    if (m_overlay->draft.isEmpty()) return;
    m_revision = revision;
    auto *canvas = m_overlay->parentWidget();
    const auto pos = m_overlay->mapping().mapRect(m_overlay->draft).bottomLeft();
    m_editor = new QLineEdit(canvas);
    if (m_watch) m_editor->setStyleSheet("QLineEdit {color:#f2f2f6;background:#222328;"
                                        "border:1px solid #b8afff;border-radius:5px;padding:5px}");
    m_editor->setMaxLength(400);
    m_editor->setContextMenuPolicy(Qt::PreventContextMenu);
    m_editor->setPlaceholderText(QStringLiteral("写下修改意见，回车提交，Esc 取消"));
    m_editor->resize(qMin(360, canvas->width()), m_editor->sizeHint().height());
    m_editor->move(qBound(0, pos.x(), qMax(0, canvas->width() - m_editor->width())),
                   qBound(0, pos.y() + 6, qMax(0, canvas->height() - m_editor->height())));
    m_editor->show();
    m_editor->setFocus(Qt::OtherFocusReason);
}

// Do not let a key already down in the viewer (e.g. Delete) become an
// editing shortcut after handoff. A fresh press belongs to the artist.
bool ViewingInput::consumeKeyTail(QObject *receiver, QEvent *event)
{
    if (m_held.isEmpty()) return false;
    const auto type = event->type();
    if (!m_keyWindow || type == QEvent::ApplicationDeactivate ||
        (type == QEvent::WindowDeactivate && receiver == m_keyWindow)) {
        m_held.clear();
        return false;
    }
    if (type != QEvent::ShortcutOverride && type != QEvent::KeyPress && type != QEvent::KeyRelease) return false;
    auto *widget = qobject_cast<QWidget *>(receiver);
    if (!widget || widget->window() != m_keyWindow) return false;
    auto *key = static_cast<QKeyEvent *>(event);
    if (!m_held.contains(key->key())) return false;
    if (!key->isAutoRepeat() && type != QEvent::ShortcutOverride) m_held.remove(key->key());
    if (m_watch || (type == QEvent::KeyPress && !key->isAutoRepeat())) return false;
    event->accept();
    return true;
}

ViewingInput::Decision ViewingInput::filter(QObject *receiver, QEvent *event, KisDocument *document, qint64 revision)
{
    const auto type = event->type();
    switch (type) {
    case QEvent::ApplicationDeactivate:
    case QEvent::WindowDeactivate:
        m_drag.clear();
        m_space = false;
        if (m_overlay && m_overlay->dragging) cancelDraft();
        return Pass;
    case QEvent::ShortcutOverride:
    case QEvent::Shortcut:
    case QEvent::KeyPress:
    case QEvent::KeyRelease:
    case QEvent::InputMethod:
    case QEvent::MouseButtonPress:
    case QEvent::MouseButtonDblClick:
    case QEvent::MouseButtonRelease:
    case QEvent::MouseMove:
    case QEvent::TabletPress:
    case QEvent::TabletMove:
    case QEvent::TabletRelease:
    case QEvent::Wheel:
    case QEvent::ContextMenu:
    case QEvent::TouchBegin:
    case QEvent::TouchUpdate:
    case QEvent::TouchEnd:
    case QEvent::NativeGesture:
    case QEvent::Gesture:
    case QEvent::DragEnter:
    case QEvent::DragMove:
    case QEvent::Drop:
        break;
    default:
        return Pass;
    }

    // Let Qt dispatch native window events to the actual widget first. Other
    // documents, dialog boxes and the artist's stop button remain interactive.
    auto *widget = qobject_cast<QWidget *>(receiver);
    if (type == QEvent::Shortcut) {
        if (receiver->property("artlab_stop").toBool()) return Pass;
        widget = QApplication::activeWindow();
    }
    if (!widget || widget->property("artlab_notes").toBool()) return Pass;
    if (widget->property("artlab_stop").toBool()) {
        if (m_watch && document && m_watch->isAncestorOf(widget) && (type == QEvent::TabletPress || type == QEvent::TouchBegin)) {
            event->accept();
            return Stop;
        }
        return Pass;
    }
    auto *window = qobject_cast<KisMainWindow *>(widget);
    if (!window) {
        if (widget->window()->isModal()) return Pass;
        for (auto *p = widget->parentWidget(); p && !window; p = p->parentWidget())
            window = qobject_cast<KisMainWindow *>(p);
    }
    auto *view = window ? window->activeView() : nullptr;
    const bool desktop = m_watch && window && m_watch->parentWidget() == window;
    if (!desktop && (!document || !view || view->document() != document)) return Pass;
    if (desktop && type == QEvent::MouseButtonPress) m_watch->outsidePress(widget);
    if (desktop && widget == m_watch &&
        (type == QEvent::DragEnter || type == QEvent::DragMove || type == QEvent::Drop)) return Pass;

    event->accept();
    if ((m_watch || (m_overlay && m_overlay->view == view)) && type == QEvent::ShortcutOverride) return Block;
    if (type == QEvent::KeyPress || type == QEvent::KeyRelease) {
        const auto *key = static_cast<QKeyEvent *>(event);
        if (m_watch && type == QEvent::KeyPress && widget->window() == m_watch->window()) {
            m_keyWindow = widget->window();
            m_held.insert(key->key());
        }
        if (key->key() == Qt::Key_Pause && type == QEvent::KeyPress && !key->isAutoRepeat()) return Stop;
        if (m_overlay && m_overlay->view == view && type == QEvent::KeyPress) {
            if (key->key() == Qt::Key_Escape) {
                reset();
                return NotesChanged;
            }
            if (widget == m_editor && (key->key() == Qt::Key_Return || key->key() == Qt::Key_Enter)) {
                const auto text = m_editor->text().trimmed();
                if (text.isEmpty() || key->isAutoRepeat()) return Block;
                const auto r = m_overlay->draft;
                m_notes.append(QJsonObject{{"note_id", QUuid::createUuid().toString(QUuid::Id128)},
                    {"text", text}, {"frame_revision", m_revision},
                    {"crop_rect", QJsonObject{{"x", r.x()}, {"y", r.y()}, {"width", r.width()}, {"height", r.height()}}}});
                reset();
                return NotesChanged;
            }
        }
        if (widget == m_editor) return Pass;
        if (desktop && !m_overlay) m_watch->key(static_cast<QKeyEvent *>(event));
        if (key->key() == Qt::Key_Space && !key->isAutoRepeat()) m_space = type == QEvent::KeyPress;
    }
    if (widget == m_editor && type != QEvent::Shortcut) return Pass;
    // Dispatch pan and zoom ourselves. Artist-defined key/button shortcuts
    // could otherwise invoke a tool that edits the image.
    auto *canvas = m_watch ? static_cast<QWidget *>(m_watch->canvas()) :
        view->canvasBase() ? view->canvasBase()->canvasWidget() : nullptr;
    if (type == QEvent::MouseButtonRelease) m_drag.clear();
    if (m_overlay && m_overlay->dragging && type == QEvent::MouseButtonRelease &&
        (view != m_overlay->view || widget != canvas)) cancelDraft();
    if (m_watch) {
        // Never forward input to the bound view or to shortcuts behind the spectator.
        if (m_overlay && m_overlay->dragging && type == QEvent::Wheel) return Block;
        if (widget != m_watch && !m_watch->isAncestorOf(widget)) return Block;
        if (type != QEvent::MouseButtonPress && type != QEvent::MouseMove &&
            type != QEvent::MouseButtonRelease && type != QEvent::MouseButtonDblClick &&
            type != QEvent::Wheel) return Block;
        if (widget != canvas) return Pass;
        revision = m_watch->canvas()->revision();
    }
    if (!view || !canvas || !view->canvasController() || (canvas != widget && !canvas->isAncestorOf(widget))) return Block;
    if (m_overlay && view == m_overlay->view && canvas == m_overlay->parentWidget() &&
        (type == QEvent::MouseButtonPress || type == QEvent::MouseMove || type == QEvent::MouseButtonRelease)) {
        const auto *mouse = static_cast<QMouseEvent *>(event);
        const auto point = canvas->mapFromGlobal(mouse->globalPosition()).toPoint();
        if (type == QEvent::MouseButtonPress && mouse->button() == Qt::LeftButton && !m_space && !m_drag) {
            if (m_editor) { m_editor->setFocus(); return Block; }
            if (m_notes.size() >= 32) return Block;
            m_overlay->dragging = true;
            m_overlay->anchor = point;
        }
        if (m_overlay->dragging) {
            if (type == QEvent::MouseMove && !(mouse->buttons() & Qt::LeftButton)) {
                cancelDraft();
                return Block;
            }
            const auto box = QRect(m_overlay->anchor, point).normalized().intersected(canvas->rect());
            const auto inv = m_overlay->mapping().inverted();
            m_overlay->draft = inv.mapRect(QRectF(box)).toAlignedRect().intersected(view->image()->bounds());
            m_overlay->update();
            if (type == QEvent::MouseButtonRelease && mouse->button() == Qt::LeftButton) finishBox(revision);
            return Block;
        }
    }
    if (m_watch) return Pass;
    if (type == QEvent::Wheel) {
        const int dy = static_cast<QWheelEvent *>(event)->angleDelta().y();
        if (dy > 0) view->canvasController()->zoomIn();
        if (dy < 0) view->canvasController()->zoomOut();
    } else if (type == QEvent::MouseButtonPress) {
        const auto *mouse = static_cast<QMouseEvent *>(event);
        if (mouse->button() == Qt::MiddleButton || (m_space && mouse->button() == Qt::LeftButton)) {
            m_drag = view;
            m_position = mouse->globalPosition().toPoint();
        }
    } else if (type == QEvent::MouseMove && m_drag == view) {
        const auto *mouse = static_cast<QMouseEvent *>(event);
        if (!mouse->buttons()) {
            m_drag.clear();
        } else {
            const QPoint next = mouse->globalPosition().toPoint();
            view->canvasController()->pan(m_position - next);
            m_position = next;
        }
    }
    return Block;
}
}
