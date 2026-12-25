// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentWorkspace.h"
#include "KisAgentCapabilities.h"
#include "KisAgentValidation.h"
#include "KisAgentForegroundHistory.h"
#include "KisAgentForegroundProjects.h"
#include "KisAgentTileHistory.h"
#include "engine/KisAgentTileChanges.h"
#include "KisAgentViewing.h"
#include "KisAgentWatch.h"
#include "KisDocument.h"
#include "KisPart.h"
#include "KisView.h"
#include "KoDocumentInfo.h"
#include "kis_annotation.h"
#include "kis_image.h"
#include <QApplication>
#include <QDir>
#include <QFile>
#include <QHBoxLayout>
#include <QLabel>
#include <QMdiArea>
#include <QMdiSubWindow>
#include <QMenuBar>
#include <QShortcut>
#include <QScopeGuard>
#include <QScopedValueRollback>
#include <QTemporaryDir>
#include <QTimer>
#include <QToolButton>
#include <optional>

namespace KisAgent {
namespace {
// QMenuBar uses the current size hint to place its right corner widget even
// if it has a fixed width. Keep the placement independent of hidden controls.
class StatusPanel final : public QWidget
{
public:
    using QWidget::QWidget;
    QSize sizeHint() const override { return reserved.isValid() ? reserved : QWidget::sizeHint(); }
    QSize reserved;
};

QString freshId()
{
    return QUuid::createUuid().toString(QUuid::Id128);
}

QString viewId(KisView *view)
{
    // Names and file paths can be empty, duplicated or reused.
    constexpr auto property = "artlab_view_id";
    if (!view->property(property).isValid()) view->setProperty(property, freshId());
    return view->property(property).toString();
}

void requireReady(KisView *view)
{
    require(view && view->document() && view->image() && view->currentNode(), -32003, "No ready canvas");
    require(!view->image()->annotation("krita_agent_true_pixel"), -32003, "Foreground requires a paint document");
    require(!view->document()->isSaving() && view->image()->isIdle(), -32004, "Canvas is busy");
}

void requireUnblocked()
{
    require(!QApplication::activeModalWidget() && !QApplication::activePopupWidget(), -32004,
            "A dialog or menu is open");
}
}

// One interactive process owns its windows. The drawing client only borrows
// a specific view, and never owns the process, document or desktop input.
class Foreground final : public QObject
{
public:
    explicit Foreground(Workspace *workspace)
        : QObject(workspace), w(*workspace)
    {
        w.m_foreground = true;
        w.m_runId = freshId();
        m_artistCheck.setInterval(500);
        connect(&m_artistCheck, &QTimer::timeout, this, &Foreground::captureArtist);
    }

    bool start()
    {
        // No offscreen observer cache, quit callback, or global input override.
        auto *transport = new Transport(this, [] {}, [](const QJsonObject &, bool) { return std::nullopt; });
        w.m_transport = transport;
        transport->moveToThread(&w.m_thread);
        connect(&w.m_thread, &QThread::finished, transport, &QObject::deleteLater);
        w.m_thread.start();
        bool listening = false;
        QMetaObject::invokeMethod(transport, [&] {
            listening = transport->listen("pipe://artlab-foreground-" + w.m_runId);
        }, Qt::BlockingQueuedConnection);
        if (!listening) return false;

        auto *part = KisPart::instance();
        qApp->installEventFilter(this);
        connect(part, &KisPart::sigViewRemoved, this, [this](KisView *view) {
            if (view == m_view) invalidate();
            if (m_watch && m_watch->view() == view) closeWatch();
        });
        connect(part, &KisPart::sigMainWindowCreated, this, [this] { installControls(); }, Qt::QueuedConnection);
        installControls();
        if (auto *window = part->currentMainwindow())
            showWatch(window, window->activeView());
        return true;
    }

protected:
    bool eventFilter(QObject *receiver, QEvent *event) override
    {
        // A tablet press consumed by the spectator may have no mouse event.
        if (event->type() == QEvent::TabletPress) m_stylusDown = true;
        if (event->type() == QEvent::TabletRelease || event->type() == QEvent::TabletLeaveProximity ||
            (event->type() == QEvent::ApplicationStateChange && qApp->applicationState() != Qt::ApplicationActive))
            m_stylusDown = false;
        if (m_viewing.consumeKeyTail(receiver, event)) return true;
        if (m_watch || (m_document && (m_applying || ((!m_binding.isEmpty() || m_paused) && !m_ready)))) {
            const auto result = m_viewing.filter(receiver, event, m_document, w.m_frameRevision);
            if (result == ViewingInput::Stop) pause();
            if (result == ViewingInput::NotesChanged) updateControls();
            if (result != ViewingInput::Pass) return true;
        }
        return false;
    }

