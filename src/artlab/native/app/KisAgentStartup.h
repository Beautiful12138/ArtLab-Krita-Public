// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <filesystem>
#include <string>

class KisMainWindow;
class QDir;
class QSettings;
class QString;

class KisAgentStartup
{
public:
    bool prepare();
    bool enabled() const { return !instance.empty(); }
    QString peerKey() const;
    void configureDisplay(QSettings &display) const;
    void configureDialogs(const QDir &configPath) const;
    bool initializeApplication() const;
    bool start(KisMainWindow *window) const;
    void startForeground() const;

private:
    bool prepareEnvironment();

    std::wstring instance;
    std::filesystem::path profile;
    std::filesystem::path originalDirectory;
    bool preview = false;
    std::wstring projectRoot;
    std::wstring projectName;
};
