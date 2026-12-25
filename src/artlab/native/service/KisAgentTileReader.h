// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <QByteArray>
#include <QHash>
#include <QJsonObject>
#include <QPoint>
#include <QString>

namespace KisAgent {
struct RestoredHistory {
    QJsonObject metadata;
    QJsonObject creation;
    QHash<QString, QHash<QPoint, QByteArray>> tiles;
};

RestoredHistory readTileHistory(const QString &path, int step, bool allowIncomplete = false);
}
