// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "kis_types.h"
#include <QJsonObject>

namespace KisAgent {
QJsonObject warpRecipe(KisImageSP image, KisNodeSP node);
void restoreWarpRecipe(KisImageSP image, KisNodeSP node, const QJsonObject &recipe);
}