    bool event(QEvent *event) override
    {
        if (event->type() != requestType()) return QObject::event(event);
        const auto *input = static_cast<RequestEvent *>(event);
        Workspace::PendingRequest pending {input->connection, input->request};
        if (input->request["method"] == "foreground.control" &&
            input->request["params"].toObject()["action"] == "pause") {
            process(pending);
        } else {
            w.m_requestQueue.enqueue(pending);
            if (!w.m_processingRequest) {
                w.m_processingRequest = true;
                QTimer::singleShot(0, this, &Foreground::nextRequest);
            }
        }
        return true;
    }

private:
    struct Controls {
        QPointer<KisMainWindow> window;
        QPointer<QLabel> label;
        QToolButton *watch;
        QToolButton *notes;
        QToolButton *pause;
        QToolButton *end;
        QShortcut *shortcut;
    };
    Workspace &w;
    QList<Controls> m_controls;
    QPointer<KisView> m_view;
    QPointer<KisDocument> m_document;
    QString m_binding;
    QString m_owner;
    QString m_connectionId;
    bool m_paused = false;
    bool m_painted = false;
    bool m_applying = false;
    bool m_selecting = false;
    bool m_ready = false;
    ViewingInput m_viewing;
    QPointer<WatchWindow> m_watch;
    ForegroundHistory m_history;
    QTimer m_artistCheck;
    quint64 m_captured = 0;
    QJsonArray m_takeoverLayers;
    bool m_stylusDown = false;
    int m_refreshChecks = 0;

    bool pointerDown() const
    {
        return m_stylusDown || QApplication::mouseButtons() != Qt::NoButton;
    }

