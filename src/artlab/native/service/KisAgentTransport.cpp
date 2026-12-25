// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentTransport.h"
#include <QCoreApplication>
#include <QJsonDocument>
#include <QLocalServer>
#include <QLocalSocket>
#include <QRegularExpression>
#include <QStringDecoder>
#include <QTcpServer>
#include <QTcpSocket>
#include <cmath>

namespace KisAgent {
QJsonObject errorReply(QJsonValue id, int code, const QString &message)
{
    return {{"jsonrpc", "2.0"}, {"id", id}, {"error", QJsonObject{{"code", code}, {"message", message}}}};
}
bool Transport::listenPipe(const QString &name, bool previewReadOnly)
{
    if (name.isEmpty() || name.contains('/') || name.contains('\\') || name.contains(QChar::Null)) return false;
    auto *server = new QLocalServer(this);
    server->setSocketOptions(QLocalServer::UserAccessOption);
    connect(server, &QLocalServer::newConnection, this, [this, server, previewReadOnly] {
        while (server->hasPendingConnections()) {
            auto *socket = server->nextPendingConnection();
            connect(socket, &QLocalSocket::disconnected, socket, &QObject::deleteLater);
            attach(socket, previewReadOnly);
        }
    });
    return server->listen(name);
}

bool Transport::listenPreviewPipe(const QString &pipeName)
{
    return listenPipe(pipeName, true);
}

bool Transport::listen(const QString &endpoint)
{
    if (endpoint.startsWith("pipe://")) return listenPipe(endpoint.mid(7), false);
    const auto match = QRegularExpression(R"(^tcp://127\.0\.0\.1:([0-9]{1,5})$)").match(endpoint);
    int port = match.captured(1).toInt();
    if (!match.hasMatch() || port < 1 || port > 65535) return false;
    auto *server = new QTcpServer(this);
    connect(server, &QTcpServer::newConnection, this, [this, server] {
        while (server->hasPendingConnections()) {
            auto *socket = server->nextPendingConnection();
            connect(socket, &QTcpSocket::disconnected, socket, &QObject::deleteLater);
            attach(socket, false);
        }
    });
    return server->listen(QHostAddress::LocalHost, port);
}

void Transport::attach(QIODevice *socket, bool previewReadOnly)
{
    const quint64 connection = ++m_nextConnection;
    m_clients.insert(connection, socket);
    connect(socket, &QObject::destroyed, this, [this, connection] { m_clients.remove(connection); });
    connect(socket, &QIODevice::readyRead, this, [this, socket, connection, previewReadOnly] {
        read(socket, connection, previewReadOnly);
    });
    read(socket, connection, previewReadOnly);
}

void Transport::read(QIODevice *socket, quint64 connection, bool previewReadOnly)
{
    while (socket->canReadLine()) {
        QByteArray line = socket->readLine();
        QStringDecoder decoder(QStringDecoder::Utf8, QStringConverter::Flag::Stateless);
        const QString decoded = decoder.decode(line);
        QJsonParseError parseError;
        auto document = QJsonDocument::fromJson(line, &parseError);
        if (decoder.hasError() || parseError.error != QJsonParseError::NoError) {
            respond(connection, errorReply(QJsonValue::Null, -32700, "Invalid UTF-8 or JSON"), false);
            continue;
        }
        auto request = document.object();
        const auto id = request.value("id");
        bool validId = id.isString() || (id.isDouble() && std::trunc(id.toDouble()) == id.toDouble());
        if (!validId || request.value("jsonrpc") != "2.0" || !request.value("method").isString() ||
            !request.value("params").isObject()) {
            respond(connection, errorReply(validId ? id : QJsonValue(QJsonValue::Null), -32600, "Invalid JSON-RPC request"), false);
            continue;
        }
        if (auto reply = m_observerHandler(request, previewReadOnly)) {
            respond(connection, *reply, false);
        } else if (previewReadOnly) {
            respond(connection, errorReply(id, -32003, "Read-only preview endpoint"), false);
        } else {
            QCoreApplication::postEvent(m_dispatcher, new RequestEvent(connection, request));
        }
    }
}

void Transport::respond(quint64 connection, const QJsonObject &body, bool shutdown)
{
    if (auto *socket = m_clients.value(connection)) {
        socket->write(QJsonDocument(body).toJson(QJsonDocument::Compact) + '\n');
        if (shutdown && socket->bytesToWrite()) socket->waitForBytesWritten(3000);
    }
    if (shutdown) QMetaObject::invokeMethod(m_dispatcher, m_shutdown, Qt::QueuedConnection);
}
}
