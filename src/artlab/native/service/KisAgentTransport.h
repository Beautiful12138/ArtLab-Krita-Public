// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <QEvent>
#include <QHash>
#include <QIODevice>
#include <QJsonObject>
#include <QPointer>
#include <functional>
#include <optional>

namespace KisAgent {
inline QEvent::Type requestType()
{
    static const auto type = static_cast<QEvent::Type>(QEvent::registerEventType());
    return type;
}
struct RequestEvent : QEvent {
    RequestEvent(quint64 connection, QJsonObject request)
        : QEvent(requestType()), connection(connection), request(std::move(request)) {}
    quint64 connection;
    QJsonObject request;
};

class Transport : public QObject {
public:
    using ObserverHandler = std::function<std::optional<QJsonObject>(const QJsonObject &, bool)>;
    Transport(QObject *dispatcher, std::function<void()> shutdown, ObserverHandler observerHandler)
        : m_dispatcher(dispatcher), m_shutdown(std::move(shutdown)), m_observerHandler(std::move(observerHandler)) {}
    bool listen(const QString &endpoint);
    bool listenPreviewPipe(const QString &pipeName);
    void respond(quint64 connection, const QJsonObject &body, bool shutdown);
private:
    bool listenPipe(const QString &name, bool previewReadOnly);
    void attach(QIODevice *socket, bool previewReadOnly);
    void read(QIODevice *socket, quint64 connection, bool previewReadOnly);
    QObject *m_dispatcher;
    std::function<void()> m_shutdown;
    const ObserverHandler m_observerHandler;
    quint64 m_nextConnection = 0;
    QHash<quint64, QIODevice *> m_clients;
};
QJsonObject errorReply(QJsonValue id, int code, const QString &message);
}
