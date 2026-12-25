// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentWorkspace.h"
#include "KisAgentCapabilities.h"
#include "KisAgentValidation.h"
#include "KisDocument.h"
#include "KisView.h"
#include "KoDocumentInfo.h"
#include "kis_image.h"
#include <QApplication>

namespace KisAgent {
QJsonObject Workspace::publishObserverSnapshot(bool refreshImage)
{
    ObserverSnapshot next;
    next.docGen = m_documentGeneration;
    next.frameRev = m_frameRevision;
    auto *active = m_main ? m_main->activeView() : nullptr;
    next.hasDoc = active && active->image();
    if (next.hasDoc) {
        if (auto state = pixelState()) next.pixelScale = state->scale;
    }
    auto &ping = next.ping;
    ping = previewStatus();
    ping["status"] = "ok";
    ping["pid"] = qApp->applicationPid();
    ping["instance_id"] = KisAgentMode::instance();
    ping["krita_version"] = qApp->applicationVersion();
    ping["protocol_version"] = "3.2";
    ping["artlab_capabilities"] = nativeCapabilities(false);
    ping["qpa_platform"] = qApp->platformName();
    ping["run_id"] = m_runId;
    ping["active_sessions"] = QJsonArray::fromStringList(m_sessions.keys());
    ping["active_mode"] = !next.hasDoc ? "none" : next.pixelScale ? "true_pixel" : "paint";
    ping["document_generation"] = next.docGen;
    ping["frame_revision"] = next.frameRev;
    ping["canvas_width"] = next.hasDoc ? QJsonValue(active->image()->width()) : QJsonValue::Null;
    ping["canvas_height"] = next.hasDoc ? QJsonValue(active->image()->height()) : QJsonValue::Null;
    QJsonValue name(QJsonValue::Null);
    if (next.hasDoc) {
        auto *doc = active->document();
        const QString title = doc->documentInfo()->aboutInfo("title");
        name = title.isEmpty() ? doc->caption() : title;
    }
    ping["document_name"] = name;

    QJsonObject previous;
    {
        QMutexLocker lock(&m_observerMutex);
        previous = m_observerSnapshot.ping;
        refreshImage |= next.hasDoc && m_previewEnabled && m_observerImage.isNull();
    }
    if (!previous.isEmpty() &&
        (previous.value("document_generation").toInteger() != next.docGen || previous.value("document_name") != name)) ++m_metaRevision;
    ping["meta_revision"] = m_metaRevision;
    QImage image;
    if (refreshImage) {
        if (next.hasDoc) image = projection();
        if (m_preview.visible()) m_preview.update(image, next.pixelScale != 0);
    }
    const QJsonObject published = ping;
    {
        QMutexLocker lock(&m_observerMutex);
        std::swap(m_observerSnapshot, next);
        if (refreshImage) m_observerImage.swap(image);
    }
    return published;
}

QJsonObject Workspace::encodedObservation(const ObserverSnapshot &snapshot, const QImage &image)
{
    require(snapshot.hasDoc && !image.isNull(), -32003, "No active document");
    QMutexLocker lock(&m_encodeMutex);
    if (m_encodedValid && m_encodedDocGen == snapshot.docGen && m_encodedFrameRev == snapshot.frameRev)
        return m_encodedObserveJson;

    auto result = pngBlock(image);
    result["origin_x"] = 0;
    result["origin_y"] = 0;
    result["canvas_width"] = image.width();
    result["canvas_height"] = image.height();
    result["view_scale"] = 1;
    result["effective_cell_px"] = snapshot.pixelScale ? QJsonValue(snapshot.pixelScale) : QJsonValue::Null;
    result["content_offset_x"] = 0;
    result["content_offset_y"] = 0;
    result["layer_name"] = QJsonValue::Null;
    result["frame_revision"] = snapshot.frameRev;
    result["document_generation"] = snapshot.docGen;
    m_encodedObserveJson = result;
    m_encodedDocGen = snapshot.docGen;
    m_encodedFrameRev = snapshot.frameRev;
    m_encodedValid = true;
    return result;
}

std::optional<QJsonObject> Workspace::observerRequest(const QJsonObject &request, bool readOnlyPipe)
{
    const auto id = request["id"];
    const auto method = request["method"].toString();
    const auto params = request["params"].toObject();
    const bool ping = method == "agent.ping";
    const bool observe = method == "canvas.observe";
    if (!readOnlyPipe && (!params["observer"].toBool() || !(ping || observe))) return std::nullopt;
    if (!ping && !observe) {
        if (!knownMethod(method)) return errorReply(id, -32601, "Unknown method: " + method);
        return errorReply(id, -32003, "Read-only preview endpoint");
    }
    bool compose = false;
    if (observe) {
        for (auto it = params.begin(); it != params.end(); ++it) {
            const auto key = it.key();
            if (key != "session_id" && key != "observer") {
                compose = true;
                break;
            }
        }
    }
    if (compose && readOnlyPipe) return errorReply(id, -32003, "Read-only preview endpoint");
    try {
        validate(method, params);
        if (compose) return std::nullopt;
        ObserverSnapshot snapshot;
        QImage image;
        {
            QMutexLocker lock(&m_observerMutex);
            snapshot = m_observerSnapshot;
            if (observe) image = m_observerImage;
        }
        const auto result = ping ? snapshot.ping : encodedObservation(snapshot, image);
        return QJsonObject{{"jsonrpc","2.0"},{"id",id},{"result",result}};
    } catch (const Error &error) {
        return errorReply(id, error.code, error.message);
    }
}
}
