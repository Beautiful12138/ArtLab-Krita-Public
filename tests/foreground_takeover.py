"""Windows acceptance test. From the repository root, run

.venv/Scripts/python.exe -B tests/foreground_takeover.py --exe build/T001/qt6/prefix/bin/krita.exe

Omit --exe to test the active package. The mouse messages go to the
new process's HWND only. Hover briefly over the test canvas, restoring the
pointer if it has not been moved by the user. --layer-click exercises the
viewer eye and then the native layer docker after takeover. It does not
move the pointer or raise the window.
--manual-clear tests a keyboard paint edit without moving the pointer.
"""
import argparse
import base64
from contextlib import contextmanager
import ctypes
from ctypes import wintypes as wt
import io
import json
from pathlib import Path
import sys
import time
from uuid import uuid4

from PIL import Image, ImageChops

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from artlab.protocol.messages import RpcError
from artlab.session.config import project_executable
from artlab.session.foreground import _client
from tests.foreground import cli, window
from tests.native.test_e2e_krita import (
    checked, client_rect, client_to_screen, coordinates, function, message, preview_image, user,
    visible_windows_for, window_pid,
)


def check_owner(proc, hwnd):
    pid = wt.DWORD()
    if proc.poll() is not None or not window_pid(hwnd, ctypes.byref(pid)) or pid.value != proc.pid:
        raise RuntimeError("Lost the disposable Krita window")


def mask_for(frame, color, tolerance=12):
    r, g, b = ImageChops.difference(frame, Image.new("RGB", frame.size, color)).split()
    return ImageChops.lighter(r, ImageChops.lighter(g, b)).point(lambda v: 255 if v <= tolerance else 0)


def mark_in(frame, color="#B42343"):
    width, height = frame.size
    # The magnifier, layer thumbnails, brush swash and recent colors can
    # all contain the same ink as the document, even with the layer hidden.
    region = width // 5, height // 3, width * 3 // 5, height * 2 // 3
    box = mask_for(frame.crop(region), color).getbbox()
    if box and 3 <= box[2] - box[0] <= width // 6 and 3 <= box[3] - box[1] <= height // 6:
        return region[0] + (box[0] + box[2]) // 2, region[1] + (box[1] + box[3]) // 2, box[2] - box[0]
    return None


def wait_frame(proc, main, condition, description, *, save=None):
    # Viewer projection and the native docker can trail the completed edit.
    deadline = time.monotonic() + 5
    while True:
        check_owner(proc, main)
        frame = preview_image(main, render_full=True)
        ready = condition(frame)
        if ready or time.monotonic() >= deadline:
            if save:
                frame.save(save)
            assert ready, f"{description} ({frame.size}, mark={mark_in(frame)}, screenshot={save})"
            return frame
        time.sleep(.06)


def main_window(proc, raise_window=False):
    candidates = []
    for hwnd in visible_windows_for(proc.pid):
        check_owner(proc, hwnd)
        rect = wt.RECT()
        checked(client_rect(hwnd, ctypes.byref(rect)))
        if rect.right >= 480 and rect.bottom >= 320:
            candidates.append((hwnd, rect.right, rect.bottom))
    if len(candidates) != 1:
        raise RuntimeError(f"Expected one visible test document window, got {candidates}")
    (main, _, _), = candidates
    check_owner(proc, main)
    # Keep the disposable window visible without taking keyboard focus.
    set_pos = function(user, "SetWindowPos", wt.BOOL, wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int,
                       ctypes.c_int, ctypes.c_int, wt.UINT)
    if raise_window:
        checked(set_pos(main, -1, 0, 0, 0, 0, 0x0013))  # HWND_TOPMOST / NOACTIVATE / NOMOVE / NOSIZE
    return main


