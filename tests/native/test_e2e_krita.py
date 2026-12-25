"""Windows integration tests against the installed Krita, MCP and CLI executables."""

import base64
from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor
import contextlib
import ctypes
from ctypes import wintypes as wt
import hashlib
import io
import json
import math
import os
from pathlib import Path
import socket
import statistics
import struct
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock
from uuid import uuid4
import zipfile
from PIL import Image, ImageChops

from artlab.protocol.messages import RpcError, frame
from artlab.session.config import Config, find_executable
from artlab.protocol.models import METHODS
from artlab.protocol.transport import JsonRpcClient, EndpointUnavailable
from tests.unit.support import HIDDEN, LineProcess
from tests.unit.test_mcp import McpPeer

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "build/tests/native"
SCRIPTS = ROOT / ".venv/Scripts"
DESKTOP_WORKER = False


def tested_package():
    manifest = "tests/fixtures/reference/package.json" if os.environ.get("ARTLAB_TEST_REFERENCE") == "1" else "runtime/active.json"
    package = json.loads((ROOT / manifest).read_bytes())
    return dict(package, directory=ROOT / "runtime" / package["name"])


def function(dll, name, result, *args):
    fn = getattr(dll, name)
    fn.restype = result
    fn.argtypes = args
    return fn


if os.name == "nt":
    user = ctypes.WinDLL("user32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    foreground = function(user, "GetForegroundWindow", wt.HWND)
    cursor = function(user, "GetCursorPos", wt.BOOL, ctypes.POINTER(wt.POINT))
    visible = function(user, "IsWindowVisible", wt.BOOL, wt.HWND)
    enum_window_proc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    enum_windows = function(user, "EnumWindows", wt.BOOL, enum_window_proc, wt.LPARAM)
    style = function(user, "GetWindowLongPtrW", ctypes.c_ssize_t, wt.HWND, ctypes.c_int)
    window_pid = function(user, "GetWindowThreadProcessId", wt.DWORD, wt.HWND, ctypes.POINTER(wt.DWORD))
    send_timeout = function(user, "SendMessageTimeoutW", wt.LPARAM, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM,
                            wt.UINT, wt.UINT, ctypes.POINTER(ctypes.c_size_t))
    client_rect = function(user, "GetClientRect", wt.BOOL, wt.HWND, ctypes.POINTER(wt.RECT))
    window_rect = function(user, "GetWindowRect", wt.BOOL, wt.HWND, ctypes.POINTER(wt.RECT))
    client_to_screen = function(user, "ClientToScreen", wt.BOOL, wt.HWND, ctypes.POINTER(wt.POINT))
    window_text = function(user, "GetWindowTextW", ctypes.c_int, wt.HWND, wt.LPWSTR, ctypes.c_int)
    window_class = function(user, "GetClassNameW", ctypes.c_int, wt.HWND, wt.LPWSTR, ctypes.c_int)
    open_process = function(kernel, "OpenProcess", wt.HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)
    process_path = function(kernel, "QueryFullProcessImageNameW", wt.BOOL, wt.HANDLE, wt.DWORD, wt.LPWSTR,
                            ctypes.POINTER(wt.DWORD))
    exit_code = function(kernel, "GetExitCodeProcess", wt.BOOL, wt.HANDLE, ctypes.POINTER(wt.DWORD))
    wait = function(kernel, "WaitForSingleObject", wt.DWORD, wt.HANDLE, wt.DWORD)
    close = function(kernel, "CloseHandle", wt.BOOL, wt.HANDLE)
    terminate = function(kernel, "TerminateProcess", wt.BOOL, wt.HANDLE, wt.UINT)


def checked(value):
    if not value:
        raise ctypes.WinError(ctypes.get_last_error())
    return value


def message(hwnd, msg, wparam=0, lparam=0):
    reply = ctypes.c_size_t()
    checked(send_timeout(hwnd, msg, wparam, lparam, 0x0003, 500, ctypes.byref(reply)))
    return reply.value


def coordinates(x, y):
    return ((y & 0xffff) << 16) | (x & 0xffff)


def main_thread_id(pid):
    class Entry(ctypes.Structure):
        _fields_ = [(key, wt.DWORD) for key in ("dwSize", "usage", "tid", "owner")] + [
            ("basePriority", wt.LONG), ("priorityDelta", wt.LONG), ("flags", wt.DWORD)]

    snapshot = function(kernel, "CreateToolhelp32Snapshot", wt.HANDLE, wt.DWORD, wt.DWORD)(4, 0)
    if snapshot == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    first = function(kernel, "Thread32First", wt.BOOL, wt.HANDLE, ctypes.POINTER(Entry))
    following = function(kernel, "Thread32Next", wt.BOOL, wt.HANDLE, ctypes.POINTER(Entry))
    open_thread = function(kernel, "OpenThread", wt.HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)
    ft = ctypes.POINTER(wt.FILETIME)
    times = function(kernel, "GetThreadTimes", wt.BOOL, wt.HANDLE, ft, ft, ft, ft)
    created = []
    try:
        item = Entry(dwSize=ctypes.sizeof(Entry))
        checked(first(snapshot, ctypes.byref(item)))
        while True:
            if item.owner == pid:
                handle = open_thread(0x0800, False, item.tid)
                if handle:
                    try:
                        birth, end, system, application = (wt.FILETIME() for _ in range(4))
                        checked(times(handle, *(ctypes.byref(t) for t in (birth, end, system, application))))
                        created.append(((birth.dwHighDateTime << 32) | birth.dwLowDateTime, item.tid))
                    finally:
                        close(handle)
            if not following(snapshot, ctypes.byref(item)):
                break
    finally:
        close(snapshot)
    return min(created)[1]


def preview_image(hwnd, *, render_full=False):
    """Read this HWND's client pixels even when another window overlaps it."""
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    rect = wt.RECT()
    checked(client_rect(hwnd, ctypes.byref(rect)))
    w, h = rect.right, rect.bottom
    info = struct.pack("<IiiHHIIiiII", 40, w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
    dib = function(gdi, "CreateDIBSection", wt.HANDLE, wt.HDC, ctypes.c_void_p, wt.UINT,
                   ctypes.POINTER(ctypes.c_void_p), wt.HANDLE, wt.DWORD)
    dc = checked(function(gdi, "CreateCompatibleDC", wt.HDC, wt.HDC)(None))
    bitmap = None
    try:
        pixels = ctypes.c_void_p()
        bitmap = checked(dib(dc, info, 0, ctypes.byref(pixels), None, 0))
        checked(function(gdi, "SelectObject", wt.HANDLE, wt.HDC, wt.HANDLE)(dc, bitmap))
        flags = 1 | (2 if render_full else 0)  # PW_CLIENTONLY, optionally PW_RENDERFULLCONTENT
        checked(function(user, "PrintWindow", wt.BOOL, wt.HWND, wt.HDC, wt.UINT)(hwnd, dc, flags))
        gdi.GdiFlush()
        return Image.frombytes("RGB", (w, h), ctypes.string_at(pixels, w * h * 4), "raw", "BGRX")
    finally:
        function(gdi, "DeleteDC", wt.BOOL, wt.HDC)(dc)
        if bitmap:
            function(gdi, "DeleteObject", wt.BOOL, wt.HANDLE)(bitmap)


def sample():
    point = wt.POINT()
    checked(cursor(ctypes.byref(point)))
    return foreground() or 0, point.x, point.y


def visible_windows_for(pid):
    windows = set()

    @enum_window_proc
    def visit(hwnd, unused):
        owner = wt.DWORD()
        window_pid(hwnd, ctypes.byref(owner))
        if owner.value == pid and visible(hwnd):
            windows.add(hwnd)
        return True

    checked(enum_windows(visit, 0))
    return windows


class DesktopMonitor:
    def __init__(self):
        self.stop = threading.Event()
        self.samples = []
        self.errors = []
        self.thread = threading.Thread(target=self.record, daemon=True)
        self.pids = set()
        self.operation = "client startup"
        self.cursor_changes_by_operation = Counter()

    def snapshot(self):
        item = (time.perf_counter(), *sample())
        owner = wt.DWORD()
        if item[1]:
            window_pid(item[1], ctypes.byref(owner))
        self.pids.add(owner.value)
        return item

    def record(self):
        due = time.perf_counter()
        while not self.stop.is_set():
            try:
                item = self.snapshot()
                if item[2:] != self.samples[-1][2:]:
                    self.cursor_changes_by_operation[self.operation] += 1
                self.samples.append(item)
            except OSError as exc:
                self.errors.append(str(exc))
            due += 0.010
            now = time.perf_counter()
            if due < now:
                due = now
            self.stop.wait(due - now)

    def __enter__(self):
        self.samples.append(self.snapshot())
        self.timer = ctypes.WinDLL("winmm")
        if self.timer.timeBeginPeriod(1):
            raise RuntimeError("Could not request 1 ms Windows timer resolution")
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.thread.join(2)
        self.timer.timeEndPeriod(1)
        self.samples.append(self.snapshot())

    def metrics(self):
        start = self.samples[0]
        end = self.samples[-1]
        intervals = [(b[0] - a[0]) * 1000 for a, b in zip(self.samples, self.samples[1:])]
        return {"samples": len(self.samples), "period_ms": 10, "elapsed_s": end[0] - start[0],
                "median_interval_ms": statistics.median(intervals), "max_interval_ms": max(intervals),
                "initial_foreground_hwnd": start[1], "final_foreground_hwnd": end[1],
                "initial_cursor_xy": start[2:], "final_cursor_xy": end[2:],
                "cursor_changes_by_operation": dict(self.cursor_changes_by_operation),
                "foreground_changes": sum(a[1] != b[1] for a, b in zip(self.samples, self.samples[1:])),
                "max_cursor_displacement_px": max(math.dist(s[2:], start[2:]) for s in self.samples),
                "sampling_errors": self.errors}


def on_input_desktop(method):
    """Run the workflow on the interactive desktop in a hidden, process-limited job."""
    if DESKTOP_WORKER:
        sample()
        return False

    class Startup(ctypes.Structure):
        _fields_ = [("cb", wt.DWORD), ("reserved", wt.LPWSTR), ("desktop", wt.LPWSTR), ("title", wt.LPWSTR),
                    *[(n, wt.DWORD) for n in ("x", "y", "cx", "cy", "charsX", "charsY", "attr", "flags")],
                    ("show", wt.WORD), ("size", wt.WORD), ("reserved2", wt.LPVOID),
                    ("stdin", wt.HANDLE), ("stdout", wt.HANDLE), ("stderr", wt.HANDLE)]

    class Process(ctypes.Structure):
        _fields_ = [("process", wt.HANDLE), ("thread", wt.HANDLE), ("pid", wt.DWORD), ("tid", wt.DWORD)]

    get_input = function(user, "OpenInputDesktop", wt.HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)
    get_name = function(user, "GetUserObjectInformationW", wt.BOOL, wt.HANDLE, ctypes.c_int, wt.LPVOID,
                        wt.DWORD, ctypes.POINTER(wt.DWORD))
    desktop = checked(get_input(0, False, 0x0001))
    name = ctypes.create_unicode_buffer(256)
    try:
        checked(get_name(desktop, 2, name, ctypes.sizeof(name), ctypes.byref(wt.DWORD())))
    finally:
        function(user, "CloseDesktop", wt.BOOL, wt.HANDLE)(desktop)
    if name.value.lower() != "default":
        raise RuntimeError("The user's default interactive desktop is unavailable")
    # The job contains this worker and every program launched by its MCP or CLI.
    class JobInfo(ctypes.Structure):
        _fields_ = [("processTime", ctypes.c_int64), ("jobTime", ctypes.c_int64), ("limits", wt.DWORD),
                    ("minimum", ctypes.c_size_t), ("maximum", ctypes.c_size_t), ("activeLimit", wt.DWORD),
                    ("affinity", ctypes.c_size_t), ("priority", wt.DWORD), ("scheduling", wt.DWORD),
                    ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4)]

    class Accounting(ctypes.Structure):
        _fields_ = [("times", ctypes.c_int64 * 4), ("pageFaults", wt.DWORD), ("total", wt.DWORD),
                    ("active", wt.DWORD), ("terminated", wt.DWORD)]

    job = checked(function(kernel, "CreateJobObjectW", wt.HANDLE, wt.LPVOID, wt.LPCWSTR)(None, None))
    limits = JobInfo()
    limits.limits = 0x2000
    set_job = function(kernel, "SetInformationJobObject", wt.BOOL, wt.HANDLE, ctypes.c_int, wt.LPVOID, wt.DWORD)
    assign = function(kernel, "AssignProcessToJobObject", wt.BOOL, wt.HANDLE, wt.HANDLE)
    query = function(kernel, "QueryInformationJobObject", wt.BOOL, wt.HANDLE, ctypes.c_int, wt.LPVOID, wt.DWORD, wt.LPVOID)
    startup = Startup()
    startup.cb = ctypes.sizeof(startup)
    startup.desktop = "WinSta0\\" + name.value
    startup.flags = subprocess.STARTF_USESHOWWINDOW
    startup.show = subprocess.SW_HIDE
    process = Process()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    folder = OUTPUT / f"{method}-{uuid4().hex[:8]}"
    folder.mkdir()
    log = folder / "worker.log"
    args = [sys.executable, "-B", "-m", "tests.native.test_e2e_krita", method, str(log)]
    command = ctypes.create_unicode_buffer(subprocess.list2cmdline(args))
    create = function(kernel, "CreateProcessW", wt.BOOL, wt.LPCWSTR, wt.LPWSTR, wt.LPVOID, wt.LPVOID,
                      wt.BOOL, wt.DWORD, wt.LPVOID, wt.LPCWSTR, ctypes.POINTER(Startup), ctypes.POINTER(Process))
    try:
        checked(set_job(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)))
        checked(create(sys.executable, command, None, None, False, HIDDEN | 0x4, None, str(ROOT),
                       ctypes.byref(startup), ctypes.byref(process)))
        checked(assign(job, process.process))
        if function(kernel, "ResumeThread", wt.DWORD, wt.HANDLE)(process.thread) == 0xffffffff:
            raise ctypes.WinError(ctypes.get_last_error())
        if wait(process.process, 240_000) != 0:
            raise TimeoutError(f"Desktop test worker has not exited. See {log}")
        code = wt.DWORD()
        checked(exit_code(process.process, ctypes.byref(code)))
        output = log.read_text(encoding="utf-8")
        if code.value:
            raise AssertionError(output)
        accounting = Accounting()
        deadline = time.monotonic() + 5
        while True:
            checked(query(job, 1, ctypes.byref(accounting), ctypes.sizeof(accounting), None))
            if not accounting.active:
                break
            if time.monotonic() >= deadline:
                ids = (ctypes.c_size_t * 128)()
                checked(query(job, 3, ids, ctypes.sizeof(ids), None))
                raise AssertionError(f"{accounting.active} test processes survived shutdown: {list(ids)[1:1+accounting.active]}")
            time.sleep(.025)
        metrics_path = folder / "metrics.json"
        metrics = json.loads(metrics_path.read_bytes())
        metrics["job_active_after_shutdown"] = accounting.active
        metrics_path.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
        print(output.strip(), flush=True)
        print(f"Windows job active process count after {method}: {accounting.active}", flush=True)
    finally:
        if process.process and wait(process.process, 0) != 0:
            terminate(process.process, 1)
        close(job)
        if process.thread:
            close(process.thread)
        if process.process:
            close(process.process)
    return True


