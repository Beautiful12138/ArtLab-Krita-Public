// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <QByteArray>
#include <QHash>
#include <QJsonObject>
#include <QPoint>
#include <QSet>
#include <QString>
#include <QVector>
#include <memory>

namespace KisAgent {
struct HistoryTile {
    QString layer;
    QPoint index;
    QByteArray pixels; // 64 x 64 BGRA or A8, null if the device dropped the tile.
};

struct HistoryFrame {
    QJsonObject metadata;
    QSet<QString> paintLayers;
    QVector<HistoryTile> tiles;
    QHash<QByteArray, QByteArray> resources; // SHA-256 of the uncompressed bytes -> bytes.
    qint64 captureNs = 0;
    bool fullSnapshot = false;
};

class TileStore
{
public:
    explicit TileStore(const QString &path, const QString &resumeDigest = {});
    ~TileStore();
    qint64 firstStep() const;
    bool append(HistoryFrame &&frame);
    // Enqueue a confirmed KRA save after its event, without blocking the UI.
    bool recordSave(const QString &sha256, qint64 step);
    void invalidate(const QString &reason);
    QString error() const;
    QJsonObject status() const;
    void finish();

private:
    struct State;
    std::unique_ptr<State> d;
};
}