    void installControls()
    {
        m_controls.removeIf([](const Controls &c) { return !c.window; });
        for (const auto &window : KisPart::instance()->mainWindows()) {
            if (!window || window->property("artlab_controls").toBool()) continue;
            window->setProperty("artlab_controls", true);
            auto *bar = window->menuBar();
            auto *panel = new StatusPanel(bar);
            auto *layout = new QHBoxLayout(panel);
            layout->setContentsMargins(6, 0, 6, 0);
            layout->setSpacing(6);
            auto *label = new QLabel(panel);
            auto *watch = new QToolButton(panel);
            watch->setText(QStringLiteral("观赏"));
            watch->setToolTip(QStringLiteral("进入 ArtLab 观赏桌面"));
            connect(watch, &QToolButton::clicked, this, [this, window] {
                if (!m_binding.isEmpty() || m_paused || m_applying || m_watch) return;
                showWatch(window, window->activeView());
            });
            auto *notes = new QToolButton(panel);
            notes->setCheckable(true);
            notes->setProperty("artlab_notes", true);
            notes->setStyleSheet(QStringLiteral("QToolButton {color:#fff; background:#176D70; border:0; "
                                                "border-radius:3px; padding:2px 8px} "
                                                "QToolButton:checked {background:#118F88}"));
            connect(notes, &QToolButton::clicked, this, [this, window] {
                if (window == w.m_main && !m_binding.isEmpty() && m_painted && !m_paused &&
                    m_view && window->activeView() == m_view)
                    m_viewing.toggleNotes(m_view);
                updateControls();
            });
            auto *pause = new QToolButton(panel);
            pause->setText(QStringLiteral("停止并接管"));
            pause->setStyleSheet(QStringLiteral("QToolButton {color:#fff; background:#A13930; border:0; "
                                                "border-radius:3px; padding:2px 9px} "
                                                "QToolButton:hover {background:#BF483A}"));
            pause->setToolTip(QStringLiteral("停止后续操作，待当前一步完成后接管画布（Pause）"));
            pause->setProperty("artlab_stop", true);
            auto *end = new QToolButton(panel);
            end->setText(QStringLiteral("结束"));
            end->setToolTip(QStringLiteral("断开连接并保留文档。交还给 AI 续画时可直接在对话中说“继续画”。"));
            for (auto *button : {watch, notes, pause, end}) {
                button->setFocusPolicy(Qt::NoFocus);
                button->setAutoRaise(true);
            }
            layout->addWidget(label);
            layout->addWidget(watch);
            watch->hide();
            layout->addWidget(notes);
            layout->addWidget(pause);
            layout->addWidget(end);
            // The menu bar positions its corner on layout, not on every
            // child text change. Reserve the longest state so Stop stays on screen.
            label->setText(QStringLiteral("AI 已暂停 · 可接管"));
            notes->setText(QStringLiteral("取消批注"));
            notes->setFixedWidth(qMax(notes->sizeHint().width(),
                                      notes->fontMetrics().horizontalAdvance(QStringLiteral("批注 · 32")) + 20));
            end->hide();
            layout->setAlignment(Qt::AlignRight | Qt::AlignVCenter);
            panel->reserved = panel->sizeHint();
            panel->setFixedSize(panel->reserved);
            bar->setCornerWidget(panel);
            panel->show();
            auto *shortcut = new QShortcut(QKeySequence(Qt::Key_Pause), window);
            shortcut->setProperty("artlab_stop", true);
            shortcut->setAutoRepeat(false);
            connect(shortcut, &QShortcut::activated, this, &Foreground::pause);
            connect(pause, &QToolButton::pressed, this, &Foreground::pause);
            connect(end, &QToolButton::clicked, this, [this] {
                m_paused = false;
                invalidate();
            });
            m_controls.append({window, label, watch, notes, pause, end, shortcut});
            connect(window, &KisMainWindow::activeViewChanged, this, [this, window] {
                if (!m_selecting && !m_view && m_watch && window == m_watch->parentWidget() &&
                    window->activeView() != m_watch->view()) {
                    // Switching documents must also replace the reference and all snapshots.
                    closeWatch(false);
                    if (!m_paused) showWatch(window, window->activeView());
                }
                if (window != w.m_main || !m_view || window->activeView() == m_view) return;
                if (m_paused) {
                    // Browsing other tabs during takeover revokes even read access.
                    // Keep the paused document and archive for an explicit handback
                    // once its view is active again. Never follow the new tab.
                    m_binding.clear();
                    m_connectionId = m_ready ? freshId() : QString();
                    w.m_references.clear();
                    w.m_focus.clear();
                    updateControls();
                } else {
                    invalidate();
                }
            });
            connect(window, &QObject::destroyed, this, [this] {
                if (!w.m_main && (m_view || !m_binding.isEmpty())) invalidate();
            });
        }
        updateControls();
    }

    void closeWatch(bool restoreFocus = true)
    {
        if (!m_watch) return;
        m_viewing.setWatch(nullptr);
        m_watch->dismiss(restoreFocus);
        m_watch.clear();
    }

    void showWatch(KisMainWindow *window, KisView *view)
    {
        closeWatch(false);
        m_watch = new WatchWindow(window, view);
        m_viewing.setWatch(m_watch);
        m_watch->edit = [this] {
            if (m_binding.isEmpty() && !m_paused && !m_applying) closeWatch();
        };
        m_watch->pause = [this] { pause(); };
        m_watch->notes = [this] {
            if (!m_paused && m_watch && m_view && w.m_main && w.m_main->activeView() == m_view)
                m_viewing.toggleNotes(m_view);
            updateControls();
        };
        m_watch->busy = [this] { return m_applying || m_paused; };
        m_watch->refresh(w.m_frameRevision);
    }

