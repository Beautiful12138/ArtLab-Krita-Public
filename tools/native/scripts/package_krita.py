"""Create and verify the portable ZIP with the pinned KDE Windows packager."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

from build_krita import BUILD, OBJ, PREFIX, ROOT, SEVENZIP, SRC, VENV, build_environment, run_step
from portable import install_client

QT6 = BUILD / "qt6"
DIST = QT6 / "dist"
PACKER = ROOT / "build/deps/ci-utilities/build-windows-zip-package.py"


def sha256(file):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def complete_qpa(package):
    # The stock packager uses bin as a plugin search path. Give QPA a dedicated
    # relocatable directory and explicitly include offscreen before the ZIP is made.
    package = package.resolve(strict=True)
    if not package.is_relative_to(QT6) or not (package / "bin/krita.exe").is_file():
        raise ValueError(f"Unexpected packaging directory: {package}")
    platform_dir = package / "plugins/platforms"
    platform_dir.mkdir(parents=True, exist_ok=True)
    for name in ("qwindows.dll", "qoffscreen.dll"):
        source = PREFIX / "plugins/platforms" / name
        shutil.copy2(source, platform_dir / name)
        duplicate = package / "bin/platforms" / name
        if duplicate.is_file() and sha256(duplicate) == sha256(source):
            duplicate.unlink()
    config = package / "bin/qt.conf"
    original = config.read_text(encoding="utf-8")
    if "[Paths]" not in original or re.search(r"(?im)^\s*Plugins\s*=", original):
        raise ValueError(f"Unexpected upstream Qt configuration: {original}")
    config.write_text(original.replace("[Paths]", "[Paths]\nPlugins = ../plugins"), encoding="utf-8")
    install_client(package, os.environ["ARTLAB_PACKAGE_COMMIT"])
    # 7-Zip stores both DOS dates and NTFS modification times. The KDE copy
    # and deploy steps create fresh mtimes, even for identical input files.
    timestamp = int(os.environ["SOURCE_DATE_EPOCH"])
    for directory, _, files in os.walk(package, topdown=False):
        folder = Path(directory)
        for path in [*(folder / name for name in files), folder]:
            if not path.resolve(strict=True).is_relative_to(package):
                raise ValueError(f"Unexpected staging target: {path}")
            os.utime(path, (timestamp, timestamp))


def same_package(published, candidate, name, expected_hash):
    old_archive = published / (name + ".zip")
    if not old_archive.is_file() or sha256(old_archive) != expected_hash:
        return False
    def files(root):
        return {p.relative_to(root) for p in root.rglob("*") if p.is_file()}
    old, new = published / name, candidate / name
    entries = files(new)
    return files(old) == entries and all(sha256(old / f) == sha256(new / f) for f in entries)


def package():
    env = build_environment()
    version_text = (OBJ / "libs/version/kritaversion.h").read_text(encoding="utf-8")
    version = re.search(r'^#define KRITA_VERSION_STRING "([^"]+)"', version_text, re.MULTILINE)[1]
    commit = subprocess.check_output(["git", "--no-optional-locks", "-C", ROOT, "rev-parse", "HEAD"], env=env,
                                     text=True, creationflags=subprocess.CREATE_NO_WINDOW).strip()
    name = f"krita-x64-{version}-{commit[:12]}"
    # The KDE packager intentionally strips Git from PATH before the pre-zip hook.
    env.update(KRITACI_SKIP_SPLIT_DEBUG="1", KRITACI_SKIP_DEBUG_PACKAGE="1", ARTLAB_PACKAGE_COMMIT=commit)
    with tempfile.TemporaryDirectory(prefix="package-", dir=QT6) as temporary:
        stage = Path(temporary).resolve()
        if not stage.is_relative_to(QT6) or DIST.resolve().parent != QT6:
            raise ValueError("Unexpected output path")
        command = [VENV / "Scripts/python.exe", "-B", "-u", PACKER, "--no-interactive", "--package-name", name,
                   "--src-dir", SRC, "--deps-install-dir", PREFIX, "--krita-install-dir", PREFIX,
                   "--pre-zip-hook", Path(__file__).resolve()]
        run_step("package", command, env, stage)
        archive = stage / (name + ".zip")
        run_step("verify-zip", [SEVENZIP, "t", "-bd", archive], env, stage)
        paths = ("bin/krita.exe", "bin/krita.dll", "bin/libkritaui.dll", "bin/libkritaversion.dll",
                 "plugins/platforms/qwindows.dll", "plugins/platforms/qoffscreen.dll")
        hashes = {path: sha256(PREFIX / path) for path in paths}
        for path in ("bin/artlab-krita.exe", "bin/artlab-krita-mcp.exe", "share/artlab/entry.py",
                     "share/artlab/video/ffmpeg.exe", "bin/ffprobe.exe",
                     "skills/artlab-paint/SKILL.md", "ArtLab.md"):
            hashes[path] = sha256(stage / name / path)
        with zipfile.ZipFile(archive) as z:
            for path, digest in hashes.items():
                with z.open(f"{name}/{path}") as stream:
                    if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                        raise ValueError(f"ZIP entry differs from the installed file: {path}")
        publication = stage / "tested"
        publication.mkdir()
        run_step("extract-zip", [SEVENZIP, "x", "-bd", "-y", f"-o{publication}", archive], env, stage)
        for path, digest in hashes.items():
            if sha256(publication / name / path) != digest:
                raise ValueError(f"Extracted file differs from the installed file: {path}")
        archive.rename(publication / archive.name)
        outzip = publication / archive.name
        result = {"name": name, "source_commit": commit, "archive": str(DIST / archive.name),
                  "directory": str(DIST / name), "zip_bytes": outzip.stat().st_size, "zip_sha256": sha256(outzip),
                  "installed_sha256": hashes}
        (publication / "package.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        if (DIST / "package.json").is_file() and json.loads((DIST / "package.json").read_bytes()) == result:
            if same_package(DIST, publication, name, result["zip_sha256"]):
                print(f"Independent packaging matched the published ZIP and every extracted file: {result['zip_sha256']}", flush=True)
                return
        # Preserve the prior deliverable on reruns, including during a failed publish.
        previous = None
        if DIST.exists():
            from datetime import datetime
            previous = QT6 / ("dist-previous-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
            if previous.resolve().parent != QT6:
                raise ValueError(previous)
            DIST.rename(previous)
        try:
            publication.rename(DIST)
        except OSError:
            if previous is not None:
                previous.rename(DIST)
            raise
        print(json.dumps(result, indent=2), flush=True)


if __name__ == "__main__":
    if len(sys.argv) == 2:
        complete_qpa(Path(sys.argv[1]))
    else:
        package()
