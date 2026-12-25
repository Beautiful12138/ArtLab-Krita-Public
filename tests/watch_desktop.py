"""Interactive desktop checks in a disposable, PID-verified foreground process."""
import argparse
import base64
from ctypes import wintypes as wt
from pathlib import Path
import time
from uuid import uuid4

from PIL import ImageChops

from artlab.session.config import project_executable
from artlab.session.foreground import _client
from tests.foreground import ROOT, cli, window
from tests.foreground_takeover import (
    check_owner, click, connected_blank, keypress, main_window, mark_in, mask_for,
    viewer_point, viewer_scale, viewer_state, wait_frame, watching,
)
from tests.native.test_e2e_krita import checked, function, message, user


def exercise(exe, with_reference):
    root = ROOT / "build/tests" / ("watch-desktop-" + uuid4().hex[:10])
    root.mkdir(parents=True)
    print(exe, root, flush=True)
    with window(exe, root) as (run, proc):
        hwnd = main_window(proc)
        scale = viewer_scale(hwnd)

        def wait(name, predicate):
            return wait_frame(proc, hwnd, predicate, name, save=root / (name + ".png"))

        wait("waiting", lambda f: watching(hwnd, f, "#90909c"))
        bound = cli("foreground", "--action", "new", "--run-id", run, "--name", "Desktop",
                    "--width", "480", "--height", "320")
        assert bound["pid"] == proc.pid
        client = _client(run, 15)

        def call(method, **params):
            return client.call(method, dict(binding=bound["binding"], **params))

        blank = connected_blank(proc, hwnd, call, root / "connected.png")
        before = viewer_state(call)
        keypress(proc, hwnd, 0x2e, 0x153)
        assert before == viewer_state(call)
        if with_reference:
            reference = root / "reference" / "blank.png"
            reference.parent.mkdir()
            reference.write_bytes(base64.b64decode(call("canvas.observe")["base64"]))
        call("document.save", path=str(root / "desktop.kra"))
        ink = call("layer.create", name="Ink")["layer"]["uuid"]
        pen = dict(dispatch_mode="engine_stroke", preset_name="b) Basic-5 Size", size=16, target_uuid=ink)

        def stroke(color):
            call("input.stroke", **pen, color=color, points=[dict(x=236, y=160), dict(x=244, y=160)])

        def top(right, y):
            click(proc, hwnd, *viewer_point(hwnd, blank, right, y))

        def held(vk, scan, pressed):
            check_owner(proc, hwnd)
            message(hwnd, 0x100 if pressed else 0x101, vk,
                    (1 if pressed else 0xC0000001) | (scan << 16))

        stroke("#B42343")
        red = wait("stroke", mark_in)
        point = mark_in(red)[:2]
        assert mask_for(red.crop((int(.75 * red.width), red.height - round(85 * scale),
                                  red.width, red.height - round(36 * scale))), "#B42343").getbbox()
        if with_reference:
            top(72, -18)
        else:
            # Without a reference the first menu action should pin today's draft.
            top(339, 28)
            top(398, 76)
        time.sleep(.15)
        stroke("#0869D3")
        blue = wait("second", lambda f: mark_in(f, "#0869D3"))
        pixels = call("canvas.observe")["base64"]
        actual = viewer_state(call)
        peeks = [(0x42, 0x30, "previous", lambda f: mark_in(f))]
        if with_reference:
            peeks.append((0x52, 0x13, "reference", lambda f: min(f.getpixel(point)) > 248))
        for vk, scan, name, visible in peeks:
            held(vk, scan, True)
            wait(name, visible)
            held(vk, scan, False)
            wait(name + "-back", lambda f: mark_in(f, "#0869D3"))
        top(72, -18)
        wait("snapshot", lambda f: mask_for(f.crop((0, 120, f.width // 2, f.height // 2)),
             "#f8f7ff", 2).histogram()[255] > 140)
        top(339, 28)
        top(390, 255)

        def both_versions(frame):
            y1, y2 = frame.height // 3, frame.height * 2 // 3
            middle = point[0]
            left = frame.crop((0, y1, middle, y2))
            right = frame.crop((middle, y1, middle * 2, y2))
            return (mask_for(left, "#B42343").getbbox() and mask_for(right, "#0869D3").getbbox()
                    and not mask_for(left, "#0869D3").getbbox() and not mask_for(right, "#B42343").getbbox())

        wait("side-by-side", both_versions)
        keypress(proc, hwnd, 0x1b, 1)
        wait("single", lambda f: mark_in(f, "#0869D3"))
        if not with_reference:
            # Selecting the layout directly must prefer our snapshot over a missing reference.
            stroke("#0869D3")
            wait("latest", lambda f: mark_in(f, "#0869D3"))
            actual = viewer_state(call)
            pixels = call("canvas.observe")["base64"]
            top(339, 28)
            top(390, 255)
            wait("snapshot-by-default", both_versions)
            keypress(proc, hwnd, 0x1b, 1)
        for key, scan in ((0x50, 0x19), (0x43, 0x2e), (0x48, 0x23)):
            keypress(proc, hwnd, key, scan)
        wait("effects", lambda f: f.getpixel(point) != blue.getpixel(point))
        keypress(proc, hwnd, 0x09, 0x0f)
        wait("pure", lambda f: watching(hwnd, f) and mark_in(f, "#0869D3") and
             abs(mark_in(f, "#0869D3")[0] - f.width / 2) < 5)
        keypress(proc, hwnd, 0x09, 0x0f)
        wait("restored", lambda f: watching(hwnd, f, "#66d5b1"))
        click(proc, hwnd, round(80 * scale), blank.height - round(18 * scale))
        wait("stats", lambda f: ImageChops.difference(f.crop((0, 180, 330, 440)),
             blue.crop((0, 180, 330, 440))).convert("L").point(lambda v: 255 if v > 30 else 0)
             .histogram()[255] > 10000)
        assert viewer_state(call) == actual and call("canvas.observe")["base64"] == pixels
        # A statistics panel must never count as a blocking menu for the painter.
        stroke("#4B9352")
        keypress(proc, hwnd, 0x1b, 1)
        for key, scan in ((0x50, 0x19), (0x43, 0x2e), (0x48, 0x23)):
            keypress(proc, hwnd, key, scan)
        call("foreground.control", action="detach")
        finished = wait("finished", lambda f: watching(hwnd, f, "#b6adff") and mark_in(f, "#4B9352"))
        keypress(proc, hwnd, 0x2e, 0x153)
        time.sleep(.15)
        wait("read-only", lambda f: watching(hwnd, f, "#b6adff") and mark_in(f, "#4B9352"))
        top(72, 28)
        wait("editor", lambda f: f.size == finished.size and not watching(hwnd, f))
        print("Verified local comparison, statistics, display-only input and final frame", flush=True)


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("--exe", type=Path)
    args.add_argument("--no-reference", action="store_true")
    options = args.parse_args()
    checked(function(user, "SetThreadDpiAwarenessContext", wt.HANDLE, wt.HANDLE)(-4))
    exercise(options.exe.resolve() if options.exe else project_executable(ROOT), not options.no_reference)