    void updateControls()
    {
        if (m_view && m_document && !m_binding.isEmpty() && !m_paused &&
            w.m_main && w.m_main->activeView() == m_view) {
            if (!m_watch || m_watch->view() != m_view) showWatch(w.m_main, m_view);
            m_watch->setStatus(m_painted ? WatchState::Painting : WatchState::Connected,
                               m_viewing.annotating(), m_viewing.notes().size());
        } else if (m_watch && m_paused) {
            if (m_ready || !m_view || m_binding.isEmpty()) closeWatch();
            else m_watch->setStatus(WatchState::Stopping);
        }
        for (auto &c : m_controls) {
            if (!c.window || !c.label) continue;
            const bool bound = !m_binding.isEmpty() && c.window == w.m_main;
            const bool editing = bound && m_viewing.annotating();
            const auto count = bound ? m_viewing.notes().size() : 0;
            c.watch->setVisible(m_binding.isEmpty() && !m_paused);
            c.notes->setVisible(bound && m_painted && !m_paused);
            c.notes->setChecked(editing);
            c.notes->setText(editing ? QStringLiteral("取消批注") :
                             count ? QStringLiteral("批注 · %1").arg(count) : QStringLiteral("批注"));
            c.notes->setToolTip(count >= 32 ? QStringLiteral("已有 32 条待处理批注，请先处理") :
                QStringLiteral("鼠标左键框选画面，输入意见后按回车。橙框为待处理区域。断开后批注清空。"));
            c.label->setText(m_paused ? (m_ready ? QStringLiteral("AI 已暂停 · 可接管") : QStringLiteral("正在停笔…")) :
                             bound ? (m_painted ? QStringLiteral("AI 创作中 · 仅观看") : QStringLiteral("AI 已连接")) :
                             QStringLiteral("ArtLab · 待命"));
            c.pause->setVisible(bound && !m_paused);
            c.shortcut->setEnabled(bound && !m_paused);
            c.end->setVisible((bound && !m_painted && !m_paused) || (m_paused && m_ready));
        }
    }

    void captureArtist()
    {
        // Never interpret incoming pen samples or interrupt the artist. Only
        // read a stable state after an external change to the native stack.
        if (m_applying || (!m_ready && m_binding.isEmpty()) || !m_view || !m_document ||
            m_view->document() != m_document || (!m_ready && m_painted && m_captured == m_history.changeSerial()) ||
            !m_document->image() || !m_document->image()->isIdle()) return;
        const auto stream = w.m_histories.value(m_document);
        if (!stream) return;
        // Layer visibility and active-node changes may not push an undo command.
        const auto layers = layerList(m_view);
        if (m_captured == m_history.changeSerial() && layers == m_takeoverLayers) return;
        auto image = m_document->image();
        if (image->locked() || !image->tryBarrierLock()) return;
        const auto unlock = qScopeGuard([&] { image->unlock(); });
        m_captured = m_history.changeSerial();
        m_takeoverLayers = layers;
        stream->capture(m_view, "artist.edit", {}, {}, nullptr, 0);
        ++w.m_frameRevision;
    }

    void invalidate(bool finished = false)
    {
        if (finished && m_watch && m_view && m_watch->view() == m_view)
            m_watch->setStatus(WatchState::Finished);
        else closeWatch();
        m_artistCheck.stop();
        captureArtist();
        m_takeoverLayers = {};
        if (const auto stream = w.m_histories.take(m_document)) stream->finish();
        w.m_references.clear();
        w.m_focus.clear();
        m_history.reset();
        m_viewing.clearNotes();
        m_binding.clear();
        m_owner.clear();
        m_connectionId.clear();
        m_view.clear();
        // Losing a view revokes its binding immediately. If stop is still
        // draining an edit, keep protecting other views of the same document.
        if (!m_paused || m_ready) m_document.clear();
        m_painted = false;
        if (!m_paused) m_ready = false;
        // Pause survives tab changes, client loss and every remote request.
        updateControls();
    }

    void pause()
    {
        if (m_binding.isEmpty() || m_paused) return;
        m_paused = true;
        m_connectionId.clear();
        m_viewing.reset();
        updateControls();
        finishTakeover();
    }

    void finishTakeover()
    {
        if (!m_paused || m_ready) return;
        if (m_applying || (m_watch && pointerDown() && w.m_main && w.m_main->isActiveWindow()) ||
            (m_document && m_document->image() && !m_document->image()->isIdle())) {
            QTimer::singleShot(12, this, &Foreground::finishTakeover);
            return;
        }
        m_ready = true;
        if (m_view) m_connectionId = freshId();
        if (m_view && m_document && w.m_histories.contains(m_document)) m_takeoverLayers = layerList(m_view);
        if (!m_view) m_document.clear();
        m_viewing.reset();
        updateControls();
    }

