"""Native CLI paint acceptance in disposable offscreen and foreground sessions."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4

from artlab.adapters.cli import run as run_cli
from artlab.painting.paint_file import paint_file
from artlab.painting.tools import PaintingTools
from artlab.protocol.messages import RpcError
from artlab.recording.tile_history import read_history
from artlab.session.config import Config
from artlab.session.foreground import execute
from tests.foreground import ROOT, window
from tests.tile_history import DEV, session


SIZE = dict(name="Twin", width=296, height=208)


def mark(i, color):
    return dict(preset_name="b) Basic-5 Size", size=4, color=color,
                points=[dict(x=8 + 7 * (i % 40), y=8 + 7 * (i // 40))])


def write_file(path, *operations):
    path.write_text(json.dumps(dict(version=1, operations=operations)), encoding="utf8")


def draw_layers(exe, folder, cli):
    path = folder / "layers.json"
    write_file(path, dict(target_layer="Ink", strokes=[mark(i, "#312841") for i in range(513)]),
               dict(target_layer="Accent", strokes=[mark(i, "#DB7037") for i in range(513, 1001)]))
    with session(exe, folder) as k:
        def observe():
            k.call("observe_canvas")
            return k.images[0]

        doc = k.call("doc_create", **SIZE)["document"]
        assert doc["history"]["enabled"]
        archive = Path(doc["history"]["path"])
        for name in ("Ink", "Accent"):
            k.call("layer_create", name=name, placement="top")
        before = observe()
        program = [cli] if cli else [sys.executable, "-B", ROOT / "tools/studio.py"]
        endpoint = "pipe://krita-agent-" + k.instance
        result = subprocess.run([*program, "--instance-id", k.instance, "--endpoint", endpoint, "paint", path,
                                 "--session-id", k.launch["session_id"], "--progress"],
                                capture_output=True, encoding="utf8", timeout=480)
        assert result.returncode == 0, result.stderr
        report = json.loads(result.stdout)
        assert report == dict(ok=True, operations=2, requested=1001, completed=1001, batches=9)
        traces = [json.loads(line) for line in result.stderr.splitlines()]
        assert [t["completed"] for t in traces] == [128, 256, 384, 512, 513, 641, 769, 897, 1001]
        (folder / "progress.jsonl").write_text(result.stderr, encoding="utf8")
        print(report, flush=True)
        painted = observe()
        assert painted != before
        (folder / "painted.png").write_bytes(painted)
        saved = folder / "painted.kra"
        k.call("doc_save", path=str(saved))
        assert k.call("undo")["undone"] == 1
        undone = observe()
        assert undone != painted
        assert k.call("redo")["redone"] == 1 and observe() == painted
        k.call("doc_close", force=True)
        with read_history(archive) as (db, _, complete):
            assert complete
            assert db.execute("SELECT count(*) FROM event WHERE method='input.stroke'").fetchone() == (1001,)
        for step, expected in ((1003, painted), (1004, undone), (1005, painted)):
            k.call("doc_open", path=str(archive), history_step=step)
            assert observe() == expected, step
            k.call("doc_close", force=True)
        k.call("doc_open", path=str(saved))
        assert observe() == painted
        k.call("doc_close", force=True)
        print("KRA and history steps 1003, 1004 and 1005 match", flush=True)

        def twin():
            info = k.call("doc_create", **SIZE)["document"]
            for name in ("Ink", "Accent"):
                k.call("layer_create", name=name, placement="top")
            return info["name"]

        original_name = twin()

        # A different client opens a document with the very same name and
        # layer after the first batch. The first guarded stroke must fail.
        def switch(event):
            assert event["completed"] == 128
            assert twin() == original_name
            assert observe() == before

        with closing(PaintingTools(Config.load(k.instance, endpoint=endpoint))) as tools:
            try:
                paint_file(tools, path, session_id=k.launch["session_id"], progress=switch)
            except RpcError as exc:
                assert exc.code == -32004 and "document has changed" in str(exc), exc.as_dict()
                assert exc.data["completed"] == exc.data["stroke_index"] == 128
            else:
                raise AssertionError("Paint file crossed the document boundary")
        assert observe() == before
        print("Cross-client document change stopped at 128 strokes", flush=True)

        # Replacing the layer leaves the document generation and name intact.
        def replace_layer(event):
            assert event["completed"] == 128
            previous = next(n for n in k.call("layer_list")["layers"] if n["name"] == "Ink")
            k.call("layer_delete", name="Ink")
            current = k.call("layer_create", name="Ink", placement="top")["layer"]
            assert current["uuid"] != previous["uuid"] and observe() == before

        with closing(PaintingTools(Config.load(k.instance, endpoint=endpoint))) as tools:
            try:
                paint_file(tools, path, session_id=k.launch["session_id"], progress=replace_layer)
            except RpcError as exc:
                assert exc.code == -32004 and "layer has changed" in str(exc), exc.as_dict()
                assert exc.data["completed"] == exc.data["stroke_index"] == 128
            else:
                raise AssertionError("Paint file crossed the layer boundary")
        assert observe() == before
        print("Cross-client same-name layer replacement stopped at 128 strokes", flush=True)


def pause(exe, folder):
    with window(exe, folder) as (run_id, proc):
        bound = execute("foreground.control", dict(action="new", run_id=run_id, **SIZE), 60)
        assert bound["pid"] == proc.pid and bound["run_id"] == run_id
        binding = bound["binding"]

        def call(method, **kwargs):
            return execute(method, kwargs | dict(binding=binding), 60)

        uid = call("layer.create", name="Ink")["layer"]["uuid"]
        ref = call("canvas.study", remember=True)["reference_id"]
        path = folder / "stop.json"
        write_file(path, dict(target_uuid=uid, strokes=[mark(i, "#296575") for i in range(512)]))
        with ThreadPoolExecutor(max_workers=1) as worker:
            pending = worker.submit(run_cli, ["paint", str(path), "--binding", binding])
            deadline = time.monotonic() + 30
            while not call("canvas.study", compare_to=ref, max_side=64)["changed_pixels"]:
                if pending.done():
                    raise AssertionError(pending.result())
                assert time.monotonic() < deadline
                time.sleep(.01)
            assert call("foreground.control", action="pause")["paused"]
            try:
                pending.result(timeout=30)
            except RpcError as exc:
                assert exc.code == -32004 and exc.data["phase"] == "stroke", exc.as_dict()
                completed = exc.data["completed"]
                assert 0 < completed < 512 and exc.data["stroke_index"] == completed
            else:
                raise AssertionError("Paint file did not stop")
        frozen = call("canvas.observe")["base64"]
        time.sleep(.25)
        assert call("canvas.observe")["base64"] == frozen
        print(f"Foreground paused after {completed} of 512 strokes", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, default=DEV)
    parser.add_argument("--cli", type=Path)
    parser.add_argument("--mode", choices=("both", "offscreen", "foreground"), default="both")
    args = parser.parse_args()
    folder = ROOT / "build/tests" / ("paint-file-" + uuid4().hex[:10])
    folder.mkdir(parents=True)
    exe = args.exe.resolve(strict=True)
    print(exe, folder, flush=True)
    if args.mode != "offscreen":
        pause(exe, folder)
    if args.mode != "foreground":
        draw_layers(exe, folder, args.cli.resolve(strict=True) if args.cli else None)
