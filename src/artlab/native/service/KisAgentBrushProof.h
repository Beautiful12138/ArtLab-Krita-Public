// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "kis_types.h"
#include <QJsonObject>

class KisView;
namespace KisAgent {
QJsonObject proofStroke(KisView *view, const QJsonObject &params, bool foreground);
void configureDynamics(KisPaintOpPresetSP preset, const QJsonObject &curves, double length);
}