    QJsonObject status() const
    {
        QJsonObject result{{"run_id", w.m_runId}, {"pid", qApp->applicationPid()}, {"protocol_version", "3.2"},
                {"state", m_paused ? (m_ready ? "paused" : "stopping") :
                          m_binding.isEmpty() ? "idle" : m_painted ? "painting" : "connected"},
                {"takeover_ready", m_paused && m_ready},
                {"paused", m_paused}, {"connected", !m_binding.isEmpty()},
                {"pending", w.m_requestQueue.size()}};
        result["artlab_capabilities"] = nativeCapabilities(true);
        if (m_view && m_document && w.m_main && (!m_binding.isEmpty() || m_paused)) {
            result["history"] = w.historyStatus(m_document);
            result["pending_notes"] = m_viewing.notes().size();
            result["view_id"] = viewId(m_view);
            result["window_id"] = w.m_main->id().toString(QUuid::Id128);
            result["path"] = m_document->path();
            result["modified"] = m_document->isModified();
            result["has_project_baseline"] = hasProjectBaseline(m_document);
            if (!m_connectionId.isEmpty() && !m_owner.isEmpty() && w.m_main->activeView() == m_view)
                result["connection_id"] = m_connectionId;
        }
        return result;
    }

    QJsonObject list()
    {
        QJsonArray windows;
        for (const auto &window : KisPart::instance()->mainWindows()) {
            if (!window || !window->isVisible()) continue;
            QJsonArray views;
            for (const auto &v : KisPart::instance()->views()) {
                if (!v || v->mainWindow() != window || !v->document() || !v->image()) continue;
                auto title = v->document()->documentInfo()->aboutInfo("title");
                if (title.isEmpty()) title = v->document()->caption();
                views.append(QJsonObject{{"view_id", viewId(v)}, {"active", v == window->activeView()},
                                        {"path", v->document()->path()},
                                        {"name", title}, {"modified", v->document()->isModified()},
                                        {"width", v->image()->width()}, {"height", v->image()->height()}});
            }
            windows.append(QJsonObject{{"window_id", window->id().toString(QUuid::Id128)}, {"views", views}});
        }
        auto result = status();
        result["windows"] = windows;
        return result;
    }

    QJsonObject bind(const QJsonObject &p)
    {
        require(!m_paused && m_binding.isEmpty(), -32004, "End the current foreground session first");
        requireUnblocked();
        require(!pointerDown(), -32004, "Artist input is active");
        // The MDI area may emit several focus changes while new/open is
        // selecting the requested document. Do not focus a previous tab.
        QScopedValueRollback<bool> selecting(m_selecting, true);
        const auto cleanStaleWatch = qScopeGuard([this] {
            if (m_watch && m_binding.isEmpty()) {
                auto *owner = qobject_cast<KisMainWindow *>(m_watch->parentWidget());
                if (owner && owner->activeView() != m_watch->view())
                    showWatch(owner, owner->activeView());
            }
        });
        QPointer<KisMainWindow> window;
        QPointer<KisView> selected;
        for (const auto &candidate : KisPart::instance()->mainWindows()) {
            if (!candidate || !candidate->isVisible()) continue;
            if (p.contains("window_id") && p["window_id"] != candidate->id().toString(QUuid::Id128)) continue;
            if (p.contains("view_id")) {
                for (const auto &v : KisPart::instance()->views())
                    if (v && v->mainWindow() == candidate && p["view_id"] == viewId(v)) selected = v;
                if (!selected || selected->mainWindow() != candidate) continue;
            }
            require(!window, -32004, "Multiple windows. Select window_id or view_id");
            window = candidate;
        }
        require(window, -32003, "Foreground window or view unavailable");
        w.m_main = window;
        if (p["action"] == "open") {
            const QFileInfo file(p["path"].toString());
            require(file.isAbsolute() && file.isFile() && !file.isSymLink(), -32003, "Choose an existing KRA file");
            for (const auto &v : KisPart::instance()->views()) {
                if (!v || !v->document() || v->document()->path().isEmpty() ||
                    QFileInfo(v->document()->path()) != file) continue;
                require(v->mainWindow() == window && !selected, -32004,
                        "This file already has another view. Select it by view_id");
                selected = v;
            }
            require(!selected || !p.contains("continue_history"), -32004,
                    "Close the existing KRA view before continuing its history");
        }
        if (p["action"] == "new" || (p["action"] == "open" && !selected)) {
            if (auto *current = window->activeView())
                require(current->image() && current->image()->isIdle(), -32004, "Canvas is busy");
            if (p["action"] == "open") {
                QJsonObject open{{"path", p["path"]}};
                if (p.contains("continue_history")) open["continue_history"] = p["continue_history"];
                w.document("document.open", open);
            } else {
                QJsonObject create {{"width", p["width"]}, {"height", p["height"]}};
                if (p.contains("name")) create["name"] = p["name"];
                w.document("document.create", create);
            }
            if (window) selected = window->activeView();
        } else {
            if (!selected) selected = window->activeView();
            requireReady(selected);
            if (window->activeView() != selected) {
                auto *sub = qobject_cast<QMdiSubWindow *>(selected->parentWidget());
                require(sub && sub->mdiArea(), -32003, "Cannot activate the requested view");
                sub->mdiArea()->setActiveSubWindow(sub);
            }
        }
        require(window && selected && selected->document() && window->activeView() == selected,
                -32003, "The foreground view changed during connection");
        w.startHistory(selected, "document.open", p, {{"document", w.info()}});
        // New grants (even for the same view) restart at revision zero.
        closeWatch(false);
        m_view = selected;
        m_document = selected->document();
        m_history.bind(m_document);
        m_ready = false;
        qApp->installEventFilter(this);
        m_owner = p["owner_id"].toString();
        m_connectionId = freshId();
        m_binding = w.m_runId + "." + freshId();
        ++w.m_documentGeneration;
        w.m_frameRevision = 0;
        m_captured = m_history.changeSerial();
        if (w.m_histories.contains(m_document)) m_takeoverLayers = layerList(m_view);
        if (w.m_histories.contains(m_document)) m_artistCheck.start();
        installControls();
        auto result = status();
        result["binding"] = m_binding;
        return result;
    }

