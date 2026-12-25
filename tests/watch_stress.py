"""Windows, run from the repository root: python -B tests/watch_stress.py [--exe PATH].

Two disposable foreground processes, one at a time. Only the second receives
mouse messages, exclusively on its verified HWND. Neither moves the pointer.
Reported preview latencies include PrintWindow, frame polling and detection.
"""
import argparse
import base64
import ctypes
from ctypes import wintypes as wt
import hashlib
import io
import json
import os
from pathlib import Path
from statistics import median, quantiles
import sys
import time
from unittest.mock import patch
from uuid import uuid4

from PIL import Image, ImageColor

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from artlab.protocol.messages import RpcError
from artlab.session.config import project_executable
from artlab.session.foreground import _client
from tests.foreground import cli, window
from tests.foreground_takeover import (
    click, connected_blank, layer_controls, main_window, mark_in, viewer_state, wait_frame, watching,
)
from tests.native.test_e2e_krita import checked, close, function, kernel, open_process, user

SIZE = (2000, 1500)
RED, GOLD, GREEN, BLUE, VIOLET = "#B42343", "#D88414", "#087B65", "#0869D3", "#6A3DB8"
MARKS = {RED: (800, 680), GOLD: (1200, 680), GREEN: (1200, 820), BLUE: (800, 820), VIOLET: (1000, 750)}


def memory_mib(pid):
    class Counters(ctypes.Structure):  # PROCESS_MEMORY_COUNTERS
        _fields_ = [("cb", wt.DWORD), ("faults", wt.DWORD), ("peak", ctypes.c_size_t),
                    ("current", ctypes.c_size_t), ("unused", ctypes.c_size_t * 6)]

    read = function(kernel, "K32GetProcessMemoryInfo", wt.BOOL, wt.HANDLE, ctypes.POINTER(Counters), wt.DWORD)
    handle = checked(open_process(0x0410, False, pid))
    try:
        data = Counters(cb=ctypes.sizeof(Counters))
        checked(read(handle, ctypes.byref(data), data.cb))
        return dict(working_set=round(data.current / 2**20, 1), process_peak=round(data.peak / 2**20, 1))
    finally:
        close(handle)


