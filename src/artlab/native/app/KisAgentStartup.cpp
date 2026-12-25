// SPDX-License-Identifier: GPL-2.0-or-later
#include "KisAgentStartup.h"

#include <windows.h>
#include <shellapi.h>
#include <algorithm>
#include <cstdlib>
#include <fstream>
#include <memory>
#include <vector>

namespace fs = std::filesystem;

namespace {
bool environment(const wchar_t *key, const std::wstring &value)
{
    return _wputenv_s(key, value.c_str()) == 0 && SetEnvironmentVariableW(key, value.c_str());
}
}

bool KisAgentStartup::prepareEnvironment()
{
    int count = 0;
    std::unique_ptr<wchar_t *, decltype(&LocalFree)> argv(CommandLineToArgvW(GetCommandLineW(), &count), LocalFree);
    if (!argv) return false;
    const std::vector<std::wstring> args(argv.get() + 1, argv.get() + count);
    if (std::find(args.begin(), args.end(), L"--agent") == args.end()) return true;

    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX);
    instance = L"default";
    for (auto it = args.begin(); it != args.end(); ++it) {
        const auto separator = it->find(L'=');
        const auto option = it->substr(0, separator);
        if (option == L"--agent-instance" || option == L"--agent-profile" || option == L"--agent-preview-mode" ||
            option == L"--agent-project-root" || option == L"--agent-project-name") {
            std::wstring value;
            if (separator != std::wstring::npos) {
                value = it->substr(separator + 1);
            } else {
                if (++it == args.end() || it->rfind(L"--", 0) == 0 || *it == L"-platform") return false;
                value = *it;
            }
            if (value.empty()) return false;
            if (option == L"--agent-instance") instance = value;
            else if (option == L"--agent-profile") profile = value;
            else if (option == L"--agent-preview-mode") {
                if (value != L"normal") return false;
            } else if (option == L"--agent-project-root") {
                if (value.size() > 512) return false;
                projectRoot = value;
            } else {
                if (value.size() > 64) return false;
                projectName = value;
            }
        } else if (*it == L"--agent-show-preview") {
            preview = true;
        } else if (*it == L"-platform" || *it == L"--platform" || it->find(L"-platform=") == 0) {
            return false;
        }
    }
    if (instance.empty() || instance.size() > 96 ||
        instance.find_first_not_of(L"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-") != instance.npos) {
        return false;
    }
    const wchar_t *platform = _wgetenv(L"QT_QPA_PLATFORM");
    if (platform && *platform && std::wstring(platform) != L"offscreen" && std::wstring(platform) != L"minimal") {
        return false;
    }
    bool offscreen = !platform || !*platform || std::wstring(platform) == L"offscreen";
    std::error_code error;
    originalDirectory = fs::current_path(error);
    if (error) return false;
    if (profile.empty()) profile = fs::temp_directory_path(error) / L"krita-agent-profiles" / instance;
    if (error) return false;
    fs::create_directories(profile, error);
    if (error) return false;
    profile = fs::canonical(profile, error);
    if (error) return false;
    const auto roaming = profile / L"AppData/Roaming";
    const auto local = profile / L"AppData/Local";
    const auto temp = profile / L"Temp";
    const auto home = profile / L"Home";
    for (const auto &dir : {roaming, local, temp, home, local / L"cache"}) {
        fs::create_directories(dir, error);
        if (error) return false;
    }
    if (!environment(L"APPDATA", roaming) || !environment(L"LOCALAPPDATA", local) ||
        !environment(L"TEMP", temp) || !environment(L"TMP", temp) ||
        !environment(L"USERPROFILE", home) || !environment(L"HOME", home) ||
        !environment(L"XDG_CONFIG_HOME", local) || !environment(L"XDG_DATA_HOME", roaming) ||
        !environment(L"XDG_CACHE_HOME", local / L"cache") ||
        !environment(L"PYTHONNOUSERSITE", L"1") || !environment(L"PYTHONDONTWRITEBYTECODE", L"1")) {
        return false;
    }
    if (offscreen) {
        // Relative paths also work when the Windows drive letter contains a QPA option separator.
        fs::current_path(temp, error);
        if (error) return false;
        std::ofstream config("agent-screen.json", std::ios::binary);
        config << R"({"windowFrameMargins":false,"screens":[{"name":"Agent","width":2560,"height":1600,"logicalDpi":96,"logicalBaseDpi":96,"dpr":1}]})";
        config.close();
        if (!config || !environment(L"QT_QPA_PLATFORM", L"offscreen:configfile=agent-screen.json")) return false;
    }
    wchar_t windowsDirectory[MAX_PATH];
    if (!GetWindowsDirectoryW(windowsDirectory, MAX_PATH)) return false;
    return environment(L"QT_QPA_FONTDIR", fs::path(windowsDirectory) / L"Fonts") &&
           environment(L"QT_DISABLE_ACCESSIBILITY", L"0") && environment(L"QT_ACCESSIBILITY", L"1") &&
           environment(L"QT_WIDGETS_RHI", L"0") && environment(L"QT_QUICK_BACKEND", L"software") &&
           environment(L"QSG_RHI_BACKEND", L"software") && environment(L"QT_SCALE_FACTOR", L"1");
}