    QJsonObject recover(const QJsonObject &p)
    {
        const bool resume = p["action"] == "resume";
        require((resume || !m_binding.isEmpty()) && !m_owner.isEmpty() && p["owner_id"] == m_owner &&
                !m_connectionId.isEmpty() && p["connection_id"] == m_connectionId,
                -32004, "This foreground connection changed or belongs to another controller");
        require(resume ? (m_paused && m_ready) : !m_paused, -32004,
                "Resume only after takeover and explicit handback. Reconnect only an unpaused client");
        require(w.m_main && m_view && m_document && w.m_main->activeView() == m_view &&
                m_view->document() == m_document && p["view_id"] == viewId(m_view) &&
                (!p.contains("window_id") || p["window_id"] == w.m_main->id().toString(QUuid::Id128)),
                -32004, "The original view is no longer active");
        requireUnblocked();
        require(!m_applying && !pointerDown() && w.m_requestQueue.isEmpty(), -32004, "Drawing is still in progress");
        requireReady(m_view);
        captureArtist();
        if (const auto stream = w.m_histories.value(m_document)) {
            stream->check();
            require(m_captured == m_history.changeSerial(), -32004, "Artist edit is still in progress");
        }

        // Keep the native archive and canvas. A new editing grant cannot undo
        // prior work, consume queued strokes or reuse stale observation handles.
        m_history.bind(m_document);
        m_captured = m_history.changeSerial();
        m_takeoverLayers = layerList(m_view);
        w.m_references.clear();
        w.m_focus.clear();
        ++w.m_documentGeneration;
        // An unpaused reconnect changes the client grant, not the view.
        if (resume) m_viewing.reset();
        m_paused = m_ready = false;
        m_connectionId = freshId();
        m_binding = w.m_runId + "." + freshId();
        updateControls();
        auto result = status();
        result["binding"] = m_binding;
        return result;
    }

