"""Real, disposable MCP and foreground checks for ordered painting actions."""

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import time
from uuid import uuid4

from artlab.adapters.cli import run as cli
from artlab.protocol.messages import RpcError
from artlab.recording.call_log import read_log
from artlab.recording.tile_history import frames
from artlab.session.foreground import execute
from tests.foreground import ROOT, window
from tests.selection_edges import refuse
from tests.study import SIZE, decode, panels
from tests.tile_history import DEV, compare, session


EXAMPLE = ROOT / ".agents/skills/artlab-paint/examples/sequence.json"
OPS = json.loads(EXAMPLE.read_text(encoding="utf-8"))
SAMPLES = [dict(x=96, y=y) for y in (24, 64, 110)]


def check_panels(reply, png):
    a, b = panels(reply, png)
    assert a.getpixel((96, 64)) == (242, 163, 68, 255)
    assert b.getpixel((96, 64)) == (83, 219, 204, 255)
    assert a.getpixel((96, 24)) == b.getpixel((96, 24))
    assert a.getpixel((96, 110))[3] == b.getpixel((96, 110))[3] == 0
    assert a.getpixel((48, 51)) != b.getpixel((48, 51))
    return a, b


def offscreen(exe, folder):
    with session(exe, folder) as k:
        sid = k.launch["session_id"]
        k.call("doc_create", **SIZE)
        log = k.call("call_log", action="start", session_id=sid)
        path, history = Path(log["path"]), Path(log["history_path"])
        result = k.call("paint_sequence", session_id=sid, operations=OPS + [dict(op="create", name="Forbidden")])
        assert result["reviewed"] and result["next_index"] == len(OPS) and result["remaining"] == 1
        assert result["completed"] == 10 and result["strokes_completed"] == 4, result
        png, = k.images
        (folder / "alternatives.png").write_bytes(png)
        a, b = check_panels(result["canvas"], png)
        assert "base64" not in str(result)
        row, = read_log(path)["calls"]
        assert (row["first_step"], row["last_step"], row["completed"], row["remaining"]) == (1, 10, 10, 1), row
        assert not any(s in path.read_text() for s in ("Forbidden", "Base", "points", "iVBOR", "base64", "binding"))
        info = k.call("doc_info")
        assert "Forbidden" not in {layer["name"] for layer in info["layers"]}
        assert not next(layer for layer in info["layers"] if layer["name"] == "A")["visible"]
        crop = dict(x=70, y=22, width=52, height=56)
        view = k.call("study_canvas", views=[dict(crop_rect=crop, layers=["A", "Base"]),
                                              dict(crop_rect=crop, layers=["B", "Base"])])
        assert panels(view, k.images[0]) == [image.crop((70, 22, 122, 78)) for image in (a, b)]
        assert k.call("doc_info") == info
        saved = folder / "layers.kra"
        k.call("doc_save", path=str(saved), copy_only=True)
        k.call("layer_create", name="Empty", placement="top")
        k.call("layer_update", name="Base", visible=False, opacity=.2)
        k.call("selection_alpha", name="Base")
        soft = k.call("selection_info", samples=SAMPLES)
        assert soft["values"] == [128, 255, 0], soft
        refuse(k.call, "selection_alpha", name="Empty")
        refuse(k.call, "paint_sequence", session_id=sid, operations=[dict(op="clear")])
        assert k.call("selection_info", samples=SAMPLES) == soft
        assert k.call("undo")["undone"] == 1 and not k.call("selection_info")["active"]
        assert k.call("redo")["redone"] == 1 and k.call("selection_info", samples=SAMPLES) == soft
        k.call("paint_sequence", session_id=sid, allow_selection_change=True, operations=[
            dict(op="rectangle", rect=dict(x=80, y=45, width=32, height=40)),
            dict(op="polygon", mode="intersect", points=[dict(x=x, y=y) for x, y in [(75, 45), (120, 45), (96, 95)]]),
            dict(op="alpha", target_layer="Base", mode="intersect", feather=1),
            dict(op="update", target_layer="Base", visible=True, opacity=1)])
        assert k.call("selection_info", samples=SAMPLES)["values"] == [0, 255, 0]
        k.call("doc_close", force=True)
        states = list(frames(history))
        assert len(states) == 20, [s.metadata["method"] for s in states]
        assert states[4].metadata["method"] == states[13].metadata["method"] == "selection.alpha"
        compare(states[10], saved)
        for at in (4, 10, 13, 14, 15):
            k.call("doc_open", path=str(history), history_step=at)
            selection = k.call("selection_info", samples=SAMPLES)
            if at in (4, 13, 15):
                assert selection == soft
            else:
                assert not selection["active"]
            if at == 10:
                restored = k.call("study_canvas", **OPS[-1]["study"])
                assert check_panels(restored, k.images[0]) == (a, b)
            k.call("doc_close", force=True)
        print("MCP, A/B, selection, undo, layered history and call log OK", flush=True)