class InstalledMcp(McpPeer):
    def __init__(self, env, instance_id=None):
        self.lock = threading.Lock()
        self.pending = {}
        self.sequence = 0
        argv = [SCRIPTS / "artlab-krita-mcp.exe", "--timeout", "20", "--profile", "full"]
        if instance_id is not None:
            argv.extend(["--instance-id", instance_id])
        LineProcess.__init__(self, argv, env)
        self.initialize()

    def _read(self):
        try:
            for line in self.proc.stdout:
                reply = json.loads(line)
                with self.lock:
                    pending = self.pending.pop(reply["id"])
                pending.set_result(reply)
        finally:
            with self.lock:
                for pending in self.pending.values():
                    pending.set_exception(EOFError("MCP closed before replying"))

    def request(self, method, params=None):
        pending = Future()
        with self.lock:
            self.sequence += 1
            self.pending[self.sequence] = pending
            self.send_json({"jsonrpc": "2.0", "id": self.sequence, "method": method, "params": params or {}})
        return pending.result(timeout=100)


class Client:
    def __init__(self, kind, env, instance_id=None):
        self.env = env
        self.mcp = InstalledMcp(env, instance_id) if kind == "mcp" else None

    def close(self):
        if self.mcp:
            self.mcp.close()

    def call(self, method, **params):
        from PIL import Image
        if self.mcp:
            tool = "krita_launch" if method == "launch" else METHODS[method].tool
            reply = self.mcp.tool(tool, params)
            if "error" in reply:
                raise RuntimeError(json.dumps(reply["error"]))
            result = reply["result"]
            if result.get("isError"):
                raise RuntimeError(result["content"][0]["text"])
            text, *images = result["content"]
            assert text["type"] == "text"
            data = json.loads(text["text"])
            binaries = []
            for block in images:
                assert block["type"] == "image" and block["mimeType"] == "image/png"
                binaries.append(base64.b64decode(block["data"], validate=True))
        else:
            cmd = [SCRIPTS / "artlab-krita.exe", "--timeout", "20", "launch" if method == "launch" else METHODS[method].cli]
            for k, v in params.items():
                flag = "--" + k.replace("_", "-")
                if k == "visible" and method == "window.set_preview_visible":
                    cmd.append("show" if v else "hide")
                elif isinstance(v, bool):
                    cmd.append(flag if v else "--no-" + flag[2:])
                elif isinstance(v, (dict, list)):
                    cmd.extend([flag, json.dumps(v)])
                else:
                    cmd.extend([flag, str(v)])
            done = subprocess.run(cmd, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  stdin=subprocess.DEVNULL, creationflags=HIDDEN, timeout=75)
            if done.returncode:
                raise RuntimeError(done.stderr.decode("utf-8"))
            data = json.loads(done.stdout)
            canvas = data.get("canvas", data)
            binaries = [base64.b64decode(canvas["base64"], validate=True)] if canvas and "base64" in canvas else []
        canvas = data.get("canvas", data)
        decoded = []
        for binary in binaries:
            assert binary.startswith(b"\x89PNG\r\n\x1a\n")
            with Image.open(io.BytesIO(binary)) as im:
                assert im.size == (canvas["width"], canvas["height"])
                decoded.append(im.convert("RGBA"))
        return data, decoded


