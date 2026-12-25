// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "KisAgentTileStore.h"
#include "kis_types.h"
#include <QHash>
#include <QSet>

class KisAgentTileChanges;
class KisView;

namespace KisAgent {
// One incremental stream per supported document.
class TileHistory
{
public:
    explicit TileHistory(const QString &directoryOrPath, const QString &resumeDigest = {});
    static bool editsImage(const QString &method);
    static bool supports(KisImageSP image);
    QJsonObject status() const;
    void recordProject(const QByteArray &digest, QJsonObject &result);
    void check() const;
    void checkUpdate() const;
    void captureEdit(KisView *view, const QString &method, const QJsonObject &params,
                     QJsonObject &result, KisAgentTileChanges *changes, qint64 setupNs);
    void capture(KisView *view, const QString &method, const QJsonObject &params,
                 const QJsonObject &result, KisAgentTileChanges *changes, qint64 setupNs);
    void finish();

private:
    TileStore m_store;
    const QString m_sessionId;
    const QString m_resumeDigest;
    QSet<QString> m_layers;
    QHash<QString, QSet<QPoint>> m_alphaTiles;
    qint64 m_nextStep = 0;
    qint64 m_snapshotStep = 0;
};
}