    QJsonObject saveFile(const QJsonObject &params, bool project)
    {
        const QFileInfo file(params["path"].toString());
        const bool update = project && params["update_current"].toBool();
        const auto history = w.m_histories.value(m_document);
        if (project && history) {
            captureArtist();
            require(m_captured == m_history.changeSerial(), -32004, "Artist edit is still in progress");
            if (update) history->check();
        }
        checkDestination(file, m_document, update);
        require(m_watch || m_painted || !pointerDown(), -32004, "Artist input is active");
        QScopedValueRollback<bool> applying(m_applying, true);
        const auto serial = m_history.changeSerial();
        const auto originalPath = m_document->path();
        require(file.absoluteDir().mkpath("."), -32003, "Could not create output folder");
        QTemporaryDir dir(file.absolutePath() + "/.artlab-XXXXXX");
        require(dir.isValid(), -32003, "Could not stage export");
        auto args = params;
        const QString staged = dir.filePath("copy." + file.suffix());
        args["path"] = staged;
        auto result = w.document("document.export", args);
        require(!m_paused && m_document && m_view && params["binding"] == m_binding &&
                m_document->path() == originalPath && serial == m_history.changeSerial(),
                -32004, "Canvas changed or paused during save");
        checkDestination(QFileInfo(file.absoluteFilePath()), m_document, update);
        if (project) {
            const auto digest = projectDigest(staged);
            if (history && update) history->checkUpdate();
            publishProject(m_document, staged, file, update, result);
            if (history) history->recordProject(digest, result);
            if (m_watch && update) m_watch->refresh(w.m_frameRevision);
        } else {
            require(QFile::rename(staged, file.absoluteFilePath()), -32003, "Could not publish a new copy");
        }
        result["path"] = file.absoluteFilePath();
        return result;
    }

    QJsonObject execute(const QString &method, const QJsonObject &p)
    {
        validate(method, p);
        require(!p.contains("session_id"), -32602, "Foreground uses binding, not session_id");
        const bool control = method == "foreground.control";
        const auto action = p["action"].toString();
        if (control) {
            require(!p.contains("run_id") || p["run_id"] == w.m_runId, -32004, "Foreground process changed");
            if (action == "list") return list();
            if (action == "attach" || action == "new" || action == "open") return bind(p);
            if (action == "reconnect" || action == "resume") return recover(p);
        }
        require(!m_binding.isEmpty() && p["binding"] == m_binding, -32004, "Missing or stale foreground binding");
        require(w.m_main && m_view && m_document && w.m_main->activeView() == m_view &&
                m_view->document() == m_document, -32004, "The bound view has changed");
        if (control) {
            if (action == "notes" || action == "note_done") {
                require(m_view->image(), -32004, "The bound image is unavailable");
                if (action == "note_done") {
                    require(!m_paused, -32004, "Artist paused drawing. Observe only");
                    require(m_viewing.acknowledge(p["note_id"].toString()), -32003, "Unknown pending note");
                    updateControls();
                }
                return {{"view_id", viewId(m_view)}, {"frame_revision", w.m_frameRevision},
                        {"width", m_view->image()->width()}, {"height", m_view->image()->height()},
                        {"notes", m_viewing.notes()}};
            }
            if (action == "pause") pause();
            if (action == "detach") {
                require(!m_paused, -32004, "Paused by artist. End in the ArtLab window");
                invalidate(true);
            }
            return status();
        }
        const bool history = method == "history.undo" || method == "history.redo";
        const bool observingMask = method == "layer.mask" && p["action"] == "observe";
        const bool paint = method == "input.stroke" || method == "layer.create" ||
            method == "layer.select" || method == "layer.update" || method == "layer.reorder" ||
            method == "layer.duplicate" || method == "layer.merge_down" || method == "layer.delete" ||
            (method == "layer.mask" && !observingMask) || method == "layer.filter_mask" || method == "layer.clip" || method == "layer.transform" || method == "layer.filter" ||
            method == "selection.rectangle" || method == "selection.polygon" || method == "selection.alpha" ||
            method == "selection.adjust" || method == "selection.store" || method == "layer.fill" ||
            method == "selection.feather" || method == "selection.invert" || method == "selection.clear" || history;
        const bool save = method == "document.export" || method == "document.save";
        const bool read = observingMask || method == "document.info" || method == "layer.list" || method == "layer.blend_modes" ||
            method == "selection.info" || method == "selection.preview" || method == "canvas.histogram" || method == "canvas.study" ||
            method == "canvas.focus" || method == "canvas.contribution" ||
            method == "canvas.observe" || method == "brush.get" || method == "brush.list_presets" ||
            (method == "color.sample" && !p["set_foreground"].toBool());
        // A preview uses a detached image, but still stops with the artist's pause.
        const bool preview = method == "brush.preview" || method == "layer.filter_preview";
        require(read || paint || save || preview, -32003, "Operation unavailable in an interactive window");
        require(read || !m_paused, -32004, "Artist paused drawing. Observe only");
        requireUnblocked();
        requireReady(m_view);
        if (save) return saveFile(p, method == "document.save" && !p["copy_only"].toBool());
        if (paint) {
            require(m_watch || m_painted || !pointerDown(), -32004, "Artist input is active");
            require(m_document->isReadWrite(), -32004, "The document is read-only");
        }
        const auto stream = paint ? w.m_histories.value(m_document) : QSharedPointer<TileHistory>();
        require(!p.contains("part") || stream, -32004, "Named parts require an active tile history");
        std::optional<KisAgentTileChanges> changes;
        if (stream) {
            captureArtist();
            require(m_captured == m_history.changeSerial(), -32004, "Artist edit is still in progress");
            stream->check();
            changes.emplace();
            require(changes->isActive(), -32004, "Another tile capture is in progress");
        }
        QScopedValueRollback<bool> applying(m_applying, paint);
        if (paint && !history) m_history.begin();
        auto result = history ? m_history.step(method == "history.undo")
                              : w.dispatch(method, p, w.m_sessions["default"]);
        if (paint) {
            if (history || method == "layer.select") w.flushCanvas();
            require(m_document && m_view && p["binding"] == m_binding, -32004, "The bound view changed during editing");
            if (!history) m_history.commit();
            if (stream) {
                stream->captureEdit(m_view, method, p, result, &*changes, 0);
                m_captured = m_history.changeSerial();
            }
        }
        if (paint && m_view) {
            ++w.m_frameRevision;
            if (!m_painted) {
                m_painted = true;
                updateControls();
            }
            if (m_watch && !m_paused) {
                if (method == "input.stroke") m_watch->record(p, result, w.m_frameRevision);
                m_watch->refresh(w.m_frameRevision);
            }
            m_view->update();
        }
        result.remove("_artlab_brush");
        result.remove("_artlab_resources");
        if (p["return_canvas"].toBool() && m_view) result["canvas"] = w.observe({});
        if (!m_viewing.notes().isEmpty()) result["pending_notes"] = m_viewing.notes().size();
        return result;
    }

