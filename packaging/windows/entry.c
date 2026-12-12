// Windows GUI entry point. Keep the application in this process, including
// duplicate-instance activation and exit, without relying on a system Python.
#include <windows.h>
#include <wchar.h>

typedef int (__cdecl *python_main)(int, wchar_t **);

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE previous, PWSTR cmd, int show) {
    static wchar_t path[32768], executable[32768];
    DWORD size = GetModuleFileNameW(NULL, executable, 32768);
    if (!size || size >= 32768 - 64) goto fail;
    wcscpy(path, executable);
    wchar_t *name = wcsrchr(path, L'\\');
    if (!name) goto fail;
    wcscpy(name + 1, L"_internal");
    if (!SetDefaultDllDirectories(LOAD_LIBRARY_SEARCH_DEFAULT_DIRS) ||
        !AddDllDirectory(path)) goto fail;
    wcscat(path, L"\\python312.dll");
    HMODULE dll = LoadLibraryExW(path, NULL, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR |
                                LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);
    if (!dll) goto fail;
    python_main run = (python_main)GetProcAddress(dll, "Py_Main");
    if (!run) goto fail;

    int argc;
    wchar_t **args = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (!args || argc < 1) goto fail;
    wchar_t **argv = calloc(argc + 6, sizeof(*argv));
    if (!argv) goto fail;
    argv[0] = executable;
    argv[1] = L"-I";
    argv[2] = L"-B";
    argv[3] = L"-Xutf8";
    argv[4] = L"-c";
    argv[5] = L"import sys; sys.frozen=True; sys.argv[0]=sys.executable; "
              L"from sjtu_course_watch.launcher import main; sys.exit(main())";
    for (int i = 1; i < argc; i++) argv[i + 5] = args[i];
    int result = run(argc + 5, argv);
    free(argv);
    LocalFree(args);
    return result;
fail:
    MessageBoxW(NULL,
        L"Unable to start. Reinstall the app or extract the entire portable ZIP.\n"
        L"无法启动。请重新安装应用，或完整解压免安装包。\n"
        L"無法啟動。請重新安裝應用程式，或完整解壓縮免安裝套件。",
        L"SJTU Course Watch", MB_ICONERROR);
    return 1;
}
