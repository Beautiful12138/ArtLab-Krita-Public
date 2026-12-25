// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentUi.h"
#include "KisMainWindow.h"
#include "KisResourceServerProvider.h"
#include "kis_workspace_resource.h"
#include <KoColor.h>
#include <klocalizedstring.h>
#include <QApplication>
#include <QCommandLineParser>
#include <QDockWidget>
#include <QToolBar>

namespace KisAgentUi {
void addOptions(QCommandLineParser &parser)
{
    parser.addOption(QCommandLineOption("agent", i18n("Start a local background drawing service")));
    parser.addOption(QCommandLineOption("agent-instance", i18n("Drawing service instance"), "id", "default"));
    parser.addOption(QCommandLineOption("agent-profile", i18n("Drawing service profile directory"), "dir"));
    parser.addOption(QCommandLineOption("agent-show-preview", i18n("Show the nonactivating drawing preview")));
    parser.addOption(QCommandLineOption("agent-preview-mode", i18n("Drawing preview mode (normal)"), "mode", "normal"));
    parser.addOption(QCommandLineOption("agent-project-root", i18n("Drawing project directory"), "path"));
    parser.addOption(QCommandLineOption("agent-project-name", i18n("Drawing project name"), "name"));
}

void prepareWorkspace(KisMainWindow *window)
{
    if (window->property("agentDrawingLayout").toBool()) return;
    auto *server = KisResourceServerProvider::instance()->workspaceServer();
    if (auto workspace = server->resource({}, "Default.kws", "Default")) window->restoreWorkspace(workspace);
    for (const auto &name : {"ToolBox", "KisLayerBox", "PresetDocker", "sharedtooldocker"}) {
        if (auto *dock = window->findChild<QDockWidget *>(QString::fromLatin1(name))) dock->show();
    }
    for (auto *bar : window->findChildren<QToolBar *>()) {
        if (bar->objectName() == "BrushesAndStuff") bar->show();
    }
    window->setProperty("agentDrawingLayout", true);
}

KoColor sampleWidget(const QPoint &position)
{
    KoColor color;
    if (auto *widget = QApplication::widgetAt(position)) {
        const QImage frame = widget->grab().toImage();
        const QPoint point = widget->mapFromGlobal(position);
        if (frame.rect().contains(point)) color.fromQColor(frame.pixelColor(point));
    }
    return color;
}
}