def dark_column_heights(image, region):
    band = image.crop(region).convert("L")
    return [sum(band.getpixel((x, y)) < 170 for y in range(band.height)) for x in range(band.width)]


@unittest.skipUnless(os.name == "nt", "Win32 desktop integration")
class RealKritaTests(unittest.TestCase):
    def inspect_native_preview(self, hwnd, pid, instance):
        title = ctypes.create_unicode_buffer(256)
        checked(window_class(hwnd, title, len(title)))
        self.assertEqual(title.value, "KritaAgentPreviewWindow")
        checked(window_text(hwnd, title, len(title)))
        self.assertTrue(title.value.startswith(f"Krita Agent [{instance}]"), title.value)
        normal, extended = style(hwnd, -16), style(hwnd, -20)
        self.assertEqual(normal & 0x00cf0000, 0x00cf0000)  # WS_OVERLAPPEDWINDOW
        self.assertTrue(extended & 0x00040000)  # WS_EX_APPWINDOW
        self.assertEqual(extended & (0x08000000 | 0x00000080), 0)
        owner = wt.DWORD()
        gui_tid = checked(window_pid(hwnd, ctypes.byref(owner)))
        self.assertEqual(owner.value, pid)
        main_tid = main_thread_id(pid)
        self.assertNotEqual(gui_tid, main_tid)
        activation = message(hwnd, 0x0021, hwnd, (0x0201 << 16) | 1)
        self.assertNotIn(activation, (3, 4))

        rect = wt.RECT()
        origin = wt.POINT()
        checked(window_rect(hwnd, ctypes.byref(rect)))
        checked(client_to_screen(hwnd, ctypes.byref(origin)))
        y = (origin.y + rect.top) // 2
        start = time.perf_counter()
        caption = message(hwnd, 0x0084, 0, coordinates((rect.left + rect.right) // 2, y))
        self.assertEqual(caption, 2)  # HTCAPTION
        self.assertTrue(any(message(hwnd, 0x0084, 0, coordinates(x, y)) == 9
                            for x in range(rect.right - 8, (rect.left + rect.right) // 2, -4)),
                        "Maximize button did not return HTMAXBUTTON")
        return {"title": title.value, "style": hex(normal), "extended_style": hex(extended),
                "qt_main_tid": main_tid, "preview_tid": gui_tid, "mouseactivate_reply": activation,
                "caption_and_maximize_hit_test_ms": (time.perf_counter() - start) * 1000}

    def exercise_viewer(self, hwnd):
        original = preview_image(hwnd)
        x, y = original.width // 2, original.height // 2
        center = wt.POINT(x, y)
        checked(client_to_screen(hwnd, ctypes.byref(center)))
        message(hwnd, 0x020a, 120 << 16, coordinates(center.x, center.y))
        zoomed = preview_image(hwnd)
        self.assertIsNotNone(ImageChops.difference(original, zoomed).getbbox())
        for down, up, button, reset in [(0x0201, 0x0202, 1, 0x0203), (0x0207, 0x0208, 16, 0x0100)]:
            before = preview_image(hwnd)
            message(hwnd, down, button, coordinates(x, y))
            message(hwnd, 0x0200, button, coordinates(x + x // 2, y + y // 2))
            message(hwnd, up, 0, coordinates(x + x // 2, y + y // 2))
            self.assertIsNotNone(ImageChops.difference(before, preview_image(hwnd)).getbbox())
            message(hwnd, reset, ord("F") if reset == 0x0100 else 1, coordinates(x, y))
            self.assertIsNone(ImageChops.difference(original, preview_image(hwnd)).getbbox())
        for delta, key in ((120 * 64, ord("0")), (-120 * 64, 0x24)):
            message(hwnd, 0x020a, (delta & 0xffff) << 16, coordinates(center.x, center.y))
            extreme = preview_image(hwnd)
            self.assertIsNotNone(ImageChops.difference(original, extreme).getbbox())
            message(hwnd, 0x0100, key)
            self.assertIsNone(ImageChops.difference(original, preview_image(hwnd)).getbbox())

    def check_partial_alpha(self, hwnd, call):
        _, (canvas,) = call("document.create", width=64, height=64, fill_color="#20406080", return_canvas=True)
        call("window.set_preview_visible", visible=True)
        source = canvas.getpixel((32, 32))
        self.assertEqual(source[3], 128)
        picture = preview_image(hwnd)
        y = picture.height // 2
        for x in (picture.width // 2, picture.width // 2 + 8):
            bg = bytes.fromhex("D8DCE3" if ((x >> 3) + (y >> 3)) % 2 else "F4F6F9")
            alpha = source[3]
            expected = tuple((s * alpha + 127) // 255 + (b * (255 - alpha) + 127) // 255
                             for s, b in zip(source[:3], bg))
            self.assertEqual(picture.getpixel((x, y)), expected)
        call("document.close")

    def test_recording_projection_and_undo(self):
        if not on_input_desktop(self._testMethodName):
            from tests.native.recording_workflows import capture
            capture(self, Path(sys.argv[2]).parent, DesktopMonitor)

    def test_replay_offscreen_and_export(self):
        if not on_input_desktop(self._testMethodName):
            from tests.native.recording_workflows import replay
            replay(self, Path(sys.argv[2]).parent, DesktopMonitor)

    def test_seeded_paint_prefixes(self):
        if not on_input_desktop(self._testMethodName):
            from tests.native.recording_workflows import seeded_paint
            seeded_paint(self, Path(sys.argv[2]).parent, DesktopMonitor)

    def test_paint_mcp(self):
        if not on_input_desktop(self._testMethodName):
            self.workflow("mcp", self.paint)

    def test_paint_cli(self):
        if not on_input_desktop(self._testMethodName):
            self.workflow("cli", self.paint)

    def test_true_pixel_mcp(self):
        if not on_input_desktop(self._testMethodName):
            self.workflow("mcp", self.true_pixel)

    def test_true_pixel_cli(self):
        if not on_input_desktop(self._testMethodName):
            self.workflow("cli", self.true_pixel)

    def test_six_way_concurrent_sessions(self):
        if on_input_desktop(self._testMethodName):
            return
        folder = Path(sys.argv[2]).parent
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONDONTWRITEBYTECODE="1")
        for key in ("KRITA_AGENT_ENDPOINT", "KRITA_AGENT_INSTANCE_ID"):
            env.pop(key, None)
        session_args = [{"session_id": sid} for sid in ("exp1", "exp2a", "exp2b")] + [{}, {}, {}]
        colors = ["#924329", "#292234", "#36794E", "#2455A1", "#B13E73", "#3F8394"]
        previews = (0, 1, 3)
        all_six = range(6)
        package = tested_package()
        if env.get("ARTLAB_TEST_REFERENCE") != "1":
            env.pop("KRITA_AGENT_EXE", None)
        metrics = {"source_commit": package["source_commit"], "live_after_shutdown": [], "previews": {}}
        with contextlib.ExitStack() as stack:
            monitor = stack.enter_context(DesktopMonitor())
            def client(name):
                return stack.enter_context(contextlib.closing(Client("mcp", env, instance_id=name)))
            nonce = uuid4().hex[:10]
            explicit_name, auto_name = "explicit-" + nonce, "auto-" + nonce
            shared = client(explicit_name)
            clients = [shared] * 3 + [client(auto_name) for _ in range(3)]
            self.assertEqual(len({c.mcp.proc.pid for c in clients}), 4)
            pool = stack.enter_context(ThreadPoolExecutor(6))
            start = threading.Barrier(6)
            launch_seconds = [0.0] * 6

            def profile(i):
                return folder / "profiles" / (explicit_name if i < 3 else auto_name)

            def rpc(i, method, **args):
                return clients[i].call(method, **session_args[i], **args)[0]

            def launch(i):
                start.wait(timeout=10)
                started = time.perf_counter()
                result = rpc(i, "launch", show_preview=i in previews, profile=str(profile(i)))
                launch_seconds[i] = time.perf_counter() - started
                return result

            ready = list(pool.map(launch, all_six))
            metrics["launch_seconds"] = launch_seconds
            self.assertEqual({r["session_id"] for r in ready[3:]}, {"default", "s1", "s2"})
            pids = [r["pid"] for r in ready]
            self.assertEqual(len(set(pids)), 6)
            handles = []
            windows = {}
            for i, item in enumerate(ready):
                base = explicit_name if i < 3 else auto_name
                sid = item["session_id"]
                if i < 3:
                    self.assertEqual(sid, session_args[i]["session_id"])
                instance = base if sid == "default" else f"{base}-{sid}"
                self.assertEqual((item["client_id"], item["instance_id"], item["auto_assigned_session"]),
                                 (base, instance, i >= 3 and sid != "default"))
                self.assertTrue(item["launched"])
                self.assertEqual(item["active_sessions"], sorted({"default", sid}))
                self.assertEqual(item["active_mode"], "none")
                self.assertEqual(item["preview_visible"], i in previews)
                handle = checked(open_process(0x101000, False, pids[i]))
                handles.append(handle)
                stack.callback(close, handle)
                path = ctypes.create_unicode_buffer(32768)
                length = wt.DWORD(len(path))
                checked(process_path(handle, 0, path, ctypes.byref(length)))
                self.assertTrue(Path(path.value).samefile(Path(package["directory"], "bin/krita.exe")))
                actual_profile = profile(i) if sid == "default" else profile(i) / instance
                self.assertTrue((actual_profile / "AppData").is_dir())
                if i in previews:
                    windows[i], = visible_windows_for(pids[i])
                    metrics["previews"][instance] = self.inspect_native_preview(windows[i], pids[i], instance)
                else:
                    self.assertEqual(visible_windows_for(pids[i]), set())
            self.assertEqual(len(set(windows.values())), len(previews))
            metrics["sessions"] = ready

            def create(i):
                dims = {"width": 64 + i * 8, "height": 48} if i in (0, 3) else {
                    "mode": "true_pixel", "grid_width": 16 + 2 * i, "grid_height": 12, "pixel_scale": 4}
                return rpc(i, "document.create", name=f"Drawing {i}", **dims)["document"]

            documents = list(pool.map(create, all_six))
            for i, document in enumerate(documents):
                self.assertEqual(document["name"], f"Drawing {i}")
                self.assertEqual(document["mode"], "paint" if i in (0, 3) else "true_pixel")
            wrong = shared.mcp.tool("krita_doc_close", {})["result"]
            self.assertTrue(wrong["isError"])
            diagnostic = json.loads(wrong["content"][0]["text"])["error"]
            self.assertEqual(diagnostic["code"], -32602)
            self.assertIn("exp1, exp2a, exp2b", diagnostic["message"])
            metrics["ambiguous_call"] = diagnostic

            def paint_and_export(i):
                start.wait(timeout=10)
                if i in (0, 3):
                    presets = rpc(i, "brush.list_presets", query="Basic-5")["presets"]
                    preset = next(p["name"] for p in presets if p["name"].endswith("Basic-5 Size"))
                    rpc(i, "input.stroke", points=[{"x": 5, "y": 20}, {"x": 46, "y": 20}],
                        preset_name=preset, dispatch_mode="engine_stroke", size=10, color=colors[i])
                else:
                    rpc(i, "pixel.rect", gx=3, gy=4, gwidth=4, gheight=3, filled=True, color=colors[i])
                png, kra = (folder / f"{ready[i]['instance_id']}.{ext}" for ext in ("png", "kra"))
                rpc(i, "document.save", path=str(kra))
                rpc(i, "document.save", path=str(png))
                with Image.open(png) as exported, zipfile.ZipFile(kra) as archive:
                    raster = exported.convert("RGBA")
                    with Image.open(io.BytesIO(archive.read("mergedimage.png"))) as merged:
                        self.assertEqual(merged.convert("RGBA").tobytes(), raster.tobytes())
                self.assertEqual(raster.size, (64 + i * 8, 48))
                self.assertEqual(raster.getpixel((16, 20)), (*bytes.fromhex(colors[i][1:]), 255))
                self.assertEqual(raster.getpixel((0, 0))[3], 255 if i in (0, 3) else 0)
                return hashlib.sha256(raster.tobytes()).hexdigest()

            paints = [pool.submit(paint_and_export, i) for i in all_six]
            probes = 0
            while not all(f.done() for f in paints):
                for hwnd in windows.values():
                    message(hwnd, 0x0084, 0, 0)
                probes += 1
                time.sleep(.01)
            metrics["native_probe_rounds_during_paint_and_export"] = probes
            self.assertGreater(probes, 0)
            metrics["rgba_sha256"] = [f.result() for f in paints]
            self.assertEqual(len(set(metrics["rgba_sha256"])), 6)
            preview = preview_image(windows[1])
            frame_colors = {rgb: count for count, rgb in preview.getcolors(preview.width * preview.height)}
            for rgb in ("292234", "D8DCE3", "F4F6F9", "23262E", "4B5262"):
                self.assertGreater(frame_colors[tuple(bytes.fromhex(rgb))], 0, rgb)
            self.exercise_viewer(windows[1])

            live = set(all_six)
            for i in (0, 4, 1, 3, 2, 5):
                self.assertTrue(rpc(i, "agent.shutdown")["ok"])
                self.assertEqual(wait(handles[i], 0), 0)
                live.remove(i)
                for j in sorted(live):
                    self.assertEqual(wait(handles[j], 0), 258)  # WAIT_TIMEOUT
                    self.assertEqual(rpc(j, "agent.ping")["pid"], pids[j])
                    self.assertEqual(rpc(j, "color.sample", x=16, y=20)["hex"], colors[j])
                if live.intersection((0, 1, 2)) == {2}:
                    self.assertEqual(shared.call("document.info")[0]["name"], "Drawing 2")
                metrics["live_after_shutdown"].append(len(live))

        metrics["krita_observed_in_foreground"] = bool(set(pids) & monitor.pids)
        metrics["monitor"] = monitor.metrics()
        (folder / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
        self.assertFalse(metrics["krita_observed_in_foreground"])
        self.assertFalse(monitor.errors)

    def workflow(self, kind, exercise):
        instance = "t002-" + kind + "-" + uuid4().hex[:10]
        if kind == "mcp" and exercise == self.true_pixel:
            instance = instance.ljust(96, "x")
        folder = Path(sys.argv[2]).parent
        profile = folder / "profile"
        endpoint = "pipe://krita-agent-" + instance
        if kind == "cli":
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                endpoint = f"tcp://127.0.0.1:{sock.getsockname()[1]}"
        env = dict(os.environ, KRITA_AGENT_INSTANCE_ID=instance, KRITA_AGENT_ENDPOINT=endpoint,
                   QT_QPA_PLATFORM="offscreen", PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
        if kind == "mcp":
            env.pop("QT_QPA_PLATFORM")
        package = tested_package()
        if env.get("ARTLAB_TEST_REFERENCE") != "1":
            env.pop("KRITA_AGENT_EXE", None)
        expected_exe = Path(package["directory"]) / "bin/krita.exe"
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(find_executable(root=ROOT), expected_exe)
        metrics = {"transport": endpoint, "interface": kind, "workflow": exercise.__name__, "source_commit": package["source_commit"]}
        print(f"Real Krita {kind} artifacts {folder}", flush=True)
        handle = None
        direct = JsonRpcClient(Config.load(instance, endpoint, 5))
        monitor = DesktopMonitor()
        def record_metrics():
            metrics["krita_observed_in_foreground"] = metrics.get("pid", -1) in monitor.pids
            if len(monitor.samples) > 1:
                metrics["monitor"] = monitor.metrics()
            (folder / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")

        with contextlib.ExitStack() as stack:
            stack.callback(record_metrics)
            stack.enter_context(monitor)
            client = stack.enter_context(contextlib.closing(Client(kind, env)))
            def call(method, **params):
                monitor.operation = method
                if method == "window.set_preview_visible":
                    monitor.operation += " show" if params["visible"] else " hide"
                try:
                    return client.call(method, **params)
                finally:
                    monitor.operation = "between calls"

            try:
                info, _ = call("launch", profile=str(profile), startup_timeout=60)
                self.assertTrue(info["launched"])
                self.assertEqual(info["qpa_platform"], "offscreen")
                self.assertFalse(info["preview_visible"])
                pid = info["pid"]
                metrics["pid"] = pid
                handle = checked(open_process(0x101001, False, pid))
                path_buffer = ctypes.create_unicode_buffer(32768)
                length = wt.DWORD(len(path_buffer))
                checked(process_path(handle, 0, path_buffer, ctypes.byref(length)))
                self.assertTrue(expected_exe.samefile(path_buffer.value))
                metrics["executable"] = path_buffer.value
                self.assertEqual(visible_windows_for(pid), set())
                self.assertEqual(call("agent.ping")[0]["active_sessions"], ["default"])
                self.assertEqual(direct.call("agent.ping", {"session_id": "2A"})["active_sessions"], ["2A", "default"])
                invalid = {"jsonrpc": "2.0", "id": 1, "method": "agent.ping", "params": {"session_id": "?"}}
                reply = json.loads(direct.transport.exchange(frame(invalid), time.monotonic() + 3))
                self.assertEqual(reply["error"]["code"], -32602)
                self.assertEqual(info["active_mode"], "none")
                self.assertTrue(call("window.set_preview_visible", visible=True)[0]["preview_visible"])
                hwnd, = visible_windows_for(pid)
                metrics["native_preview"] = self.inspect_native_preview(hwnd, pid, instance)
                waiting = preview_image(hwnd)
                text_bounds = ImageChops.difference(waiting, Image.new("RGB", waiting.size, "#23262e")).getbbox()
                self.assertIsNotNone(text_bounds)
                self.assertAlmostEqual((text_bounds[0] + text_bounds[2]) / 2, waiting.width / 2, delta=4)
                self.assertAlmostEqual((text_bounds[1] + text_bounds[3]) / 2, waiting.height / 2, delta=4)
                if kind == "mcp" and exercise == self.paint:
                    self.check_partial_alpha(hwnd, call)
                message(hwnd, 0x0010)  # WM_CLOSE
                self.assertFalse(call("agent.ping")[0]["preview_visible"])
                for method in ("window.list", "window.get", "window.activate", "window.get_state", "input.click",
                               "input.drag", "input.scroll", "input.press_key", "input.type_text",
                               "input.set_value", "input.perform_secondary_action"):
                    with self.assertRaises(RpcError) as error:
                        direct.call(method)
                    self.assertEqual(error.exception.code, -32601)
                exercise(call, folder, metrics, direct)
                self.assertTrue(call("window.set_preview_visible", visible=True)[0]["preview_visible"])
                self.assertEqual(visible_windows_for(pid), {hwnd})
                state, images = call("document.info", return_canvas=True)
                self.assertEqual(images[0].size, (state["width"], state["height"]))
                title = ctypes.create_unicode_buffer(256)
                checked(window_text(hwnd, title, len(title)))
                self.assertEqual(title.value, f"Krita Agent [{instance}] - {state['width']}x{state['height']} ({state['mode']})")
                self.exercise_viewer(hwnd)
                self.assertEqual(call("canvas.observe")[1][0].tobytes(), images[0].tobytes())
                if kind == "cli":
                    target = folder / "observed.png"
                    metadata, blocks = call("canvas.observe", out_image=str(target))
                    self.assertFalse(blocks)
                    self.assertEqual(metadata["path"], str(target))
                    with Image.open(target) as exported:
                        self.assertEqual(exported.convert("RGBA").tobytes(), images[0].tobytes())
                self.assertFalse(call("window.set_preview_visible", visible=False)[0]["preview_visible"])
                self.assertEqual(visible_windows_for(pid), set())
                call("document.close")
                self.assertEqual(call("agent.ping")[0]["active_mode"], "none")
                self.assertTrue(call("agent.shutdown")[0]["ok"])
                self.assertEqual(wait(handle, 0), 0)
                status = wt.DWORD()
                checked(exit_code(handle, ctypes.byref(status)))
                metrics["exit_code"] = status.value
                self.assertEqual(status.value, 0)
                self.assertFalse(function(user, "IsWindow", wt.BOOL, wt.HWND)(hwnd))
                import msvcrt
                with (profile / "agent-launch.lock").open("r+b") as lock:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
                open_mutex = function(kernel, "OpenMutexW", wt.HANDLE, wt.DWORD, wt.BOOL, wt.LPCWSTR)
                for peer in (profile / "Temp").glob("krita-agent-peer-*-lockfile"):
                    mutex = open_mutex(0x100000, False, "QtLockedFile mutex " + peer.as_posix().lower())
                    if mutex:
                        close(mutex)
                        self.fail("The instance still owns its single-instance mutex")
                metrics["instance_locks_held"] = 0
                with self.assertRaises(EndpointUnavailable):
                    direct.call("agent.ping", {}, timeout=.3)
            finally:
                if handle:
                    if wait(handle, 0) != 0:
                        with contextlib.suppress(Exception):
                            direct.call("agent.shutdown", {"force":True}, timeout=3)
                        if wait(handle, 3000) != 0:
                            checked(terminate(handle, 1))
                            self.assertEqual(wait(handle, 5000), 0)
                    close(handle)
        self.assertFalse(metrics["krita_observed_in_foreground"])
        self.assertFalse(monitor.errors)
        self.assertGreater(metrics["monitor"]["samples"], 100)

    def paint(self, call, folder, metrics, direct):
        def rpc(method, **kwargs):
            return call(method, **kwargs)[0]

        def observe(**kwargs):
            return call("canvas.observe", **kwargs)[1][0]

        doc = rpc("document.create", mode="paint", width=1024, height=768, name="Pressure")["document"]
        self.assertEqual((doc["mode"], doc["resolution_ppi"]), ("paint", 300))
        base = next(n["name"] for n in doc["layers"] if n["active"])
        presets = rpc("brush.list_presets", query="Basic-5", paintop_id="paintbrush", limit=50)
        preset = next(entry["name"] for entry in presets["presets"] if entry["name"].endswith("Basic-5 Size"))
        self.assertGreater(presets["total_matching"], 0)
        rpc("color.set", foreground="#16283A", background="#DDEEFF")
        brush = rpc("brush.set", preset_name=preset, size=48, opacity=0.82, flow=0.73, blend_mode="normal", eraser=False)["brush"]
        listed = rpc("brush.list_presets", query=preset)["presets"]
        initial_size = next(entry["default_size"] for entry in presets["presets"] if entry["name"] == preset)
        self.assertEqual(next(entry["default_size"] for entry in listed if entry["name"] == preset), initial_size)
        self.assertAlmostEqual(brush["size"], 48, places=2)
        self.assertAlmostEqual(brush["flow"], 0.73, places=2)
        self.assertAlmostEqual(brush["opacity"], 0.82, places=2)
        layer = rpc("layer.create", name="Ink", above_layer=base)["layer"]
        self.assertTrue(layer["active"])
        rpc("layer.create", name="Scratch")
        rpc("layer.update", name="Scratch", new_name="Marks", locked=True, visible=False, opacity=0.5)
        marks = rpc("layer.list")["layers"][0]
        self.assertEqual((marks["name"], marks["locked"], marks["visible"]), ("Marks", True, False))
        self.assertAlmostEqual(marks["opacity"], 0.5, delta=1/255)
        rpc("history.undo")
        self.assertEqual(rpc("layer.list")["layers"][0]["name"], "Scratch")
        rpc("history.redo")
        rpc("layer.reorder", name="Marks", placement="below", reference_layer="Ink")
        self.assertEqual(rpc("layer.list")["layers"][0]["name"], "Ink")
        rpc("history.undo")
        self.assertEqual(rpc("layer.list")["layers"][0]["name"], "Marks")
        rpc("history.redo")
        rpc("layer.select", name=base)
        rpc("layer.delete", name="Marks")
        rpc("history.undo")
        self.assertIn("Marks", [n["name"] for n in rpc("layer.list")["layers"]])
        rpc("history.redo")
        self.assertNotIn("Marks", [n["name"] for n in rpc("layer.list")["layers"]])
        with self.assertRaisesRegex(RuntimeError, "-32602"):
            rpc("layer.create", name="Ink")
        for y, pressure in ((160, .18), (325, .95)):
            points = [{"x": x, "y": y, "pressure": pressure, "x_tilt": 7, "y_tilt": -5, "dt_ms": 8}
                      for x in range(100, 901, 10)]
            rpc("input.stroke", points=points, target_layer="Ink", opacity=1, flow=1)
        pure = observe()
        pure.save(folder / "pressure.png")
        self.assertEqual(pure.size, (1024,768))
        for y, key in ((160, "low_width_px"), (325, "high_width_px")):
            metrics[key] = statistics.median(dark_column_heights(pure.convert("RGB"), (250,y-50,650,y+50)))
        self.assertGreater(metrics["low_width_px"], 0)
        self.assertGreater(metrics["high_width_px"], metrics["low_width_px"]*2)
        point = {"x": 300, "y": 500, "pressure": 1}
        _, (attached,) = call("input.stroke", points=[point, point | {"x": 600}], target_layer="Ink",
                              color="#C23D71", size=64, opacity=1, flow=1, dispatch_mode="engine_stroke", return_canvas=True)
        self.assertEqual(rpc("color.sample", x=450, y=500)["hex"], "#C23D71")
        self.assertEqual(rpc("color.sample", x=450, y=500, source="active_layer")["a"], 0)
        self.assertEqual(rpc("color.sample", x=450, y=500, source="layer", layer_name="Ink")["a"], 255)
        self.assertGreater(sum(attached.getpixel((450, y))[:3] == (194,61,113) for y in range(460,541)), 50)
        self.assertEqual(rpc("brush.get"), brush)
        current = rpc("document.info")
        self.assertEqual(current["foreground_color"], "#16283A")
        self.assertEqual(next(n["name"] for n in current["layers"] if n["active"]), base)
        self.assertEqual(rpc("history.undo")["undone"], 1)
        self.assertEqual(observe().tobytes(), pure.tobytes())
        self.assertEqual(rpc("history.redo")["redone"], 1)
        self.assertEqual(observe().tobytes(), attached.tobytes())
        cropped = observe(crop_rect={"x":250,"y":400,"width":380,"height":180})
        self.assertEqual(cropped.tobytes(), attached.crop((250,400,630,580)).tobytes())
        self.assertEqual(rpc("color.sample", x=450, y=500, set_foreground=True)["hex"], "#C23D71")
        self.assertEqual(rpc("document.info")["foreground_color"], "#C23D71")
        alternate = next(entry["name"] for entry in presets["presets"] if entry["name"] != preset)
        rpc("input.stroke", points=[point, point | {"x":600}], dispatch_mode="engine_stroke", target_layer="Ink",
            preset_name=alternate, pointer_type="eraser", size=80, opacity=1, flow=1)
        self.assertEqual(rpc("color.sample", x=450, y=500, source="layer", layer_name="Ink")["a"], 0)
        self.assertEqual(rpc("brush.get"), brush)
        rpc("history.undo")
        self.assertEqual(observe().tobytes(), attached.tobytes())
        with self.assertRaisesRegex(RuntimeError, "-32003"):
            rpc("pixel.fill", gx=0, gy=0)
        with self.assertRaisesRegex(RuntimeError, "-32004"):
            rpc("document.close", force=False)
        for ext in ("png", "kra"):
            path = folder / ("pressure." + ext)
            saved = rpc("document.save", path=str(path))
            self.assertEqual((saved["width"], saved["height"]), (1024,768))
            if ext == "png":
                with Image.open(path) as im:
                    self.assertEqual(im.convert("RGBA").tobytes(), attached.tobytes())
        rpc("document.close", force=False)
        rpc("document.open", path=str(folder / "pressure.kra"))
        self.assertEqual(observe().tobytes(), attached.tobytes())
        rpc("document.close")
        rpc("document.create", width=2048, height=2048)
        rpc("brush.set", preset_name=preset, size=4, opacity=1, flow=1)
        # A native antialiased dab can partially cover even its addressed pixel.
        # Compare each clipped footprint with an integer translation of the same interior dab.
        reference = None
        for mode in ("gui_tablet", "engine_stroke"):
            rpc("input.stroke", dispatch_mode=mode, color="#125486", points=[{"x":500,"y":500}])
            interior = observe(crop_rect={"x":496,"y":496,"width":9,"height":9})
            self.assertNotEqual(interior.getpixel((4,4)), (255,255,255,255))
            if reference is not None:
                self.assertEqual(interior.tobytes(), reference.tobytes())
            reference = interior
            rpc("history.undo")
            for x, y in ((0,0), (2047,2047)):
                rpc("input.stroke", dispatch_mode=mode, color="#125486", points=[{"x":x,"y":y}])
                left, top = max(0,x-4), max(0,y-4)
                actual = observe(crop_rect={"x":left,"y":top,"width":5,"height":5})
                rx, ry = left-x+4, top-y+4
                self.assertEqual(actual.tobytes(), reference.crop((rx,ry,rx+5,ry+5)).tobytes(), (mode,x,y))
                rpc("history.undo")
                self.assertEqual(rpc("color.sample", x=x, y=y)["hex"], "#FFFFFF")
        metrics["edge_coordinates_verified"] = [[0, 0], [2047, 2047]]
        metrics["rgba_sha256"] = hashlib.sha256(attached.tobytes()).hexdigest()

    def true_pixel(self, call, folder, metrics, direct):
        def rpc(method, **kwargs):
            return call(method, **kwargs)[0]

        def image(layer=None, **kwargs):
            if layer is not None:
                kwargs["layer_name"] = layer
            return call("canvas.observe", **kwargs)[1][0]

        def palette():
            return rpc("pixel.palette", action="get")

        def native_error(method, params, code):
            request = {"jsonrpc":"2.0", "id":17, "method":method, "params":params}
            reply = json.loads(direct.transport.exchange(frame(request), time.monotonic()+10))
            self.assertEqual(reply["error"]["code"], code, reply)

        doc = rpc("document.create", mode="true_pixel", width=128, height=64, pixel_scale=4,
                  fill_color="#ABCDEF", max_colors=1)["document"]
        self.assertEqual((doc["true_pixel"]["grid_width"], doc["true_pixel"]["grid_height"]), (32,16))
        self.assertEqual(palette()["palette"], [{"index":0,"color":"#ABCDEF","cell_count":512}])
        self.assertEqual(image().getextrema(), ((171,171),(205,205),(239,239),(255,255)))
        native_error("document.create", {"mode":"true_pixel", "width":100, "height":64, "pixel_scale":8}, -32602)
        native_error("document.create", {"mode":"true_pixel","width":8,"height":8,"fill_color":"#ABCDEF70"}, -32602)
        native_error("pixel.fill", {"gx":0,"gy":0,"color":"#123456","palette_index":0}, -32602)
        native_error("canvas.observe", {"crop_rect": {"x":0,"y":0,"width":1,"height":1},
                                        "crop_grid_rect":{"gx":0,"gy":0,"gwidth":1,"gheight":1}}, -32602)
        rpc("document.close")
        doc = rpc("document.create", mode="true_pixel", grid_width=32, grid_height=32, pixel_scale=8,
                  max_colors=4, name="Sprite")["document"]
        self.assertEqual((doc["width"], doc["height"], doc["resolution_ppi"]), (256,256,72))
        self.assertEqual(palette()["palette"], [])
        self.assertIsNone(image().getbbox())
        native_error("layer.delete", {"name":"Layer 1"}, -32003)
        native_error("input.stroke", {"points":[{"x":0,"y":0}]}, -32003)
        native_error("layer.create", {"name":"Invalid","opacity":0.5}, -32003)
        native_error("layer.update", {"name":"Layer 1","blend_mode":"multiply"}, -32003)
        native_error("pixel.fill", {"gx":32,"gy":0}, -32602)
        base, top = "Layer 1", "Details"
        palette_colors = ["#172435", "#379B75", "#F0D386", "#DE7789"]
        rpc("pixel.rect", gx=4, gy=5, gwidth=22, gheight=22, stroke_width=2, color=palette_colors[0])
        rpc("pixel.fill", gx=10, gy=10, color=palette_colors[1])
        self.assertEqual(palette()["palette"][1]["cell_count"], 18*18)
        rpc("layer.create", name=top)
        rpc("pixel.fill", gx=10, gy=10, color=palette_colors[2], sample_merged=True)
        rpc("pixel.line", from_gx=-2, from_gy=3, to_gx=28, to_gy=19, palette_index=1, brush_shape="circle", brush_size=3)
        rpc("pixel.stroke", points=[{"gx":1,"gy":1},{"gx":2,"gy":1},{"gx":2,"gy":2}],
            pixel_perfect=True, color=palette_colors[3])
        self.assertEqual(rpc("color.sample", gx=2, gy=1, source="active_layer")["a"],0)
        rpc("pixel.rect", gx=20, gy=20, gwidth=6, gheight=4, filled=True, palette_index=1)
        rpc("pixel.stroke", points=[{"gx":21,"gy":21}], eraser=True)
        self.assertEqual(rpc("color.sample", gx=21, gy=21, source="active_layer")["a"],0)
        rpc("pixel.fill", gx=1, gy=1, contiguous=False, palette_index=3)
        rgb = tuple(bytes.fromhex(palette_colors[1][1:])) + (255,)
        orange = (255,136,0,255)
        before = {n:image(n) for n in (base,top)}
        prior = palette()
        merged = image()
        for method, args in [("pixel.line", {"from_gx":0,"from_gy":0,"to_gx":1,"to_gy":2,"color":"#ADBCEF"}),
                             ("pixel.palette", {"action":"add","color":"#ADBCEF"}),
                             ("color.set", {"foreground":"#ADBCEF","background":"#ABABAB"})]:
            native_error(method, args, -32003)
            self.assertEqual(palette(), prior)
            self.assertEqual(image().tobytes(), merged.tobytes())
        rpc("color.set", palette_index=1)
        rpc("pixel.palette", action="set_slot", index=1, color="#FF8800", sync_canvas=True)
        self.assertEqual(rpc("document.info")["foreground_color"], "#FF8800")
        recolored = {n:image(n) for n in (base,top)}
        affected = {}
        for name in (base,top):
            original_pixels = list(struct.iter_unpack("4B", before[name].tobytes()))
            expected = [orange if px == rgb else px for px in original_pixels]
            self.assertEqual(list(struct.iter_unpack("4B", recolored[name].tobytes())), expected)
            affected[name] = original_pixels.count(rgb)//64
            self.assertGreater(affected[name],0)
        self.assertEqual(rpc("history.undo")["undone"],1)
        self.assertEqual(palette(), prior)
        self.assertEqual(rpc("document.info")["foreground_color"], palette_colors[1])
        for n in before:
            self.assertEqual(image(n).tobytes(), before[n].tobytes())
        self.assertEqual(rpc("history.redo")["redone"],1)
        for n in before:
            self.assertEqual(image(n).tobytes(), recolored[n].tobytes())
        self.assertEqual(palette()["palette"][1]["color"], "#FF8800")
        # Deleted layers recover their UUID, pixels and per-cell bindings in one undo.
        rpc("layer.delete", name=top)
        self.assertEqual(palette()["palette"][1]["cell_count"], affected[base])
        rpc("history.undo")
        self.assertEqual(image(top).tobytes(), recolored[top].tobytes())
        self.assertEqual(palette()["palette"][1]["cell_count"], sum(affected.values()))
        rpc("layer.select", name=top)
        rpc("layer.update", name=top, locked=True)
        locked_palette = palette()
        native_error("pixel.palette", {"action":"set_slot","index":1,"color":"#445566"}, -32003)
        self.assertEqual(palette(), locked_palette)
        native_error("pixel.fill", {"gx":0,"gy":0,"target_layer":top}, -32003)
        rpc("history.undo")
        observation, (grid,) = call("canvas.observe", show_grid=True, show_rulers=True)
        grid.save(folder / "rulers.png")
        self.assertGreaterEqual(observation["effective_cell_px"],8)
        ox, oy = observation["content_offset_x"], observation["content_offset_y"]
        self.assertGreater(min(ox,oy),0)
        self.assertEqual(grid.size, (256+ox,256+oy))
        pure = image()
        self.assertNotEqual(pure.tobytes(), grid.crop((ox,oy,ox+256,oy+256)).tobytes())
        crop = image(crop_grid_rect={"gx":4,"gy":5,"gwidth":3,"gheight":2},view_scale=2)
        self.assertEqual(crop.tobytes(), pure.crop((32,40,56,56)).resize((48,32),Image.Resampling.NEAREST).tobytes())
        png, kra = folder/"sprite.png", folder/"sprite.kra"
        rpc("document.save", path=str(kra))
        rpc("document.save", path=str(png))
        with Image.open(png) as exported:
            self.assertEqual(exported.mode, "RGBA")
            sheet = exported.convert("RGBA")
        self.assertEqual(sheet.size,(256,256))
        self.assertEqual(sheet.tobytes(),pure.tobytes())
        colors = set()
        for gy in range(32):
            for gx in range(32):
                block = sheet.crop((gx*8,gy*8,(gx+1)*8,(gy+1)*8))
                pixels = block.getcolors()
                self.assertEqual(len(pixels),1,(gx,gy))
                count, rgba = pixels[0]
                self.assertEqual(count,64)
                self.assertIn(rgba[3],(0,255))
                if rgba[3]:
                    colors.add(rgba)
        self.assertLessEqual(len(colors),4)
        self.assertGreater(len(colors),1)
        with zipfile.ZipFile(kra) as z:
            self.assertTrue(any(n.endswith("/annotations/krita_agent_true_pixel") for n in z.namelist()))
        saved = palette()
        rpc("document.close")
        doc = rpc("document.open", path=str(kra))["document"]
        self.assertEqual(doc["mode"],"true_pixel")
        self.assertEqual([doc["true_pixel"][k] for k in ("grid_width","grid_height","pixel_scale","max_colors")],[32,32,8,4])
        self.assertEqual(palette(),saved)
        rpc("pixel.palette",action="set_slot",index=1,color=palette_colors[1])
        for n in before:
            self.assertEqual(image(n).tobytes(), before[n].tobytes())
        native_error("document.open", {"path":str(kra),"pixel_scale":1}, -32602)
        rpc("document.close")
        imported = rpc("document.open", path=str(png), mode="true_pixel", pixel_scale=8, max_colors=4)["document"]
        self.assertEqual(imported["true_pixel"]["used_color_count"], len(colors))
        self.assertEqual(image().tobytes(),pure.tobytes())
        native_error("document.open", {"path":str(png),"mode":"true_pixel","pixel_scale":8,"max_colors":1}, -32003)
        for filename, color in (("mixed", (1,2,3,255)), ("alpha", (1,2,3,128))):
            invalid = Image.new("RGBA",(8,8),(0,0,0,0))
            if filename == "mixed":
                invalid.putpixel((7,7),color)
            else:
                invalid.paste(color,(0,0,8,8))
            path = folder / (filename + ".png")
            invalid.save(path)
            native_error("document.open", {"path":str(path),"mode":"true_pixel","pixel_scale":8}, -32003)
            self.assertEqual(image().tobytes(),pure.tobytes())
        rpc("document.close")
        gray = folder / "grayscale.png"
        Image.new("L", (8,8), 192).save(gray)
        rpc("document.open", path=str(gray), mode="true_pixel", pixel_scale=2)
        self.assertEqual(rpc("color.sample", gx=0, gy=0)["hex"], "#C0C0C0")
        rpc("pixel.stroke", points=[{"gx":0,"gy":0}], color="#FF0000")
        self.assertEqual(rpc("color.sample", gx=0, gy=0)["hex"], "#FF0000")
        self.assertEqual(rpc("color.sample", gx=1, gy=0)["hex"], "#C0C0C0")
        rpc("document.close")
        rpc("document.create", mode="true_pixel", grid_width=3, grid_height=2, pixel_scale=1, max_colors=3)
        unbound = rpc("document.info")["foreground_color"]
        rpc("color.set", foreground="#878889")
        rpc("history.undo")
        self.assertIsNone(rpc("document.info")["active_palette_index"])
        self.assertEqual(rpc("document.info")["foreground_color"], unbound)
        self.assertEqual(rpc("pixel.palette", action="set_slot", index=0, color="#232425")["index"], 0)
        self.assertFalse(rpc("pixel.palette", action="add", color="#232425")["added"])
        rpc("pixel.stroke", points=[{"gx":1,"gy":1}], color="#525354")
        self.assertEqual(len(palette()["palette"]),2)
        rpc("history.undo")
        self.assertEqual(len(palette()["palette"]),1)
        self.assertIsNone(image().getbbox())
        rpc("history.redo")
        rpc("pixel.palette", action="remove_slot", index=0)
        self.assertEqual(rpc("color.sample", gx=1, gy=1)["palette_index"],0)
        native_error("pixel.palette", {"action":"remove_slot","index":0}, -32003)
        rpc("history.undo")
        self.assertEqual(rpc("color.sample", gx=1, gy=1)["palette_index"],1)
        rpc("pixel.palette", action="set_slot", index=1, color="#121314", sync_canvas=False)
        self.assertEqual(rpc("color.sample", gx=1, gy=1)["hex"],"#525354")
        rpc("pixel.palette", action="set_slot", index=1, color="#777879", sync_canvas=True)
        self.assertEqual(rpc("color.sample", gx=1, gy=1)["hex"],"#777879")
        small, (view,) = call("canvas.observe", show_grid=True)
        self.assertEqual((small["effective_cell_px"], view.size), (8,(24,16)))
        metrics.update(uniform_blocks=1024, block_size_px=8, nontransparent_colors=len(colors),
                       recolored_cells_by_layer=affected, rgba_sha256=hashlib.sha256(sheet.tobytes()).hexdigest())

if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1].startswith("test_"):
        DESKTOP_WORKER = True
        with Path(sys.argv[2]).open("w", encoding="utf-8", buffering=1) as report:
            with contextlib.redirect_stdout(report), contextlib.redirect_stderr(report):
                result = unittest.TextTestRunner(stream=report, verbosity=2).run(RealKritaTests(sys.argv[1]))
        raise SystemExit(0 if result.wasSuccessful() else 1)
    unittest.main()
