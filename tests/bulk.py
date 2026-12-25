"""Check the three bulk CLI commands against a disposable Krita painting."""

import argparse
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

from PIL import Image

from tests.tile_history import DEV, ROOT, pen, session


def cli(*args):
    env = os.environ.copy()
    env.pop("KRITA_AGENT_ENDPOINT", None)
    result = subprocess.run([sys.executable, "-B", ROOT / "tools/studio.py", *args],
                            env=env, cwd=ROOT, capture_output=True, timeout=210)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def pixels(source):
    with Image.open(source) as image:
        return image.convert("RGBA").tobytes()


def exercise(exe):
    folder = ROOT / "build/tests" / ("bulk-" + uuid4().hex[:10])
    folder.mkdir(parents=True)
    print(exe, folder, flush=True)
    projections = []
    with session(exe, folder) as k:
        doc = k.call("doc_create", width=192, height=96)["document"]
        path = Path(doc["history"]["path"])
        assert doc["history"]["enabled"] and path.parent == folder
        route = ("--instance-id", k.instance, "--session-id", k.launch["session_id"])
        k.call("observe_canvas")
        projections.append(pixels(BytesIO(k.images[0])))
        for name, y in [("Ink", 24), ("线条", 72)]:
            k.call("layer_create", name=name, placement="top")
            k.call("stroke", **pen(name, 17, "#72453C", (10, y), (180, y)))
            k.call("observe_canvas")
            projections.append(pixels(BytesIO(k.images[0])))
        before = k.call("doc_info")
        merged = cli("export-batch", folder / "merged", *route)
        assert merged["completed"] == 1 and pixels(merged["files"][0]["path"]) == projections[-1]
        output = cli("export-batch", folder / "layers", *route, "--layers", "Ink", "线条", "--sizes", "192", "64")
        assert output["completed"] == 4
        for row in output["files"]:
            with Image.open(row["path"]) as image:
                assert image.size == (row["width"], row["height"])
                assert image.convert("RGBA").getpixel((0, 0))[3] == 0
            if row["width"] == 192:
                k.call("observe_canvas", layer_name=row["layer"])
                assert pixels(row["path"]) == pixels(BytesIO(k.images[0]))
            else:
                assert (row["width"], row["height"]) == (64, 32)
        assert before == k.call("doc_info")
        k.call("doc_save", path=str(folder / "source.kra"))
        k.call("doc_close")
    print("Composite and two layers exported, source document unchanged", flush=True)
    digest = sha256(path.read_bytes()).digest()
    stats = cli("history-analyze", path)
    assert stats["events"] == 5 and stats["strokes"] == 2 and stats["complete"]
    assert stats["presets"] == {"b) Basic-5 Size": 2}
    assert {r["name"] for r in stats["layers"] if r["strokes"]} == {"Ink", "线条"}
    restored = cli("history-export", path, folder / "steps", "--steps", "0,2-4,4", "--exe", exe)
    assert restored["completed"] == 4
    for row in restored["files"]:
        assert pixels(row["path"]) == projections[row["step"] // 2]
    assert list(folder.rglob("*.artlab")) == [path] and sha256(path.read_bytes()).digest() == digest
    print("History counts, native PNGs and source integrity OK", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, default=DEV)
    exercise(parser.parse_args().exe.resolve())