def exercise(exe, output, interactive):
    output.mkdir()
    with patch.dict(os.environ, ARTLAB_TILE_HISTORY_DIR=str(output)), window(exe, output) as (run, proc):
        bound = cli("foreground", "--action", "new", "--run-id", run, "--name", "Watch stress",
                    "--width", str(SIZE[0]), "--height", str(SIZE[1]))
        assert bound["pid"] == proc.pid and bound["run_id"] == run and bound["history"]["enabled"]
        client = _client(run, 15)
        hwnd = main_window(proc)
        metrics = dict(pid=proc.pid, busy_reads=0)

        def call(method, **params):
            deadline = time.monotonic() + 3
            while True:
                try:
                    return client.call(method, dict(binding=bound["binding"], **params))
                except RpcError as exc:
                    # Never replay an edit. Count transient projection waits on read-only queries.
                    if (method not in ("canvas.observe", "document.info", "selection.info")
                            or exc.code != -32004 or "busy" not in str(exc).lower() or time.monotonic() >= deadline):
                        raise
                    metrics["busy_reads"] += 1
                    time.sleep(.04)

        def create(name, **args):
            return call("layer.create", name=name, **args)["layer"]["uuid"]

        def stroke(layer, color, x, y, half=24, size=96):
            start = time.monotonic()
            call("input.stroke", target_uuid=layer, dispatch_mode="engine_stroke", preset_name="b) Basic-5 Size",
                 size=size, color=color, points=[dict(x=x-half, y=y), dict(x=x+half, y=y)])
            return (time.monotonic() - start) * 1000

        connected_blank(proc, hwnd, call, output / "connected.png")
        group = create("Guides", layer_type="group")
        for name, color in [("Sea", GREEN), ("Sun", GOLD)]:
            layer = create(name, placement="inside", reference_uuid=group)
            stroke(layer, color, *MARKS[color])
        # Preserve both markers. The transparency mask must stay attached
        # through hidden-group recompositions and contribute no separate eye.
        call("selection.rectangle", x=900, y=500, width=600, height=500, feather=8)
        call("layer.mask", target_uuid=group, action="create", mask_name="Window")
        call("selection.clear")
        ink = create("Ink", placement="above", reference_uuid=group)
        stroke(ink, RED, *MARKS[RED])
        before = viewer_state(call)
        layers = before[0]["layers"]
        assert layers[0]["uuid"] == ink and layers[0]["active"] and layers[1]["uuid"] == group, layers
        assert [row["parent_uuid"] for row in layers[2:4]] == [group, group], layers
        metrics["nodes"] = len(layers)

        def expect(label, *visible, timed=False):
            def matches(frame):
                return (watching(hwnd, frame, "#66d5b1")
                        and all(bool(mark_in(frame, c)) == (c in visible) for c in MARKS))

            start = time.monotonic()
            frame = wait_frame(proc, hwnd, matches, label)
            if timed:
                metrics[label + "_sample_ms"] = round((time.monotonic() - start) * 1000, 1)
            frame.save(output / (label + ".png"))
            return frame

        first = expect("initial", RED, GOLD, GREEN)
        metrics["initial_mib"] = memory_mib(proc.pid)
        eye, guides_eye, reset = layer_controls(hwnd, first)
        if interactive:
            click(proc, hwnd, *eye)
            expect("active_hidden", GOLD, GREEN)
            assert viewer_state(call) == before

        durations = []
        for block, sentinel in enumerate((BLUE, VIOLET)):
            for i in range(9):
                durations.append(stroke(ink, "#25506B", 1000, 250 + 780 * block + i * 27,
                                        half=510 + i * 25, size=16))
            durations.append(stroke(ink, sentinel, *MARKS[sentinel]))
            if block == 0:
                if interactive:
                    expect("painted_hidden", GOLD, GREEN)
                    click(proc, hwnd, *guides_eye)
                    blank = expect("both_hidden")
                    for c in (RED, GOLD, GREEN):
                        assert min(blank.getpixel(mark_in(first, c)[:2])) >= 248, c
                    click(proc, hwnd, *eye)
                    expect("revealed", RED, BLUE, timed=True)
                else:
                    expect("first_block", RED, BLUE, GOLD, GREEN)

        # With the lower group still hidden, the detached projection must
        # deliver the last stroke before any readback or reset can refresh it.
        expected = (RED, BLUE, VIOLET) if interactive else tuple(MARKS)
        expect("tail", *expected, timed=True)
        metrics["painted_mib"] = memory_mib(proc.pid)
        metrics.update(strokes=len(durations), stroke_median_ms=round(median(durations), 1),
                       stroke_p95_ms=round(quantiles(durations, n=20, method="inclusive")[-1], 1),
                       stroke_max_ms=round(max(durations), 1), stroke_total_ms=round(sum(durations), 1))
        after = viewer_state(call)
        assert before[:2] == after[:2] and after[2] == before[2] + len(durations), (before, after)

        metrics["queued_steps_added"] = after[2] - before[2]

        def digest(layer=None):
            result = call("canvas.observe", **({"layer_name": layer} if layer else {}))
            with Image.open(io.BytesIO(base64.b64decode(result["base64"]))) as png:
                image = png.convert("RGBA")
            assert image.size == SIZE
            if layer is None:
                for color, point in MARKS.items():
                    assert image.getpixel(point) == (*ImageColor.getrgb(color), 255), (color, point)
            return hashlib.sha256(image.tobytes()).hexdigest()

        metrics["rgba_sha256"] = {"canvas": digest(), **{name: digest(name) for name in ("Ink", "Sun", "Sea")}}
        if interactive:
            expect("settled", *expected)
            click(proc, hwnd, *reset)
            expect("restored", *MARKS)
            assert digest() == metrics["rgba_sha256"]["canvas"] and viewer_state(call) == after
        if interactive:
            # Replacing a hidden layer with a new one of the same name
            # must not transfer the visibility override to the new UUID.
            click(proc, hwnd, *eye)
            expect("before_replacement", GOLD, GREEN)
            call("layer.delete", target_uuid=ink)
            new_ink = create("Ink", placement="above", reference_uuid=group)
            assert new_ink != ink
            stroke(new_ink, RED, *MARKS[RED])
            expect("after_replacement", RED, GOLD, GREEN)
            click(proc, hwnd, *eye)
        start = time.monotonic()
        state = call("foreground.control", action="pause")
        while not state["takeover_ready"] and time.monotonic() - start < 5:
            time.sleep(.01)
            state = call("foreground.control", action="status")
        assert state["state"] == "paused" and state["takeover_ready"], state
        metrics["pause_ms"] = round((time.monotonic() - start) * 1000, 1)
        print(output.name, metrics, flush=True)
        return metrics


def main(exe):
    output = ROOT / "build/tests" / ("watch-stress-" + uuid4().hex[:10])
    output.mkdir(parents=True)
    print(exe, output, flush=True)
    control = exercise(exe, output / "control", False)
    watching_layers = exercise(exe, output / "overrides", True)
    report = dict(exe=str(exe), size=SIZE, control=control, overrides=watching_layers)
    (output / "checks.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    assert control["rgba_sha256"] == watching_layers["rgba_sha256"], report
    print("Identical full-resolution RGBA for the canvas and all three painted layers", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path)
    args = parser.parse_args()
    checked(function(user, "SetThreadDpiAwarenessContext", wt.HANDLE, wt.HANDLE)(-4))
    main(args.exe.resolve() if args.exe else project_executable(ROOT))