    void process(const Workspace::PendingRequest &pending)
    {
        const auto &request = pending.request;
        QJsonObject body {{"jsonrpc","2.0"}, {"id",request["id"]}};
        try {
            body["result"] = execute(request["method"].toString(), request["params"].toObject());
        } catch (const Error &error) {
            body = errorReply(request["id"], error.code, error.message);
        }
        auto *transport = w.m_transport;
        QMetaObject::invokeMethod(transport, [transport, connection = pending.connection, body] {
            transport->respond(connection, body, false);
        }, Qt::QueuedConnection);
    }

    void nextRequest()
    {
        if (w.m_requestQueue.isEmpty()) {
            w.m_processingRequest = false;
            return;
        }
        // isIdle() is a nonblocking probe. A just-committed stroke can still
        // have projection jobs. Wait briefly without blocking UI events, never
        // retry a dispatched command or wait through a manual pointer stroke.
        const auto &head = w.m_requestQueue.head().request;
        const auto args = head["params"].toObject();
        const bool resume = head["method"] == "foreground.control" && args["action"] == "resume" && m_ready;
        if (!m_binding.isEmpty() && (resume || (head["method"] != "foreground.control" &&
            args["binding"] == m_binding && !m_paused)) &&
            m_view && m_view->image() && (m_watch || m_painted || !pointerDown()) &&
            !m_view->image()->isIdle() && m_refreshChecks++ < 25) {
            QTimer::singleShot(8, this, &Foreground::nextRequest);
            return;
        }
        m_refreshChecks = 0;
        const auto pending = w.m_requestQueue.dequeue();
        const auto previousFrame = w.m_frameRevision;
        process(pending);
        // Yield between commits, including when clients pipeline many strokes.
        const bool changed = w.m_frameRevision != previousFrame;
        QTimer::singleShot(changed && !m_paused ? 16 : 0, this, &Foreground::nextRequest);
    }
};
}

bool KisAgentService::startForeground()
{
    auto *workspace = new KisAgent::Workspace(nullptr);
    auto *service = new KisAgent::Foreground(workspace);
    if (service->start()) return true;
    delete workspace;
    return false;
}
