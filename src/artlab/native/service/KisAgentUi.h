// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

class KisMainWindow;
class KoColor;
class QCommandLineParser;
class QPoint;

namespace KisAgentUi {
void addOptions(QCommandLineParser &parser);
void prepareWorkspace(KisMainWindow *window);
KoColor sampleWidget(const QPoint &position);
}
