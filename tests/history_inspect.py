"""Exercise live and closed history inspection in real, isolated development sessions."""

import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4

from PIL import Image, ImageChops

from artlab.recording.tile_history import frame_at
from tests.tile_history import DEV, ROOT, session


def projection(k):
    k.call("observe_canvas")
    with Image.open(BytesIO(k.images[0])) as source:
        return source.convert("RGBA")


def inspect_live(k, path, folder):
    k.call("layer_create", name="Ink", placement="top")
    k.call("selection_polygon", feather=4, points=[dict(x=x, y=y) for x, y in ((10, 9), (190, 90), (13, 112))])
    original = projection(k)
    strokes = [dict(preset_name="b) Basic-5 Size", size=20, color=color,
                    points=[dict(x=x, y=y) for x in (7, 197)])
               for y, color in ((38, "#FFA034"), (72, "#223466"))]
    k.call("stroke_batch", strokes=strokes, target_layer="Ink")
    painted = projection(k)
    info = k.call("doc_info")
    args = dict(path=str(path), history_allow_incomplete=True)
    deadline = time.monotonic() + 15
    while True:
        result = k.call("history_inspect", **args, limit=1, method="input.stroke")
        if result["latest_step"] == 4:
            break
        assert time.monotonic() < deadline, result
        time.sleep(.05)
    assert result["version"] == 7 and not result["complete"]
    assert result["events"][0]["step"] == 3 and result["next_step"] == 4
    assert frame_at(path, 2, allow_incomplete=True).alpha_tiles
    second = k.call("history_inspect", **args, method="input.stroke", from_step=result["next_step"])
    assert second["next_step"] is None and [event["step"] for event in second["events"]] == [4]
    compared = k.call("history_inspect", **args, history_step=4, compare_to=2)
    (folder / "panels.png").write_bytes(k.images[0])
    board = Image.open(BytesIO(k.images[0])).convert("RGBA")
    canvas = compared["canvas"]
    assert [p["source"] for p in canvas["panels"]] == ["before", "current", "difference"]
    for panel, target in zip(canvas["panels"][:2], (original, painted), strict=True):
        r = panel["rect"]
        sample = board.crop((r["x"], r["y"], r["x"] + r["width"], r["y"] + r["height"]))
        assert sample.size == target.size and sample.tobytes() == target.tobytes()
    delta = ImageChops.difference(original, painted)
    x, y, right, bottom = delta.getbbox(alpha_only=False)
    assert canvas["changed_bounds"] == dict(x=x, y=y, width=right-x, height=bottom-y)
    r, g, b, a = delta.split()
    maximum = ImageChops.lighter(ImageChops.lighter(r, g), ImageChops.lighter(b, a))
    assert canvas["changed_pixels"] == original.width * original.height - maximum.histogram()[0] > 0
    assert k.call("doc_info") == info and projection(k).tobytes() == painted.tobytes()
    print("Live comparison", canvas["changed_pixels"], canvas["changed_bounds"], flush=True)
    return painted


def exercise(exe):
    folder = ROOT / "build/tests" / ("history-inspect-" + uuid4().hex[:10])
    folder.mkdir(parents=True)
    print(exe, folder, flush=True)
    with session(exe, folder) as k:
        doc = k.call("doc_create", width=210, height=125)["document"]
        path = Path(doc["history"]["path"])
        assert doc["history"]["enabled"] and path.parent == folder
        painted = inspect_live(k, path, folder)
        k.call("doc_close", force=True)
        assert k.call("history_inspect", path=str(path))["complete"]
    digest = sha256(path.read_bytes()).digest()
    output = folder / "thumbnail.png"
    command = [sys.executable, "-B", ROOT / "tools/studio.py", "history-inspect", path,
               "--history-step", "4", "--out-image", output, "--exe", exe]
    # Exercise the public CLI without the fixture's injected Qt/DLL search paths.
    result = subprocess.run(command, cwd=ROOT, capture_output=True, timeout=180)
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["complete"] and report["history_step"] == 4
    with Image.open(output) as image:
        assert image.convert("RGBA").tobytes() == painted.tobytes()
    assert list(folder.glob("*.artlab")) == [path]
    assert sha256(path.read_bytes()).digest() == digest
    print("Closed archive, source integrity and CLI thumbnail OK", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, default=DEV)
    exercise(parser.parse_args().exe.resolve())
