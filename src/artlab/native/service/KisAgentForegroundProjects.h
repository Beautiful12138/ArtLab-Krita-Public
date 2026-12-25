// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <QFileInfo>
#include <QJsonObject>

class KisDocument;
namespace KisAgent {
QByteArray projectDigest(const QString &path);
void rememberProject(KisDocument *doc, const QByteArray &digest);
bool hasProjectBaseline(KisDocument *doc);
void checkDestination(const QFileInfo &file, KisDocument *current, bool update);
void publishProject(KisDocument *doc, const QString &staged, const QFileInfo &file,
                    bool update, QJsonObject &result);
}
