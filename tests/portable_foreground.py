"""Check a packaged window, its two clients and a mid-export pause on Windows."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import time
from unittest.mock import patch
from uuid import uuid4

from PIL import Image

from tests.foreground import ROOT, window
from tests.portable_client import isolated_environment, mcp


def check(package):
    folder = ROOT / "build/tests" / ("portable-window-" + uuid4().hex[:10])
    folder.mkdir(parents=True)
    print(package, folder, flush=True)
    binary = package / "bin"
    env = isolated_environment(folder)
    opts = dict(cwd=folder, env=env, creationflags=subprocess.CREATE_NO_WINDOW)
    cli = binary / "artlab-krita.exe"
    with patch.dict(os.environ, env, clear=True), window(binary / "krita.exe", folder) as (run, proc), \
            mcp([binary / "artlab-krita-mcp.exe"], folder, opts) as call:
        info = json.loads(subprocess.check_output([cli, "doctor"], timeout=30, **opts))
        instance, = [item for item in info["foreground"] if item["run_id"] == run]
        assert instance["pid"] == proc.pid and instance["artlab_capabilities"]["foreground_binding"]
        current = call("foreground", action="new", run_id=run, name="Ink", width=320, height=200)
        assert current["pid"] == proc.pid and current["history"]["enabled"]
        binding = current["binding"]
        uid = call("layer_create", binding=binding, name="Ink", placement="top")["layer"]["uuid"]
        example = package / "skills/artlab-paint/examples/ink.json"
        sample = json.loads(example.read_bytes())
        operation, = sample["operations"]
        assert operation.pop("target_layer") == "Ink"
        operation["target_uuid"] = uid
        plan = folder / "试笔.json"
        plan.write_text(json.dumps(sample), encoding="utf-8")
        painted = subprocess.check_output([cli, "paint", plan, "--binding", binding], timeout=60, **opts)
        assert json.loads(painted)["completed"] == 2
        call("observe_canvas", binding=binding)
        before = call.png
        output = folder / "输出"
        sizes = [320, *range(1024, 1040)]
        command = [cli, "export-batch", output, "--binding", binding, "--sizes", *map(str, sizes)]
        with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, **opts) as export:
            try:
                deadline = time.monotonic() + 45
                while not (output / "canvas-320.png").exists():
                    if export.poll() is not None or time.monotonic() >= deadline:
                        raise AssertionError("Export did not produce the first image")
                    time.sleep(.002)
                assert call("foreground", action="pause", binding=binding)["paused"]
                _, errors = export.communicate(timeout=30)
            finally:
                if export.poll() is None:
                    export.kill()
        assert export.returncode == 1, errors
        error = json.loads(errors)["error"]
        assert error["code"] == -32004 and "Foreground editing stopped" in error["message"], error
        data = error["data"]
        count = data["completed"]
        assert 0 < count < len(sizes)
        assert sorted(Path(row["path"]) for row in data["files"]) == sorted(output.iterdir())
        assert [row["width"] for row in data["files"]] == sizes[:count]
        for row in data["files"]:
            with Image.open(row["path"]) as image:
                image.verify()
        call("observe_canvas", binding=binding)
        assert call.png == before
        print(f"Packaged foreground paint OK. Paused after {count}/{len(sizes)} PNGs. Canvas unchanged.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    check(parser.parse_args().package.resolve(strict=True))
