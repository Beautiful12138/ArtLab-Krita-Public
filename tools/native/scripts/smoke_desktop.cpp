// Run one Krita batch export on a private Windows desktop that is never displayed.
#include <windows.h>
#include <cstdio>
#include <string>

int wmain(int argc, wchar_t **argv)
{
    if (argc != 4) {
        std::fputs("Usage: smoke-desktop krita.exe output.png input.kra\n", stderr);
        return 2;
    }
    wchar_t platform[32] = {};
    GetEnvironmentVariableW(L"QT_QPA_PLATFORM", platform, 32);
    if (std::wstring(platform) != L"offscreen") {
        std::fputs("The smoke export requires QT_QPA_PLATFORM=offscreen\n", stderr);
        return 2;
    }
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX);
    std::wstring name = L"T001-smoke-" + std::to_wstring(GetCurrentProcessId());
    HDESK desktop = CreateDesktopW(name.c_str(), nullptr, nullptr, 0, GENERIC_ALL, nullptr);
    if (!desktop) {
        std::fprintf(stderr, "CreateDesktopW failed (%lu)\n", GetLastError());
        return 3;
    }
    STARTUPINFOW startup = {};
    startup.cb = sizeof(startup);
    startup.lpDesktop = name.data();
    startup.dwFlags = STARTF_USESHOWWINDOW | STARTF_USESTDHANDLES;
    startup.wShowWindow = SW_HIDE;
    startup.hStdInput = GetStdHandle(STD_INPUT_HANDLE);
    startup.hStdOutput = GetStdHandle(STD_OUTPUT_HANDLE);
    startup.hStdError = GetStdHandle(STD_ERROR_HANDLE);
    PROCESS_INFORMATION process = {};
    std::wstring command = std::wstring(L"\"") + argv[1] + L"\" --nosplash --export --export-filename \""
                         + argv[2] + L"\" \"" + argv[3] + L"\"";
    if (!CreateProcessW(argv[1], command.data(), nullptr, nullptr, TRUE, CREATE_NO_WINDOW,
                        nullptr, nullptr, &startup, &process)) {
        std::fprintf(stderr, "CreateProcessW failed (%lu)\n", GetLastError());
        CloseDesktop(desktop);
        return 4;
    }
    std::fprintf(stderr, "Krita process %lu, private desktop T001-smoke-%lu, QT_QPA_PLATFORM=offscreen\n",
                 process.dwProcessId, GetCurrentProcessId());
    CloseHandle(process.hThread);
    DWORD exitCode = 1;
    if (WaitForSingleObject(process.hProcess, 180000) == WAIT_OBJECT_0) {
        GetExitCodeProcess(process.hProcess, &exitCode);
    } else {
        std::fputs("Krita did not finish the batch export within 180 seconds\n", stderr);
        TerminateProcess(process.hProcess, 124);
        WaitForSingleObject(process.hProcess, 5000);
        exitCode = 124;
    }
    CloseHandle(process.hProcess);
    CloseDesktop(desktop);
    std::fprintf(stderr, "Krita exit code %lu\n", exitCode);
    return static_cast<int>(exitCode);
}
