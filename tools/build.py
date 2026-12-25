"""Build and verify the in-tree Krita sources using the local Windows toolchain."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

from fetch import ROOT, NATIVE, DEPS, LLVM, TOOLCHAIN, fetch, manifest

BUILD = ROOT / "build/T001"
SCRIPTS = NATIVE / "scripts"
PYTHON = BUILD / ".venv/Scripts/python.exe"
UV = ROOT / ".venv/Scripts/uv.exe"


def run(*args):
    print(*args, flush=True)
    subprocess.run(args, cwd=ROOT, check=True)


def prepare():
    items = json.loads((NATIVE / "locks/ci-sources.json").read_bytes())
    jobs = [(DEPS / item["path"], item["url"], item["sha256"])
            for item in items if "CMakeCache-job" not in item["path"]]
    with ThreadPoolExecutor(5) as pool:
        failures = list(filter(None, pool.map(fetch, jobs + TOOLCHAIN)))
        if failures:
            raise ValueError(f"Could not verify build inputs: {failures}")

    temp = BUILD / "tmp"
    temp.mkdir(exist_ok=True, parents=True)
    for archive, _, _ in TOOLCHAIN:
        llvm = archive.name == LLVM + ".zip"
        target = BUILD / ("toolchain/llvm-mingw" if llvm else "host-python")
        if target.is_dir():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=temp) as stage:
            unpacked = Path(stage) / "unpacked"
            with zipfile.ZipFile(archive) as source:
                source.extractall(unpacked)
            (unpacked / LLVM if llvm else unpacked).rename(target)

    if not PYTHON.exists():
        run(UV, "venv", BUILD / ".venv", "--python", BUILD / "host-python/tools/python.exe")
    requirements = (DEPS / "ci-utilities/deps-requirements.txt").read_text()
    lines = [s for s in requirements.replace("\\\n", " ").splitlines()
             if s.startswith(("pyyaml==", "packaging==", "setuptools=="))]
    if len(lines) != 3:
        raise ValueError("Incomplete build requirements")
    lock = BUILD / "requirements.txt"
    lock.write_text("\n".join(lines) + "\n")
    run(UV, "pip", "install", "--python", PYTHON, "--require-hashes", "--no-deps", "-r", lock)


def main():
    steps = sys.argv[1:]
    if steps[:2] == ["build", "--target"]:
        run(PYTHON, "-B", SCRIPTS / "build_krita.py", *steps)
        return
    for step in steps:
        if step == "prepare":
            prepare()
        elif step == "deps":
            manifest()
            run(PYTHON, "-B", SCRIPTS / "kde_deps.py")
        elif step in ("configure", "build", "install"):
            run(PYTHON, "-B", SCRIPTS / "build_krita.py", step)
        elif step == "package":
            run(PYTHON, "-B", SCRIPTS / "package_krita.py")
        elif step == "smoke":
            run(PYTHON, "-B", SCRIPTS / "smoke_krita.py")
        elif step == "verify":
            package = json.loads((BUILD / "qt6/dist/package.json").read_bytes())
            run(PYTHON, "-B", SCRIPTS / "smoke_krita.py", "--dist", package["directory"])
        else:
            raise ValueError(step)


if __name__ == "__main__":
    main()
