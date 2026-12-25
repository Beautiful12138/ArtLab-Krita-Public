// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <QJsonObject>
namespace KisAgent {
bool knownMethod(const QString &method);
void validate(const QString &method, const QJsonObject &params);
}
