// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "kis_types.h"
#include <QJsonObject>
#include <QRect>

class KisView;
namespace KisAgent {
QJsonObject blendModes(KisImageSP image);
QJsonObject createClippingGroup(KisView *view, KisNodeSP base, const QJsonObject &params);
QJsonObject transformPaint(KisImageSP image, KisNodeSP node, const QJsonObject &params);

inline QJsonValue paintBounds(const QRect &rect)
{
    if (rect.isEmpty()) return QJsonValue::Null;
    return QJsonObject{{"x", rect.x()}, {"y", rect.y()}, {"width", rect.width()}, {"height", rect.height()}};
}
}
