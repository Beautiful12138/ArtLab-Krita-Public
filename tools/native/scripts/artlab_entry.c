// SPDX-License-Identifier: GPL-3.0-or-later
// Run the bundled interpreter in-process. MCP owns stdin/stdout for its lifetime.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <wchar.h>

typedef int (__cdecl *PythonMain)(int, wchar_t **);

int wmain(int argc, wchar_t **argv)
{
    static wchar_t root[32768], dll[32768], script[32768];
    DWORD length = GetModuleFileNameW(NULL, root, 32768);
    if (!length || length > 32600) return 2;
    for (int i = 0; i < 2; ++i) {
        wchar_t *sep = wcsrchr(root, L'\\');
        if (!sep) return 2;
        *sep = 0;
    }
    swprintf(dll, 32768, L"%ls\\python\\python313.dll", root);
    swprintf(script, 32768, L"%ls\\share\\artlab\\entry.py", root);
    HMODULE py = LoadLibraryExW(dll, NULL, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
    PythonMain run = py ? (PythonMain)GetProcAddress(py, "Py_Main") : NULL;
    if (!run) {
        fprintf(stderr, "Cannot load ArtLab's bundled Python runtime (Windows error %lu).\n", GetLastError());
        return 2;
    }
    wchar_t **args = calloc((size_t)argc + 7, sizeof(wchar_t *));
    if (!args) return 2;
    int n = 0;
    args[n++] = argv[0];
    args[n++] = L"-I";
    args[n++] = L"-B";
    args[n++] = L"-X";
    args[n++] = L"utf8";
    args[n++] = script;
#ifdef ARTLAB_MCP
    args[n++] = L"mcp";
#endif
    for (int i = 1; i < argc; ++i) args[n++] = argv[i];
    int status = run(n, args);
    free(args);
    return status;
}
