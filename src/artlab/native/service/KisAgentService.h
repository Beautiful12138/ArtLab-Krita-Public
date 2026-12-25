// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <kritaui_export.h>
#include <QString>
class KisMainWindow;
namespace KisAgentService {
KRITAUI_EXPORT bool startForeground();
struct StartConfig {
    bool preview = false;
    QString projectRoot;
    QString projectName;
    QString originalDirectory;
};
KRITAUI_EXPORT bool start(KisMainWindow *window, const StartConfig &config);
KRITAUI_EXPORT bool start(KisMainWindow *window, bool preview);
}
