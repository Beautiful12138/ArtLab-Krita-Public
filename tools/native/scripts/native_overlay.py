"""Apply ArtLab's integration patches to selected build inputs, never to Krita's checkout."""

import argparse
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "src/krita"
HOOKS = ROOT / "src/artlab/native/hooks"
TARGETS = {"krita", "kritaimage", "kritaui", "kritadefaultpaintops_static", "kritaroundmarkerpaintop"}


def materialize(source: Path, hooks: Path, output: Path | None = None):
    """Validate the complete patch set before publishing any generated source."""
    source = source.resolve(strict=True)
    if output is not None:
        output = output.resolve()
        if output.is_relative_to(source) or source.is_relative_to(output):
            raise ValueError("The build directory and the Krita source tree must be separate")
        output.mkdir(parents=True, exist_ok=True)

    owners = {}
    with tempfile.TemporaryDirectory(prefix="artlab-hooks-", dir=output) as folder:
        stage = Path(folder)
        # Run outside the repository even when the build directory is under it.
        env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(stage.parent))
        for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
            env.pop(key, None)
        for patch in sorted(hooks.glob("*.patch")):
            if not re.fullmatch(r"[A-Za-z0-9_]+", patch.stem):
                raise ValueError(f"Invalid target name: {patch.name}")
            diff = patch.read_bytes()
            paths = re.findall(rb"^diff --git a/(\S+) b/\1$", diff, re.MULTILINE)
            if not paths or len(paths) != diff.count(b"diff --git "):
                raise ValueError(f"{patch.name}: expected in-place C++ source edits")
            for raw in paths:
                name = raw.decode("utf-8")
                rel = PurePosixPath(name)
                if (rel.suffix not in (".cpp", ".cc") or rel.is_absolute() or ".." in rel.parts
                        or not re.fullmatch(r"[\w./-]+", name) or rel.as_posix() != name):
                    raise ValueError(f"{patch.name}: invalid source path {name}")
                if name in owners:
                    raise ValueError(f"{name} is already handled by {owners[name]}")
                original = (source / name).resolve()
                if not original.is_relative_to(source) or not original.is_file():
                    raise ValueError(f"{patch.name}: missing Krita source {name}")
                owners[name] = patch.stem
                dest = stage / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(original.read_bytes())

            result = subprocess.run(["git", "-c", "core.autocrlf=false", "apply", "--whitespace=nowarn", "-"], input=diff,
                                    env=env, cwd=stage, stderr=subprocess.PIPE)
            if result.returncode:
                raise ValueError(f"{patch.name}: {result.stderr.decode('utf-8', errors='replace').strip()}")
        if not owners:
            raise ValueError(f"No integration patches under {hooks}")
        for name in owners:
            if not (stage / name).is_file() or (stage / name).read_bytes() == (source / name).read_bytes():
                raise ValueError(f"{owners[name]}: patch did not modify {name}")
        if output is not None:
            for name in owners:
                dest = output / name
                if not dest.resolve().is_relative_to(output):
                    raise ValueError(f"Unexpected build path: {dest}")
                if dest.is_file() and dest.read_bytes() == (stage / name).read_bytes():
                    continue  # Preserve Ninja's incremental build.
                dest.parent.mkdir(parents=True, exist_ok=True)
                (stage / name).replace(dest)
    return owners


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Generate CMake inputs. Omit for a dry run.")
    args = parser.parse_args()
    try:
        targets = {p.stem for p in HOOKS.glob("*.patch")}
        if targets != TARGETS:
            raise ValueError(f"Check integration patches for: {sorted(TARGETS ^ targets)}")
        files = materialize(SOURCE, HOOKS, args.output)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    if args.output:
        for name, target in files.items():
            print(f"{target}|{name}")
    else:
        print(f"Verified {len(files)} integration points in {len(set(files.values()))} Krita targets")


if __name__ == "__main__":
    main()
