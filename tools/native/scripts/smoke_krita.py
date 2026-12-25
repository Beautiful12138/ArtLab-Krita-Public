"""Verify a prefix or portable Krita build with a private-desktop, offscreen export."""
import argparse
from array import array
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4
from xml.etree import ElementTree
import zipfile

from build_krita import BUILD, LLVM, LOGS, PREFIX, RUNTIME, SRC, SYSTEM, build_environment, local_environment, run_step

RUNNER = BUILD / "smoke-desktop.exe"
FIXTURE = SRC / "libs/ui/tests/data/load_test.kra"


def make_runner():
    source = Path(__file__).with_name("smoke_desktop.cpp")
    if not RUNNER.is_file() or source.stat().st_mtime_ns > RUNNER.stat().st_mtime_ns:
        run_step("smoke-launcher", [LLVM / "bin/c++.exe", "-std=c++17", "-O2", "-static", "-municode",
                                    source, "-luser32", "-o", RUNNER], build_environment(), BUILD)


def inspect_image(path):
    sys.path.insert(0, str(PREFIX / "lib/site-packages"))
    with os.add_dll_directory(PREFIX / "bin"), os.add_dll_directory(RUNTIME):
        from PyQt6.QtGui import QImage
        image = QImage(str(path))
        if image.isNull() or path.read_bytes()[:8] != b"\x89PNG\r\n\x1a\n":
            raise ValueError(f"Invalid PNG: {path}")
        image = image.convertToFormat(QImage.Format.Format_RGBA8888)
        rgba = image.constBits().asstring(image.sizeInBytes())
    with zipfile.ZipFile(FIXTURE) as source:
        info = ElementTree.fromstring(source.read("maindoc.xml")).find("{*}IMAGE")
        expected = int(info.attrib["width"]), int(info.attrib["height"])
    width, height = image.width(), image.height()
    visible = width * height - rgba[3::4].count(0)
    colors = len({p for p in array("I", rgba) if p >> 24})
    if (width, height) != expected or not visible or colors < 2:
        raise ValueError(f"Unexpected export: {width} x {height}, {visible} visible pixels, {colors} colors")
    return {"width": width, "height": height, "nontransparent_pixels": visible, "distinct_visible_rgba": colors,
            "rgba_sha256": hashlib.sha256(rgba).hexdigest(), "png_bytes": path.stat().st_size,
            "png_sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def verify_locations(env, profile):
    probe_env = dict(env, PATH=os.pathsep.join([str(PREFIX / "bin"), str(RUNTIME), env["PATH"]]))
    locations = {}
    for name in ("GenericConfigLocation", "AppConfigLocation", "AppDataLocation", "AppLocalDataLocation",
                 "CacheLocation", "TempLocation"):
        output = subprocess.check_output([PREFIX / "bin/qtpaths6.exe", "--writable-path", name], env=probe_env,
                                         creationflags=subprocess.CREATE_NO_WINDOW, cwd=profile, text=True)
        resolved = Path(output.strip())
        if not resolved.is_relative_to(profile):
            raise ValueError(f"{name} resolves outside the smoke profile: {resolved}")
        locations[name] = str(resolved)
    return locations


def smoke(root, portable):
    make_runner()
    mode = "dist" if portable else "prefix"
    profile = BUILD / "smoke-home" / f"{mode}-{uuid4().hex[:10]}"
    env = local_environment(profile)
    for key in ("QTDIR", "QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH", "QML_IMPORT_PATH", "QML2_IMPORT_PATH",
                "PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "CMAKE_PREFIX_PATH"):
        env.pop(key, None)
    directories = [root / "bin"]
    if not portable:
        directories.append(RUNTIME)
        env["QT_PLUGIN_PATH"] = str(root / "plugins")
    directories.extend([SYSTEM / "System32", SYSTEM])
    env.update(PATH=os.pathsep.join(map(str, directories)), QT_DEBUG_PLUGINS="1", NOSPLASH="1",
               QT_QPA_FONTDIR=str(SYSTEM / "Fonts"))
    locations = verify_locations(env, profile)
    plugins = root / "plugins/platforms"
    for name in ("qwindows.dll", "qoffscreen.dll"):
        if not (plugins / name).is_file():
            raise FileNotFoundError(plugins / name)
    destination = BUILD / ("smoke-dist.png" if portable else "smoke-out.png")
    output = profile / destination.name if destination.exists() else destination
    executable = root / "bin/krita.exe"
    log = run_step(f"smoke-{mode}", [RUNNER, executable, output, FIXTURE], env, profile)
    stats = inspect_image(output)
    if output != destination:
        output.replace(destination)
    trace = log.read_text(encoding="utf-8", errors="replace")
    offscreen = [line for line in trace.splitlines() if 'qoffscreen.dll" loaded library' in line.lower()]
    if not offscreen:
        raise RuntimeError(f"Qt did not record loading qoffscreen.dll in {log}")
    expected_plugin = (plugins / "qoffscreen.dll").as_posix().lower()
    if not any(expected_plugin in line.replace(chr(92), "/").lower() for line in offscreen):
        raise RuntimeError(f"Qt loaded the platform plugin from an unexpected location: {offscreen}")
    result = {"mode": mode, "executable": str(executable), "fixture": str(FIXTURE), "png": str(destination),
              "exit_code": 0, "qt_platform": env["QT_QPA_PLATFORM"], "config_directories": locations,
              "log": str(log), "loaded_plugin": offscreen, **stats}
    if portable:
        baseline = json.loads((LOGS / "smoke-prefix.json").read_bytes())
        if result["rgba_sha256"] != baseline["rgba_sha256"]:
            raise ValueError("Portable and prefix exports differ in decoded pixels")
    (LOGS / f"smoke-{mode}.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, help="Root of an extracted portable package")
    parser.add_argument("--prepare-runner", action="store_true")
    args = parser.parse_args()
    if args.prepare_runner:
        make_runner()
    else:
        smoke(args.dist.resolve() if args.dist else PREFIX, bool(args.dist))
