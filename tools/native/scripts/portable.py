"""Include the standalone ArtLab client, Pillow and painting skill in a staged ZIP."""

import hashlib
from pathlib import Path
import shutil
import subprocess
import tomllib

from build_krita import LLVM, ROOT

SCRIPTS = Path(__file__).resolve().parent
SKILL = ROOT / ".agents/skills/artlab-paint"
ENTRY_POINTS = ("artlab-krita", "artlab-krita-mcp")
ENCODER_SHA256 = "2ce797a0f88d7f067180338fb227f7b1928ea727bd9a4d7a1d022f7c52af71a3"


def install_encoder(site, dest):
    # KDE's FFmpeg has OpenH264 but lacks libx264 and libx264rgb. Keep its
    # binaries and plugins intact and give only the ArtLab exporter this build.
    encoder = site / "imageio_ffmpeg/binaries/ffmpeg-win-x86_64-v7.1.exe"
    with encoder.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != ENCODER_SHA256:
            raise ValueError("Unexpected FFmpeg binary in the imageio-ffmpeg Windows wheel")
    dest.mkdir()
    shutil.copy2(encoder, dest / "ffmpeg.exe")
    shutil.copy2(site / "imageio_ffmpeg-0.6.0.dist-info/LICENSE", dest / "LICENSE-imageio.txt")
    shutil.copy2(ROOT / "LICENSE", dest / "COPYING-GPLv3.txt")
    (dest / "NOTICE.txt").write_text(
        "FFmpeg 7.1 essentials_build www.gyan.dev (GPL v3 or later).\n"
        "Copyright (c) 2000-2024 the FFmpeg developers.\n"
        "From imageio-ffmpeg 0.6.0 for Windows x86_64, unchanged.\n"
        "https://www.gyan.dev/ffmpeg/builds/  https://ffmpeg.org/\n"
        "Use ffmpeg.exe -version for the build configuration.\n", encoding="utf-8")


def install_client(package, commit):
    python = package / "python"
    for name in ("python313.dll", "python313._pth", "python313.zip", "_sqlite3.pyd"):
        if not (python / name).is_file():
            raise FileNotFoundError(python / name)
    cc = LLVM / "bin/x86_64-w64-mingw32-clang.exe"
    for name in ENTRY_POINTS:
        options = ["-DARTLAB_MCP"] if name.endswith("-mcp") else []
        subprocess.run([cc, "-Os", "-municode", "-Wl,--no-insert-timestamp", *options,
                        SCRIPTS / "artlab_entry.c", "-o", package / f"bin/{name}.exe"],
                       check=True)
    dest = package / "share/artlab"
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copy2(SCRIPTS / "portable_entry.py", dest / "entry.py")
    shutil.copy2(SCRIPTS / "START-HERE.md", package / "ArtLab.md")
    (dest / "revision.txt").write_text(commit + "\n", encoding="ascii")
    # No editable-install metadata, bytecode, local paths or developer workspace.
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    version = project["version"]
    metadata = dest / f"artlab_krita-{version}.dist-info"
    metadata.mkdir()
    (metadata / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: artlab-krita\nVersion: {version}\n", encoding="utf-8")
    source = ROOT / "src/artlab"
    for path in [*source.rglob("*.py"), source / "LICENSE"]:
        target = dest / "artlab" / path.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
    site = ROOT / ".venv/Lib/site-packages"
    install_encoder(site, dest / "video")
    pillow, = site.glob("pillow-*.dist-info")
    if not list((site / "PIL").glob("_imaging.cp313-win_amd64.pyd")):
        raise RuntimeError("The portable client needs the Windows x64 CPython 3.13 Pillow wheel")
    shutil.copytree(site / "PIL", dest / "PIL", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copytree(pillow / "licenses", dest / pillow.name / "licenses")
    shutil.copy2(pillow / "METADATA", dest / pillow.name / "METADATA")
    shutil.copytree(SKILL, package / "skills/artlab-paint",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
