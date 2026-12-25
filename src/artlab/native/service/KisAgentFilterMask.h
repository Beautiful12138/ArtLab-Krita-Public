// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <QJsonObject>

class KisFilterMask;

namespace KisAgent {
// The selection is stored with the other A8 devices. Only the native filter
// id and its configuration belong here. Empty means unsupported for capture.
QJsonObject serializeFilterMask(KisFilterMask *mask);
void restoreFilterMask(KisFilterMask *mask, const QJsonObject &settings);
}