def canvas_target(proc, raise_window):
    main = main_window(proc, raise_window)
    frame = wait_frame(proc, main, mark_in, "Cannot locate the test stroke")
    mark = mark_in(frame)
    x, y, _ = mark

    child_at = function(user, "ChildWindowFromPointEx", wt.HWND, wt.HWND, wt.POINT, wt.UINT)
    translate = function(user, "MapWindowPoints", ctypes.c_int, wt.HWND, wt.HWND, ctypes.POINTER(wt.POINT), wt.UINT)
    point = wt.POINT(x, y + min(frame.height // 12, 60))
    target = main
    while True:
        check_owner(proc, target)
        child = child_at(target, point, 7)  # Skip hidden, disabled and transparent children.
        if not child or child == target:
            break
        check_owner(proc, child)
        translate(target, child, ctypes.byref(point), 1)
        target = child
    bounds = wt.RECT()
    checked(client_rect(target, ctypes.byref(bounds)))
    if not (48 <= point.x < bounds.right - 48 and 0 <= point.y < bounds.bottom):
        raise RuntimeError("The test drag would leave the target client")
    return main, target, point.x, point.y, mark


def view_gestures(proc, main, canvas, x, y, mark):
    screen = wt.POINT(x, y)
    checked(client_to_screen(canvas, ctypes.byref(screen)))
    check_owner(proc, canvas)
    message(canvas, 0x020a, 120 << 16, coordinates(screen.x, screen.y))

    def enlarged(frame):
        current = mark_in(frame)
        return current and current[2] > mark[2]

    zoomed = mark_in(wait_frame(proc, main, enlarged, f"Wheel did not enlarge {mark}"))
    for kind, flags, dx in ((0x0207, 16, 0), (0x0200, 16, 30), (0x0208, 0, 30)):
        check_owner(proc, canvas)
        message(canvas, kind, flags, coordinates(x + dx, y))
        time.sleep(0.03)

    def shifted(frame):
        current = mark_in(frame)
        return current and current[0] - zoomed[0] >= 10 and abs(current[2] - zoomed[2]) <= 2

    moved = mark_in(wait_frame(proc, main, shifted, f"Middle drag did not pan {zoomed}"))
    print("Wheel zoom and middle-button pan", mark, zoomed, moved, flush=True)
    return moved


def keypress(proc, main, vk, scan):
    for kind, flags in ((0x0100, 1), (0x0101, 0xC0000001)):
        check_owner(proc, main)
        message(main, kind, vk, flags | (scan << 16))


@contextmanager
def hover(proc, hwnd, x, y):
    # A real Enter is required by the shortcut matcher. Qt can also cancel
    # a double-click when the physical pointer is away from the test point.
    cursor = function(user, "GetCursorPos", wt.BOOL, ctypes.POINTER(wt.POINT))
    move = function(user, "SetCursorPos", wt.BOOL, ctypes.c_int, ctypes.c_int)
    at = function(user, "WindowFromPoint", wt.HWND, wt.POINT)
    key = function(user, "GetAsyncKeyState", ctypes.c_short, ctypes.c_int)
    old, point = wt.POINT(), wt.POINT(x, y)
    checked(client_to_screen(hwnd, ctypes.byref(point)))
    main_window(proc, True)
    deadline = time.monotonic() + .8
    while at(point) != hwnd and time.monotonic() < deadline:
        time.sleep(.04)
    checked(cursor(ctypes.byref(old)))
    target = at(point)
    if target != hwnd:
        print("Hover check", hwnd, "screen point", point.x, point.y, "hit", target, flush=True)
    check_owner(proc, target)
    if any(key(button) & 0x8000 for button in (1, 2, 4, 5, 6)):
        raise RuntimeError("A mouse button is already down")
    checked(move(point.x, point.y))
    try:
        time.sleep(0.16)
        yield
    finally:
        now = wt.POINT()
        checked(cursor(ctypes.byref(now)))
        if (now.x, now.y) == (point.x, point.y):
            checked(move(old.x, old.y))


def drag(proc, hwnd, x, y):
    def send(kind, button, dx):
        check_owner(proc, hwnd)
        message(hwnd, kind, button, coordinates(x + dx, y))
        time.sleep(0.016)

    with hover(proc, hwnd, x - 48, y):
        send(0x0200, 0, -48)
        send(0x0201, 1, -48)
        for dx in range(-40, 49, 8):
            send(0x0200, 1, dx)
        send(0x0202, 0, 48)


def layer_eye(frame):
    # The AI mark also appears in the layer thumbnail on a clean profile.
    left, top = frame.width * 2 // 3, frame.height // 5
    region = frame.crop((left, top, frame.width, frame.height * 3 // 4))
    box = mask_for(region, "#B42343").getbbox()
    assert box and 8 <= box[2] - box[0] <= 90 and 6 <= box[3] - box[1] <= 80, box
    # The visibility column is two cells to the left of the thumbnail.
    return left + (box[0]+box[2])//2 - round(2.65*(box[2]-box[0])), top + (box[1]+box[3])//2


def viewer_scale(main):
    # Qt widget measurements are logical. PrintWindow and mouse messages
    # use physical client pixels on this per-monitor-aware thread.
    return checked(function(user, "GetDpiForWindow", wt.UINT, wt.HWND)(main)) / 96


def viewer_point(main, frame, right, y):
    scale = viewer_scale(main)
    return frame.width - round(right * scale), (frame.height if y < 0 else 0) + round(y * scale)


def layer_controls(main, frame):
    # Default desktop layout, without resizing any pane. The stress fixture
    # has one paint row above a group. Aim inside the eyes with or without
    # the narrow scroll bar.
    height = round(frame.height / viewer_scale(main))
    body = height - 56 - 36
    materials = min(151 if body < 678 else 180, max(146, body - 132 - 145))
    zoom = 144 if body < 530 else min(318, max(174, round(height * .278)))
    top = 56 + min(zoom, max(132, body - materials - 145))
    row = 32 if height <= 590 else 35 if height <= 760 else min(48, max(36, round(height * .046)))
    return (viewer_point(main, frame, 32, top + 42 + row / 2),
            viewer_point(main, frame, 32, top + 42 + row + 2 + min(38, row) / 2),
            viewer_point(main, frame, 24, top + 21))


def watching(main, frame, lamp=None):
    if lamp:
        scale = viewer_scale(main)
        x, y = round(159 * scale), round(28 * scale)
        if not mask_for(frame.crop((x-2, y-2, x+3, y+3)), lamp, 4).getbbox():
            return False
    button = frame.crop((*viewer_point(main, frame, 124, 14), *viewer_point(main, frame, 20, 42)))
    ink = mask_for(button, "#c4bbff", 16)
    return ink.histogram()[255] > 12 and any(
        mask_for(button, color, 4).histogram()[255] > button.width * button.height // 3
        for color in ("#39384a", "#48455e"))


def connected_blank(proc, main, call, save):
    state = call("foreground.control", action="status")
    assert state["connected"] and state["state"] == "connected" and not state["paused"], state
    if state["history"]["enabled"]:
        assert state["history"]["queued_step"] == 0, state

    def ready(frame):
        center = frame.width * 2 // 5, frame.height // 2
        return watching(main, frame, "#65b7fc") and min(frame.getpixel(center)) >= 248 and not mark_in(frame)

    return wait_frame(proc, main, ready, "Connected viewer missing before first edit", save=save)


def detach_to_editor(proc, main, call, save):
    state = call("foreground.control", action="detach")
    assert not state["connected"] and not state["paused"], state
    frame = wait_frame(proc, main, lambda f: watching(main, f, "#b6adff") and paper(f),
                       "Finished viewer disappeared after detach", save=save)
    click(proc, main, *viewer_point(main, frame, 72, 28))


def click_stop(proc, main):
    frame = wait_frame(proc, main, lambda f: watching(main, f), "Stop button missing")
    click(proc, main, *viewer_point(main, frame, 72, 28))


def paper(frame):
    # Project long white runs on each axis. The small two-color test mark
    # doesn't move the paper edges and white UI glyphs are too sparse.
    mask = frame.convert("L").point(lambda v: 255 if v >= 248 else 0)

    def extent(size):
        return mask.resize(size, Image.Resampling.BOX).point(lambda v: 255 if v > 80 else 0).getbbox()

    cols, rows = extent((frame.width, 1)), extent((1, frame.height))
    if cols and rows:
        return cols[0], rows[1], cols[2], rows[3]


def workspace_restored(main, frame, original):
    if frame.size != original.size or watching(main, frame):
        return False
    edges = paper(frame)
    if not edges or max(abs(a-b) for a, b in zip(edges, paper(original))) > 2:
        return False
    # Look for the original left tool strip, independent of the changing
    # tab title, document status, active layer and color selector.
    strip = (0, frame.height // 5, max(20, edges[0] // 4), frame.height * 3 // 4)
    diff = ImageChops.difference(original.crop(strip), frame.crop(strip)).convert("L")
    return sum(diff.histogram()[20:]) < diff.width * diff.height // 20


def click(proc, main, x, y):
    for kind, flags in ((0x0200, 0), (0x0201, 1), (0x0202, 0)):
        check_owner(proc, main)
        message(main, kind, flags, coordinates(x, y))
        time.sleep(0.02)


def viewer_layout(proc, main, x, y, mark, output, move_pointer):
    def fitted(frame):
        current = mark_in(frame)
        return current and max(abs(a-b) for a, b in zip(current, mark)) <= 2

    if move_pointer:
        with hover(proc, main, x, y):
            click(proc, main, x, y)
            click(proc, main, x, y)
        via = "Double-click"
    else:
        # The zoom controls are fixed in the bottom left of the stage.
        frame = preview_image(main, render_full=True)
        scale = viewer_scale(main)
        margin = 18 if frame.width / scale > 1100 else 12
        click(proc, main, round((margin + 146) * scale), frame.height - round((36 + margin + 20) * scale))
        via = "Fit button"
    frame = wait_frame(proc, main, fitted, via + " did not fit the image", save=output / "fit.png")
    sidebar = viewer_point(main, frame, 196, 28)
    click(proc, main, *sidebar)

    def expanded(frame):
        current = mark_in(frame)
        return (watching(main, frame) and current and current[0] - mark[0] > 80
                and abs(current[0] - frame.width // 2) <= 3)

    wait_frame(proc, main, expanded, "Artwork did not fill the collapsed panel", save=output / "folded.png")
    click(proc, main, *sidebar)
    wait_frame(proc, main, fitted, "Reopening the panel did not restore the fit")


def viewer_state(call):
    info = call("document.info")
    # The asynchronous writer may commit a step between reads.
    history = info.pop("history")
    return info, call("selection.info"), history.get("queued_step")


def viewer_layers(proc, main, call, observe, pen, moved, first, output):
    # Keep the blue dab inside the red one. This preserves the outer edges
    # of both the canvas mark and the native layer thumbnail across takeover.

    def hidden(frame):
        x, y, size = moved
        area = frame.crop((x-size, y-size, x+size, y+size))
        return not mark_in(frame) and area.convert("L").getextrema()[0] >= 248

    def updated(frame):
        red, blue = mark_in(frame), mark_in(frame, "#0869D3")
        return (red and blue and max(abs(a-b) for a, b in zip(red, moved)) <= 2
                and abs(blue[0]-red[0]) <= 3 and abs(blue[1]-red[1]) <= 3)

    frame = wait_frame(proc, main, lambda f: watching(main, f), "Viewer not visible")
    eye, _, reset = layer_controls(main, frame)
    normal = viewer_state(call)
    ink = normal[0]["layers"][0]
    assert ink["uuid"] == pen["target_uuid"] and ink["active"] and ink["visible"], ink
    click(proc, main, *eye)
    wait_frame(proc, main, hidden, "Viewing eye did not hide Ink", save=output / "hidden.png")
    assert observe().tobytes() == first.tobytes() and viewer_state(call) == normal
    call("input.stroke", **(pen | dict(size=6, color="#0869D3")),
         points=[dict(x=238, y=160), dict(x=242, y=160)])
    second = observe()
    assert second.getpixel((240, 160)) == (8, 105, 211, 255)
    assert second.getpixel((232, 160)) == (180, 35, 67, 255)
    painted = viewer_state(call)
    assert painted[:2] == normal[:2], "Drawing on a locally hidden layer changed the real UI state"
    if normal[2] is not None:
        assert painted[2] == normal[2] + 1, "Expected exactly one new stroke in history"
    time.sleep(.35)
    wait_frame(proc, main, hidden, "A new stroke leaked through the hidden preview")
    click(proc, main, *eye)
    wait_frame(proc, main, updated, "Revealing Ink did not show the new dab at the same zoom",
               save=output / "revealed.png")
    click(proc, main, *eye)
    wait_frame(proc, main, hidden, "Cannot hide Ink a second time")
    click(proc, main, *reset)
    wait_frame(proc, main, updated, "Reset did not restore both strokes")
    assert observe().tobytes() == second.tobytes() and viewer_state(call) == painted
    print("Hidden active layer kept receiving real strokes. Eye and reset showed both colors.", flush=True)
    return second, eye, painted


def pause(proc, main, call, use_key):
    if use_key:
        keypress(proc, main, 0x13, 0x45)  # Pause
    else:
        click_stop(proc, main)
    started = time.monotonic()
    while time.monotonic() - started < 5:
        state = call("foreground.control", action="status")
        if state["state"] == "paused" and state["paused"] and state["takeover_ready"]:
            return ("Pause key" if use_key else "stop button"), state
        time.sleep(0.05)
    raise AssertionError(f"Manual takeover never became ready: {state}")


def main(exe, use_key=False, layer_click=False, history=False, manual_clear=False, switch_tabs=False):
    output = ROOT / "build/tests" / ("foreground-takeover-" + uuid4().hex[:10])
    output.mkdir(parents=True)
    print(exe, output, flush=True)
    with window(exe, output) as (run, proc):
        if switch_tabs:
            other = cli("foreground", "--action", "new", "--run-id", run, "--width", "480", "--height", "320",
                        "--name", "Takeover")
            cli("foreground", "--action", "detach", "--binding", other["binding"])
        bound = cli("foreground", "--action", "new", "--run-id", run, "--width", "480", "--height", "320",
                    "--name", "Takeover")
        assert bound["pid"] == proc.pid and bound["run_id"] == run
        client = _client(run, 10)

        def call(method, **params):
            return client.call(method, dict(binding=bound["binding"], **params))

        def observe():
            # Only poll read-only observations while Krita completes projection jobs.
            deadline = time.monotonic() + 4
            while True:
                try:
                    result = call("canvas.observe")
                    break
                except RpcError as exc:
                    if exc.code != -32004 or "busy" not in str(exc).lower() or time.monotonic() > deadline:
                        raise
                    time.sleep(0.05)
            with Image.open(io.BytesIO(base64.b64decode(result["base64"]))) as image:
                assert image.size == (480, 320)
                return image.convert("RGBA")

        main_hwnd = main_window(proc)
        # A new connection already occupies the viewer. Release it without
        # painting, enter the editor and record this exact view's baseline.
        connected_blank(proc, main_hwnd, call, output / "connected.png")
        blank = bound
        detach_to_editor(proc, main_hwnd, call, output / "blank-finished.png")
        original = wait_frame(proc, main_hwnd, lambda f: not watching(main_hwnd, f) and paper(f),
                              "Original workspace missing", save=output / "original.png")
        bound = cli("foreground", "--action", "attach", "--run-id", run, "--view-id", blank["view_id"])
        assert bound["pid"] == proc.pid and bound["run_id"] == run and bound["binding"] != blank["binding"]
        assert bound["view_id"] == blank["view_id"] and bound["window_id"] == blank["window_id"]
        connected_blank(proc, main_hwnd, call, output / "attached.png")
        if history:
            assert bound["history"]["enabled"] and blank["history"]["enabled"], bound
            archive = Path(bound["history"]["path"])
            assert archive != Path(blank["history"]["path"])
        layer = call("layer.create", name="Ink")["layer"]["uuid"]
        pen = dict(target_uuid=layer, dispatch_mode="engine_stroke", preset_name="b) Basic-5 Size",
                   size=16, color="#B42343")
        call("input.stroke", **pen, points=[dict(x=236, y=160), dict(x=244, y=160)])
        painting = call("foreground.control", action="status")
        assert painting["state"] == "painting" and not painting["takeover_ready"], painting
        red_only = observe()
        assert red_only.getpixel((240, 160)) == (180, 35, 67, 255)
        initial = viewer_state(call)
        wait_frame(proc, main_hwnd, lambda f: watching(main_hwnd, f, "#66d5b1") and mark_in(f),
                   "First real stroke missing from viewer", save=output / "watching.png")
        window_hwnd, canvas, x, y, mark = canvas_target(proc, not layer_click and not manual_clear)
        assert canvas == window_hwnd == main_hwnd, "Expected the viewer inside the same Qt client"
        view_gestures(proc, main_hwnd, canvas, x, y, mark)
        viewer_layout(proc, main_hwnd, x, y, mark, output, not layer_click and not manual_clear)
        moved = view_gestures(proc, main_hwnd, canvas, x, y, mark)
        assert observe().tobytes() == red_only.tobytes() and viewer_state(call) == initial
        before, eye, painted = viewer_layers(proc, main_hwnd, call, observe, pen, moved, red_only, output)

        def gesture():
            if manual_clear:
                keypress(proc, main_hwnd, 0x2e, 0x153)
            elif layer_click:
                click(proc, main_hwnd, *eye)
            else:
                drag(proc, canvas, x, y)

        keypress(proc, main_hwnd, 0x2e, 0x153)  # Delete would clear the layer.
        gesture()
        time.sleep(0.35)
        if layer_click:
            wait_frame(proc, main_hwnd, lambda f: not mark_in(f) and not mark_in(f, "#0869D3"),
                       "Final eye click did not hide the preview")
        elif not manual_clear:
            panned = mark_in(preview_image(main_hwnd, render_full=True))
            assert panned and panned[0] - moved[0] > 40, (moved, panned)
        assert observe().tobytes() == before.tobytes(), "Manual input changed the canvas during AI painting"
        assert viewer_state(call) == painted, "Viewing changed real layers, brush, selection or history"
        assert call("foreground.control", action="status")["state"] == "painting"

        if manual_clear:
            # Hold Delete across handoff. Repeats must not clear the layer.
            check_owner(proc, main_hwnd)
            message(main_hwnd, 0x0100, 0x2e, 1 | (0x153 << 16))
        via, paused = pause(proc, main_hwnd, call, use_key)
        print("Takeover ready via", via, flush=True)
        if manual_clear:
            for kind, flags in ((0x0100, 0x40000001), (0x0101, 0xC0000001)):
                check_owner(proc, main_hwnd)
                message(main_hwnd, kind, 0x2e, flags | (0x153 << 16))
            time.sleep(.15)
        assert observe().tobytes() == before.tobytes(), "Blocked input was deferred until takeover"
        frame = wait_frame(proc, main_hwnd,
                           lambda f: workspace_restored(main_hwnd, f, original) and mark_in(f)
                           and mark_in(f, "#0869D3"),
                           "Original layout, zoom or strokes missing at handoff", save=output / "takeover.png")
        # Locate the actual artist controls again. Viewer coordinates and
        # the temporary eye have no meaning after the overlay is removed.
        window_hwnd, canvas, x, y, native_mark = canvas_target(proc, False)
        assert main_hwnd == window_hwnd
        if layer_click:
            eye = layer_eye(frame)
            print("Native layer visibility click", eye, flush=True)
        gesture()
        time.sleep(0.35)
        after = observe()
        preview_image(main_hwnd, render_full=True).save(output / "manual.png")
        diff = ImageChops.difference(before.convert("RGB"), after.convert("RGB")).getbbox()
        assert diff, "The identical input produced no edit after takeover"
        if manual_clear:
            assert after.getpixel((240, 160)) == (255, 255, 255, 255)
        elif layer_click:
            ink = next(v for v in call("layer.list")["layers"] if v["uuid"] == layer)
            assert not ink["visible"] and after.getpixel((240,160)) == (255,255,255,255)
        else:
            # A change confined to the AI mark is not a new stroke.
            assert diff[0] < 220 or diff[2] > 260 or diff[1] < 140 or diff[3] > 180, diff
        try:
            call("input.stroke", **pen, points=[dict(x=30, y=30), dict(x=50, y=50)])
        except RpcError as exc:
            assert exc.code == -32004 and "paus" in str(exc).lower(), exc
        else:
            raise AssertionError("AI was allowed to paint after manual takeover")
        assert observe().tobytes() == after.tobytes()
        report = dict(exe=str(exe), painting=painting, pause_via=via, paused=paused, target=native_mark,
                      original_paper=paper(original), restored_paper=paper(frame), viewer_mark=mark, panned_mark=moved,
                      gesture="clear" if manual_clear else "visibility" if layer_click else "stroke",
                      position=eye if layer_click else [x,y],
                      manual_change_bounds=diff, ai_rejected=True)
        (output / "checks.json").write_text(json.dumps(report, indent=2), encoding="utf8")
        print("Identical input blocked before takeover and effective afterward", diff, flush=True)
        if history:
            from artlab.recording.history_inspect import history_inspect
            deadline = time.monotonic() + 12
            while True:
                index = history_inspect(archive, history_allow_incomplete=True)
                if index["events"][-1]["method"] == "artist.edit":
                    break
                assert time.monotonic() < deadline, index
                time.sleep(.15)
            assert not index["complete"] and [v["method"] for v in index["events"]][:4] == [
                "document.create", "layer.create", "input.stroke", "input.stroke"], index
            assert all(v["method"] == "artist.edit" for v in index["events"][4:]), index
            print("Artist changes committed", archive, index["latest_step"], flush=True)
        if switch_tabs:
            # Two equal tabs in the clean test layout. Find their colorful
            # Krita icons, avoiding the close buttons and the artist desktop.
            r, g, b = frame.split()[:3]
            pink = ImageChops.darker(ImageChops.subtract(r, g), ImageChops.subtract(b, g))
            for lo, hi, expected in ((.04, .19, other), (.32, .62, bound)):
                left = round(frame.width * lo)
                region = pink.crop((left, 68, round(frame.width * hi), int(frame.height * .23)))
                mask = region.point(lambda v: 255 if v >= 74 else 0)
                # Ignore a magenta brush cursor on the canvas below the tab.
                first = mask.getbbox()
                assert first, "Could not find a test tab"
                box = mask.crop((0, 0, mask.width, first[1] + 18)).getbbox()
                assert box and box[2] - box[0] < 40 and box[3] - box[1] < 40, box
                click(proc, main_hwnd, left + box[0] + 24, 68 + box[1] + 6)
                seen = cli("foreground", "--action", "list", "--run-id", run)["instances"][0]
                assert seen["paused"] and not seen["connected"] and seen["view_id"] == bound["view_id"], seen
                assert next(v for v in seen["windows"][0]["views"] if v["active"])["view_id"] == expected["view_id"]
                assert ("connection_id" in seen) == (expected is bound)
                try:
                    call("document.info")
                except RpcError as exc:
                    assert exc.code == -32004
                else:
                    raise AssertionError("Old binding survived a tab switch")
            assert seen["connection_id"] != paused["connection_id"]
            print("Paused tab switch revoked the old binding and retained the original target", flush=True)
        current = cli("foreground", "--action", "list", "--run-id", run)["instances"][0]
        previous = bound["binding"]
        bound = cli("foreground", "--action", "resume", "--run-id", run,
                    "--view-id", current["view_id"], "--connection-id", current["connection_id"])
        assert not bound["paused"] and bound["binding"] != previous
        assert observe().tobytes() == after.tobytes()
        wait_frame(proc, main_hwnd, lambda f: watching(main_hwnd, f), "Viewer missing on handback")
        if history:
            assert Path(bound["history"]["path"]) == archive
        try:
            call("history.undo")
        except RpcError as exc:
            assert exc.code == -32004
        else:
            raise AssertionError("Resume could undo the artist's work")
        assert observe().tobytes() == after.tobytes()
        print("Handback retained manual edits and fenced prior undo", flush=True)
        if not history:
            detach_to_editor(proc, main_hwnd, call, output / "finished.png")
            wait_frame(proc, main_hwnd, lambda f: workspace_restored(main_hwnd, f, original),
                       "Original workspace missing after returning to the editor", save=output / "returned.png")
    # window() terminates only its disposable test process, without giving
    # the writer a chance to mark this archive complete.
    if history:
        from tests.tile_history import session
        from tests.selection_edges import refuse
        from artlab.recording.tile_history import frame_at
        zoom = [frame_at(archive, step, allow_incomplete=True).metadata["brush"]["zoom"] for step in (2, 3)]
        assert zoom[0] == zoom[1], f"Viewer zoom leaked into the engine snapshots: {zoom}"
        assert frame_at(archive, 4, allow_incomplete=True).metadata["full_snapshot"]
        with session(exe) as k:
            refuse(k.call, "doc_open", path=str(archive), history_step=2)
            for step, image in ((2, red_only), (3, before), (index["latest_step"], after)):
                doc = k.call("doc_open", path=str(archive), history_step=step,
                             history_allow_incomplete=True)["document"]
                assert not doc["history"]["enabled"] and not doc["path"]
                k.call("observe_canvas")
                with Image.open(io.BytesIO(k.images[0])) as projection:
                    assert projection.convert("RGBA").tobytes() == image.tobytes(), step
                k.call("doc_save", copy_only=True, path=str(output / f"recovered-{step}.kra"))
                k.call("doc_close", force=True)
        print("Interrupted writer: verified AI and handoff frames", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path)
    parser.add_argument("--pause-key", action="store_true")
    parser.add_argument("--switch-tabs", action="store_true", help="Browse another tab before handback")
    gesture = parser.add_mutually_exclusive_group()
    gesture.add_argument("--layer-click", action="store_true")
    gesture.add_argument("--manual-clear", action="store_true")
    parser.add_argument("--history", action="store_true", help="Check committed steps after process interruption")
    options = parser.parse_args()
    # Match Qt's physical client coordinates on scaled displays, on this thread only.
    checked(function(user, "SetThreadDpiAwarenessContext", wt.HANDLE, wt.HANDLE)(-4))
    main(options.exe.resolve() if options.exe else project_executable(ROOT), options.pause_key, options.layer_click,
         options.history, options.manual_clear, options.switch_tabs)
