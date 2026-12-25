// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "kis_types.h"
#include <QJsonObject>

class KisView;
namespace KisAgent {
void changeSelection(KisImageSP image, const QString &method, const QJsonObject &params);
QJsonObject selectionInfo(KisImageSP image, const QJsonObject &params);
QJsonObject previewSelection(KisImageSP image, const QJsonObject &params);
QJsonObject storeSelection(KisImageSP image, KisNodeSP parent, const QJsonObject &params);
QJsonObject fillSelection(KisImageSP image, KisNodeSP target, const QJsonObject &params);
void paintMaskLine(KisView *view, KisNodeSP mask, const QJsonObject &params);
QJsonObject editTransparencyMask(KisView *view, KisNodeSP parent, const QJsonObject &params);
}
