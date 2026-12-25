// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentStartup.h"
#include "service/KisAgentMode.h"
#include "service/KisAgentService.h"

#include <KConfig>
#include <KConfigGroup>
#include <KSharedConfig>
#include <QAccessible>
#include <QApplication>
#include <QClipboard>
#include <QCryptographicHash>
#include <QDir>
#include <QMimeData>
#include <QSettings>
#ifdef KRITA_AGENT_QT_QUICK
#include <QQuickWindow>
#endif

bool KisAgentStartup::prepare()
{
    if (!prepareEnvironment()) return false;
    if (!enabled()) return true;

    KisAgentMode::enable(QString::fromStdWString(instance));
    QCoreApplication::setAttribute(Qt::AA_DontUseNativeDialogs);
    QCoreApplication::setAttribute(Qt::AA_SynthesizeMouseForUnhandledTabletEvents, false);
#ifdef KRITA_AGENT_QT_QUICK
    QQuickWindow::setGraphicsApi(QSGRendererInterface::Software);
#endif
    return true;
}

QString KisAgentStartup::peerKey() const
{
    const QString path = QDir::fromNativeSeparators(QString::fromStdWString(profile.wstring())).toCaseFolded();
    return "krita-agent-peer-" + KisAgentMode::instance() + "-" +
           QCryptographicHash::hash(path.toUtf8(), QCryptographicHash::Sha256).toHex();
}

void KisAgentStartup::configureDisplay(QSettings &display) const
{
    display.setValue("OpenGLRenderer", "none");
    display.sync();
}

void KisAgentStartup::configureDialogs(const QDir &configPath) const
{
    KConfig::setMainConfigName(configPath.absoluteFilePath("kritarc"));
    KSharedConfig::openConfig()->group("File Dialogs").writeEntry("DontUseNativeFileDialog", true);
}

bool KisAgentStartup::initializeApplication() const
{
    if (!QDir::setCurrent(QString::fromStdWString(originalDirectory.wstring()))) return false;
    QAccessible::setActive(true);
    if (!QApplication::clipboard()->mimeData()) QApplication::clipboard()->setMimeData(new QMimeData);
    return true;
}

void KisAgentStartup::startForeground() const
{
    if (QApplication::platformName() == "windows" && !KisAgentService::startForeground())
        qWarning("ArtLab foreground service unavailable. Normal drawing remains available.");
}

bool KisAgentStartup::start(KisMainWindow *window) const
{
    KisAgentService::StartConfig config;
    config.preview = preview;
    config.projectRoot = QString::fromStdWString(projectRoot);
    config.projectName = QString::fromStdWString(projectName);
    config.originalDirectory = QString::fromStdWString(originalDirectory.wstring());
    return KisAgentService::start(window, config);
}
