// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentService.h"
#include "KisAgentWorkspace.h"
#include "KisAgentTileHistory.h"
#include "engine/KisAgentTileChanges.h"
#include "KisAgentValidation.h"
#include "KisDocument.h"
#include "KisPart.h"
#include "KisSynchronizedConnection.h"
#include "KisView.h"
#include "kis_canvas2.h"
#include "kis_image.h"
#include <QApplication>
#include <QDialog>
#include <QDir>
#include <QStandardPaths>
#include <QElapsedTimer>
#include <QMenu>
#include <QScopedValueRollback>

namespace KisAgent {
namespace {
QWidget *blockingWindow()
{
    if (auto *popup = QApplication::activePopupWidget()) return popup;
    return QApplication::activeModalWidget();
}

QString userObjectName(HANDLE object)
{
    DWORD bytes = 0;
    if (!object) return {};
    GetUserObjectInformationW(object, UOI_NAME, nullptr, 0, &bytes);
    if (!bytes) return {};
    std::vector<wchar_t> name((bytes + sizeof(wchar_t) - 1) / sizeof(wchar_t));
    if (!GetUserObjectInformationW(object, UOI_NAME, name.data(), bytes, &bytes)) return {};
    return QString::fromWCharArray(name.data());
}
}
Workspace::Workspace(KisMainWindow *main)
    : QObject(qApp), m_main(main), m_preview([this] {
        QMetaObject::invokeMethod(this, [this] {
            if (m_main && !m_closing && !m_processingRequest) publishObserverSnapshot(false);
        }, Qt::QueuedConnection);
    })
{
}
Workspace::~Workspace()
{
    m_thread.quit();
    m_thread.wait();
    if (!m_foreground) KisAgentMode::resetInput();
}
bool Workspace::start(const KisAgentService::StartConfig &config)
{
    m_runId = QUuid::createUuid().toString(QUuid::WithoutBraces);
    const QString station = userObjectName(GetProcessWindowStation());
    const QString desktop = userObjectName(GetThreadDesktop(GetCurrentThreadId()));
    m_desktopName = station + '\\' + desktop;
    m_interactiveDesktop = station.compare("WinSta0", Qt::CaseInsensitive) == 0 &&
                           desktop.compare("Default", Qt::CaseInsensitive) == 0;
    if (!config.projectRoot.isEmpty() || !config.projectName.isEmpty())
        m_project = projectFor(config.projectRoot, config.projectName, "explicit");
    m_previewEnabled = config.preview;
    if (m_previewEnabled &&
        !m_preview.setVisible(true, KisAgentMode::instance())) return false;
    KisAgentMode::input() = &m_sessions["default"].input;
    publishObserverSnapshot(true);

    const QString endpoint = qEnvironmentVariable("KRITA_AGENT_ENDPOINT", "pipe://krita-agent-" + KisAgentMode::instance());
    m_transport = new Transport(this, [] {
        KisPart::instance()->closeSession();
        qApp->quit();
    }, [this](const QJsonObject &request, bool readOnlyPipe) {
        return observerRequest(request, readOnlyPipe);
    });
    m_transport->moveToThread(&m_thread);
    connect(&m_thread, &QThread::finished, m_transport, &QObject::deleteLater);
    m_thread.start();
    bool listening = false;
    QMetaObject::invokeMethod(m_transport, [&] {
        listening = m_transport->listen(endpoint) && m_transport->listenPreviewPipe("krita-preview-v1-" + m_runId);
    }, Qt::BlockingQueuedConnection);
    return listening;
}

KisView *Workspace::view() const
{
    auto *v = m_main->activeView();
    require(v && v->image(), -32003, "No active document");
    return v;
}

PixelState Workspace::pixelState() const
{
    auto *v = m_main->activeView();
    return v ? m_pixels.value(v->document()) : PixelState();
}

void Workspace::flushCanvas()
{
    if (auto *v = m_main->activeView()) {
        v->image()->waitForDone();
        KisSynchronizedConnectionBase::forceDeliverAllSynchronizedEvents();
        QMetaObject::invokeMethod(v->canvasBase(), "updateCanvasProjection", Qt::DirectConnection);
        v->image()->waitForDone();
    }
    QCoreApplication::sendPostedEvents(nullptr, QEvent::LayoutRequest);
}

void Workspace::resetRecording(const QString &method)
{
    flushCanvas();
    auto state = pixelState();
    m_recording.reset(projection(), method, state ? "true_pixel" : "paint", state ? state->scale : 1);
}

bool Workspace::syncPreviewState()
{
    if (m_previewEnabled) {
        if (!m_preview.takeClosedByUser() && m_preview.visible()) return true;
        m_previewEnabled = false;
        ++m_previewGeneration;
        ++m_metaRevision;
    }
    return false;
}

void Workspace::setPreviewState(bool enabled)
{
    if (syncPreviewState() == enabled) return;
    if (enabled) {
        QImage image;
        {
            QMutexLocker lock(&m_observerMutex);
            image = m_observerImage;
        }
        m_preview.update(image, bool(pixelState()));
    }
    require(m_preview.setVisible(enabled, KisAgentMode::instance()), -32003, "Preview operation failed");
    m_previewEnabled = enabled;
    ++m_previewGeneration;
    ++m_metaRevision;
}

QJsonObject Workspace::previewStatus()
{
    const bool nativeVisible = syncPreviewState();
    return {{"preview_enabled",m_previewEnabled},{"preview_visible",m_previewEnabled},
            {"preview_mode","normal"},
            {"native_preview_visible",nativeVisible},{"preview_generation",m_previewGeneration},
            {"desktop_name",m_desktopName},{"interactive_desktop",m_interactiveDesktop},{"project",projectJson()}};
}

QJsonObject Workspace::dispatch(const QString &method, const QJsonObject &p, AgentSession &session)
{
    const QJsonObject ok {{"ok", true}};
    if (method == "agent.shutdown") {
        const bool force = p.value("force").toBool();
        require(force || !blockingWindow(), -32004, "A dialog or menu is open");
        for (const auto &doc : KisPart::instance()->documents()) {
            if (!doc) continue;
            require(force || (!doc->isModified() && !doc->isSaving()), -32004, "A document has pending changes");
        }
        if (force) {
            for (const auto &doc : KisPart::instance()->documents())
                if (doc) { doc->waitForSavingToComplete(); doc->setModified(false); }
            if (auto *popup = QApplication::activePopupWidget()) popup->close();
            if (auto *dialog = qobject_cast<QDialog *>(QApplication::activeModalWidget())) dialog->reject();
        }
        if (m_recording.running()) m_recording.stop();
        m_closing = true;
        m_preview.setVisible(false, KisAgentMode::instance());
        return ok;
    }
    if (method == "window.set_preview_visible") {
        setPreviewState(p["visible"].toBool());
        assignProject(p);
        auto result = previewStatus();
        result["ok"] = true;
        return result;
    }
    if (method == "agent.set_project") {
        assignProject(p);
        return {{"ok",true},{"project",projectJson()}};
    }
    require(!blockingWindow(), -32004, "A dialog blocks this operation");
    if (method == "recording.start") {
        m_recording.start(p);
        if (m_main->activeView()) resetRecording(method);
        return m_recording.status();
    }
    if (method == "recording.inspect") return m_recording.inspect(p);
    if (method == "recording.status") return m_recording.status();
    if (method == "recording.stop") return m_recording.stop();
    if (method.startsWith("document.")) return document(method, p);
    if (method == "brush.list_presets") return presets(p);
    if (method == "canvas.observe") return observe(p);
    if (method == "canvas.study") return study(p);
    if (method == "canvas.focus") return focus(p);
    if (method == "canvas.contribution") {
        flushCanvas();
        require(!pixelState(), -32003, "Layer contribution requires paint mode");
        const auto image = view()->image();
        auto result = layerContribution(image, p);
        result["document_generation"] = m_documentGeneration;
        result["frame_revision"] = m_frameRevision;
        result["canvas_width"] = image->width();
        result["canvas_height"] = image->height();
        return result;
    }
    if (method == "canvas.histogram") {
        auto *v = view();
        flushCanvas();
        return canvasHistogram(v->image(), p);
    }
    if (method.startsWith("pixel.")) return pixel(method, p);
    if (method.startsWith("color.")) return colors(method, p);
    if (method.startsWith("layer.") || method.startsWith("history.") || method.startsWith("selection.")) return layers(method, p);
    if (method == "brush.preview" || method == "brush.save_preset") return brushResource(method,p);
    if (method == "brush.get") return brushInfo(view());
    if (method == "brush.set") {
        view();
        applyBrush(m_main, p);
        return {{"ok",true},{"brush",brushInfo(view())}};
    }
    if (method == "input.stroke") return stroke(p, session);
    throw Error{-32601, "Unknown method"};
}

bool Workspace::event(QEvent *event)
{
    if (event->type() != requestType()) return QObject::event(event);
    auto *incoming = static_cast<RequestEvent *>(event);
    m_requestQueue.enqueue({incoming->connection,incoming->request});
    if (!m_processingRequest) {
        QScopedValueRollback<bool> processing(m_processingRequest,true);
        while (!m_requestQueue.isEmpty()) processRequest(m_requestQueue.dequeue());
    }
    return true;
}

void Workspace::processRequest(const PendingRequest &pending)
{
    const auto &request = pending.request;
    const QString method = request["method"].toString();
    const qint64 previousFrame = m_frameRevision;
    syncPreviewState();
    QJsonObject body{{"jsonrpc","2.0"},{"id",request["id"]}};
    try {
        body["result"] = executeRequest(method, request["params"].toObject());
    } catch (const Error &error) {
        body = errorReply(request["id"], error.code, error.message);
    }
    const auto ping = publishObserverSnapshot(previousFrame != m_frameRevision);
    if (method == "agent.ping" && body.contains("result")) body["result"] = ping;
    const bool shutdown = method == "agent.shutdown" && body.contains("result");
    QMetaObject::invokeMethod(m_transport, [this, connection = pending.connection, body, shutdown] {
        m_transport->respond(connection, body, shutdown);
    }, Qt::QueuedConnection);
}

void Workspace::startHistory(KisView *v, const QString &method, const QJsonObject &params, const QJsonObject &result)
{
    if (!v || !v->document() || m_pixels.contains(v->document())) return;
    auto *doc = v->document();
    auto stream = m_histories.value(doc);
    if (params.contains("continue_history")) {
        require(stream && stream->status()["first_step"].toInteger() > 0, -32004, "History lease lost");
    } else {
        auto directory = qEnvironmentVariable("ARTLAB_TILE_HISTORY_DIR");
        if (directory == "off" || !TileHistory::supports(v->image())) return;
        if (directory.isEmpty()) {
            const auto base = QStandardPaths::writableLocation(QStandardPaths::AppLocalDataLocation);
            if (base.isEmpty()) return;
            directory = QDir(base).filePath("ArtLab/history");
            QDir().mkpath(directory);
        }
        require(!stream, -32004, "Document already has an active history");
        stream = QSharedPointer<TileHistory>::create(directory);
    }
    m_histories.insert(doc, stream);
    connect(doc, &QObject::destroyed, this, [this, doc] { m_histories.remove(doc); });
    stream->capture(v, method, params, result, nullptr, 0);
    if (params.contains("continue_history")) stream->check();
}

QJsonObject Workspace::historyStatus(KisDocument *doc) const
{
    if (const auto stream = m_histories.value(doc)) return stream->status();
    return {{"enabled", false}, {"reason", qEnvironmentVariable("ARTLAB_TILE_HISTORY_DIR") == "off"
        ? "disabled" : "unsupported or unavailable"}};
}

QJsonObject Workspace::executeRequest(const QString &method, const QJsonObject &params)
{
    require(!m_closing, -32004, "The drawing service is shutting down");
    validate(method, params);
    require(method != "foreground.control" && !params.contains("binding") && !params.contains("target_uuid"),
            -32003, "Foreground requests require an interactive ArtLab window");
    if (params.contains("expected_run_id")) {
        // Check on the dispatch thread. A second client can change documents
        // between a client-side ping and the next mark in a long paint file.
        require(params["expected_run_id"].toString() == m_runId &&
                params["expected_document_generation"].toInteger() == m_documentGeneration,
                -32004, "The target Krita instance or document has changed");
    }
    if (method == "canvas.observe" && params["observer"].toBool()) {
        require(!blockingWindow(), -32004, "A dialog blocks this operation");
        return observe(params);
    }
    auto &session = m_sessions[params["session_id"].toString("default")];
    if (method == "agent.ping") return {};
    QScopedValueRollback<KisAgentMode::InputState *> input(KisAgentMode::input(), &session.input);
    auto *previousView = m_main->activeView();
    auto *previousDoc = previousView ? previousView->document() : nullptr;
    QSharedPointer<TileHistory> history;
    std::optional<KisAgentTileChanges> changes;
    qint64 setupNs = 0;
    const bool observingMask = method == "layer.mask" && params["action"] == "observe";
    if (!observingMask && !m_histories.isEmpty() && TileHistory::editsImage(method)) {
        QElapsedTimer setup;
        setup.start();
        history = m_histories.value(previousDoc);
        if (history) {
            history->check();
            changes.emplace();
            require(changes->isActive(), -32004, "Another tile capture is in progress");
            setupNs = setup.nsecsElapsed();
        }
    }
    require(!params.contains("part") || history, -32004, "Named parts require an active tile history");
    auto result = dispatch(method, params, session);
    if (method == "agent.shutdown") {
        for (const auto &stream : std::as_const(m_histories)) stream->finish();
        m_histories.clear();
    } else if (method == "document.close") {
        if (const auto stream = m_histories.take(previousDoc)) stream->finish();
    }
    const bool documentOperation = method == "document.create" || method == "document.open" || method == "document.close";
    const bool layerOperation = (method == "layer.mask" && !observingMask) || method == "layer.filter_mask" || method == "layer.clip" || method == "layer.transform" ||
                                method == "layer.filter" || method == "layer.fill" ||
                                method == "layer.import_image" || method == "layer.duplicate" || method == "layer.merge_down" ||
                                method == "layer.update" || method == "layer.reorder" || method == "layer.delete";
    if (documentOperation) {
        if (m_main->activeView() != previousView) {
            m_references.clear();
            m_focus.clear();
            ++m_documentGeneration;
            ++m_frameRevision;
        }
    } else {
        if (layerOperation || method == "input.stroke" || result.value("modified_cells").toInteger() > 0 ||
            result.value("undone").toInteger() > 0 || result.value("redone").toInteger() > 0) ++m_frameRevision;
    }
    if (method == "agent.set_project" || method == "agent.shutdown") return result;
    if (method != "canvas.observe" && method != "window.set_preview_visible") {
        flushCanvas();
        if (m_recording.running()) {
            if (method == "document.create" || method == "document.open") resetRecording(method);
            else if (layerOperation || method.startsWith("history.") || (method == "pixel.palette" && params["action"] == "set_slot"))
                m_recording.frame(projection().convertToFormat(QImage::Format_RGBA8888),
                                  Recording::event(method,"state",result["layer"].toObject()["name"].toString(params["name"].toString())));
        }
    }
    if (method == "document.create" || method == "document.open") {
        startHistory(view(), method, params, result);
        auto details = result["document"].toObject();
        details["history"] = historyStatus(view()->document());
        result["document"] = details;
    }
    if (history) history->captureEdit(view(), method, params, result, changes ? &*changes : nullptr, setupNs);
    result.remove("_artlab_brush");
    result.remove("_artlab_resources");
    if (params["return_canvas"].toBool())
        result["canvas"] = m_main->activeView() ? QJsonValue(observe({})) : QJsonValue::Null;
    return result;
}
}
bool KisAgentService::start(KisMainWindow *window, const StartConfig &config)
{
    if (!window) return false;
    auto *workspace = new KisAgent::Workspace(window);
    if (workspace->start(config)) return true;
    delete workspace;
    return false;
}
bool KisAgentService::start(KisMainWindow *window, bool preview)
{
    StartConfig config;
    config.preview = preview;
    return start(window, config);
}
