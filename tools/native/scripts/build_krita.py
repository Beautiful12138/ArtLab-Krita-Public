"""Configure, build and install Krita into the local T-001 dependency prefix."""
import argparse
import ctypes
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
import winreg

ROOT = Path(__file__).resolve().parents[3]
BUILD = ROOT / "build/T001"
SRC = ROOT / "src/krita"
INTEGRATION = ROOT / "src/artlab/native/integrate.cmake"
LLVM = BUILD / "toolchain/llvm-mingw"
RUNTIME = LLVM / "x86_64-w64-mingw32/bin"
PREFIX = BUILD / "qt6/prefix"
OBJ = BUILD / "qt6/obj"
VENV = BUILD / ".venv"
HOST = BUILD / "host-python/tools"
LOGS = BUILD / "logs"
CMAKE = ROOT / ".venv/Lib/site-packages/cmake/data/bin/cmake.exe"
NINJA = ROOT / ".venv/Scripts/ninja.exe"
with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows Kits\Installed Roots") as key:
    SDK = Path(winreg.QueryValueEx(key, "KitsRoot10")[0])
SYSTEM = Path(os.environ["SystemRoot"])


def find_sevenzip():
    found = shutil.which("7z.exe")
    if found:
        return Path(found)
    for suffix in ("7-Zip/7z.exe", "NVIDIA Corporation/NVIDIA app/7z.exe"):
        candidate = Path(os.environ["ProgramFiles"]) / suffix
        if candidate.is_file():
            return candidate
    raise FileNotFoundError("Install 7-Zip or add 7z.exe to PATH")


SEVENZIP = find_sevenzip()