def foreground(exe, folder):
    with window(exe, folder) as (run, proc):
        bound = execute("foreground.control", dict(action="new", run_id=run, **SIZE), 60)
        assert bound["pid"] == proc.pid
        binding = bound["binding"]
        target = ["paint-sequence", "--binding", binding]
        preview = folder / "foreground.png"
        result = cli([*target, "--operations-file", str(EXAMPLE), "--out-image", str(preview)])
        check_panels(result["preview"], preview.read_bytes())
        assert result["remaining"] == 0 and result["completed"] == 10
        layer = result["created"]["Base"]

        def call(method, **params):
            return execute(method, dict(binding=binding, **params), 60)

        call("selection.alpha", target_uuid=layer)
        assert call("selection.info", samples=SAMPLES)["values"] == [128, 255, 0]
        call("selection.clear")
        before = call("canvas.study", remember=True)["reference_id"]
        marks = [dict(preset_name="b) Basic-5 Size", size=3, color="#111111", points=[dict(x=16+i, y=112)])
                 for i in range(126)]
        ops = [dict(op="paint", target_uuid=layer, strokes=marks), dict(op="create", name="Forbidden")]
        with ThreadPoolExecutor(max_workers=1) as pool:
            job = pool.submit(cli, [*target, "--operations", json.dumps(ops)])
            deadline = time.monotonic() + 25
            while not call("canvas.study", compare_to=before, max_side=32)["changed_pixels"]:
                if job.done():
                    raise AssertionError(job.result())
                assert time.monotonic() < deadline
                time.sleep(.01)
            assert call("foreground.control", action="pause")["paused"]
            try:
                job.result(timeout=30)
            except RpcError as error:
                assert error.code == -32004 and 0 < error.data["completed"] < len(marks), error.as_dict()
                assert error.data["stroke_index"] == error.data["completed"]
                print("Foreground stopped at", error.data["completed"], "confirmed marks", flush=True)
            else:
                raise AssertionError("Pause did not stop the sequence")
        frozen = call("canvas.observe")
        try:
            cli([*target, "--operations", json.dumps(ops)])
        except RpcError as error:
            assert error.code == -32004 and error.data["completed"] == 0
        else:
            raise AssertionError("Paused binding accepted new paint")
        assert "Forbidden" not in {item["name"] for item in call("document.info")["layers"]}
        assert decode_bytes(frozen) == decode_bytes(call("canvas.observe"))


def decode_bytes(response):
    return decode(base64.b64decode(response["base64"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, default=DEV)
    parser.add_argument("--mode", choices=["offscreen", "foreground", "both"], default="both")
    args = parser.parse_args()
    root = ROOT / "build/tests" / ("sequence-" + uuid4().hex[:10])
    root.mkdir(parents=True)
    print(args.exe.resolve(), root, flush=True)
    for test in (offscreen, foreground):
        if args.mode in ("both", test.__name__):
            test(args.exe.resolve(), root)