def local_environment(profile):
    env = os.environ.copy()
    folders = {"LOCALAPPDATA": profile / "AppData/Local", "APPDATA": profile / "AppData/Roaming",
               "TEMP": profile / "tmp", "TMP": profile / "tmp", "USERPROFILE": profile, "HOME": profile,
               "XDG_CONFIG_HOME": profile / "config", "XDG_DATA_HOME": profile / "data",
               "XDG_CACHE_HOME": profile / "cache", "XDG_STATE_HOME": profile / "state"}
    for key, path in folders.items():
        path.mkdir(parents=True, exist_ok=True)
        env[key] = str(path)
    env.update(HOMEDRIVE=profile.drive, HOMEPATH=str(profile)[len(profile.drive):],
               QT_QPA_PLATFORM="offscreen", QT_FORCE_STDERR_LOGGING="1",
               PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1", GIT_OPTIONAL_LOCKS="0")
    env.pop("PYTHONHOME", None)
    return env


def build_environment():
    env = local_environment(BUILD / "build-home")
    git_exe = shutil.which("git.exe")
    if not git_exe:
        raise FileNotFoundError("Add Git for Windows to PATH")
    git = Path(git_exe).parent
    paths = [VENV / "Scripts", LLVM / "bin", RUNTIME, PREFIX / "bin", CMAKE.parent, NINJA.parent,
             SEVENZIP.parent, git, SYSTEM / "System32", SYSTEM]
    env.update(PATH=os.pathsep.join(map(str, paths)), CC=str(LLVM / "bin/cc.exe"), CXX=str(LLVM / "bin/c++.exe"),
               PKG_CONFIG_PATH=os.pathsep.join(map(str, [PREFIX / "lib/pkgconfig", PREFIX / "share/pkgconfig"])),
               PYTHONPATH=str(PREFIX / "lib/site-packages"), VIRTUAL_ENV=str(VENV),
               QT_PLUGIN_PATH=str(PREFIX / "plugins"), WindowsSdkDir=str(SDK),
               MINGW_BIN_DIR=str(LLVM / "bin"), SEVENZIP_EXE=str(SEVENZIP))
    env["SOURCE_DATE_EPOCH"] = subprocess.check_output(
        [git / "git.exe", "--no-optional-locks", "-C", ROOT, "show", "-s", "--format=%ct", "HEAD"],
        env=env, text=True, creationflags=subprocess.CREATE_NO_WINDOW).strip()
    return env


def run_step(label, command, env, cwd):
    LOGS.mkdir(parents=True, exist_ok=True)
    # Suppress native loader and fault dialogs in child processes as well as consoles.
    ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x0002 | 0x8000)
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = subprocess.SW_HIDE
    started = datetime.now(timezone.utc)
    stamp = started.strftime("%Y%m%d-%H%M%S-%f")
    log = LOGS / f"{label}-{stamp}.log"
    print(f"{label}: {log}", flush=True)
    clock = time.monotonic()
    with log.open("wb") as stream:
        proc = subprocess.run(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                              stdout=stream, stderr=subprocess.STDOUT, startupinfo=startup,
                              creationflags=subprocess.CREATE_NO_WINDOW)
    result = {"step": label, "start_utc": started.isoformat(), "seconds": round(time.monotonic()-clock, 3),
              "exit_code": proc.returncode, "log": str(log), "command": list(map(str, command))}
    with (LOGS / "steps.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(result) + "\n")
    if proc.returncode:
        print("\n".join(log.read_text(encoding="utf-8", errors="replace").splitlines()[-30:]), flush=True)
    proc.check_returncode()
    print(f"{label}: {result['seconds']} seconds", flush=True)
    return log


def configure():
    settings = {
        "CMAKE_PROJECT_krita_INCLUDE": INTEGRATION.as_posix(),
        "CMAKE_MAKE_PROGRAM": NINJA.as_posix(), "CMAKE_C_COMPILER": (LLVM / "bin/cc.exe").as_posix(),
        "CMAKE_CXX_COMPILER": (LLVM / "bin/c++.exe").as_posix(), "CMAKE_RC_COMPILER": (LLVM / "bin/windres.exe").as_posix(),
        "CMAKE_PREFIX_PATH": PREFIX.as_posix(), "CMAKE_INSTALL_PREFIX": PREFIX.as_posix(),
        "Python_EXECUTABLE": (VENV / "Scripts/python.exe").as_posix(), "Python_INCLUDE_DIR": (HOST / "include").as_posix(),
        "Python_LIBRARY": (HOST / "libs/python313.lib").as_posix(), "PKG_CONFIG_EXECUTABLE": (PREFIX / "bin/pkgconf.exe").as_posix(),
        "CMAKE_BUILD_TYPE": "Release", "BUILD_WITH_QT6": "ON", "ALLOW_UNSTABLE": "QT6", "BUILD_TESTING": "OFF",
        "CMAKE_EXE_LINKER_FLAGS": "-Wl,--no-insert-timestamp", "CMAKE_SHARED_LINKER_FLAGS": "-Wl,--no-insert-timestamp",
        "CMAKE_MODULE_LINKER_FLAGS": "-Wl,--no-insert-timestamp",
        "KRITA_ENABLE_PCH": os.getenv("KRITA_PCH", "ON"), "FOUNDATION_BUILD": "ON", "HIDE_SAFE_ASSERTS": "ON", "KDE_INSTALL_USE_QT_SYS_PATHS": "ON",
        "CMAKE_AUTOGEN_PARALLEL": "2", "CMAKE_EXPORT_PACKAGE_REGISTRY": "OFF", "CMAKE_FIND_USE_PACKAGE_REGISTRY": "OFF",
    }
    command = [CMAKE, "-S", SRC, "-B", OBJ, "-G", "Ninja", *[f"-D{k}={v}" for k, v in settings.items()]]
    log = run_step("configure", command, build_environment(), BUILD)
    if "ArtLab native integration:" not in log.read_text(encoding="utf-8", errors="replace"):
        raise RuntimeError("Krita configuration skipped the ArtLab integration. Check the CMake project name.")
    return log


def integration_configured():
    cache = OBJ / "CMakeCache.txt"
    if not cache.is_file():
        return False
    for line in cache.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("CMAKE_PROJECT_krita_INCLUDE:"):
            return line.partition("=")[2] == INTEGRATION.as_posix()
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("steps", choices=["configure", "build", "install"], nargs="+")
    parser.add_argument("--target", help="Build a single CMake target")
    args = parser.parse_args()
    if args.target and args.steps != ["build"]:
        parser.error("--target requires the build step alone")
    for step in args.steps:
        if step == "configure":
            configure()
        elif step == "build":
            if not integration_configured():  # Upgrade an existing build directory on the first -Dev run.
                configure()
            command = [CMAKE, "--build", OBJ, "--parallel", os.getenv("KRITA_JOBS", "12")]
            if args.target:
                command.extend(["--target", args.target])
            run_step("build", command, build_environment(), BUILD)
        elif step == "install":
            run_step("install", [CMAKE, "--install", OBJ], build_environment(), BUILD)


if __name__ == "__main__":
    main()
