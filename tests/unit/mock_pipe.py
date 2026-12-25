"""Byte-mode Win32 pipe server for transport conformance tests."""

import ctypes as c
import os
import threading
import time
from ctypes import wintypes as w

from tests.unit.mock_krita import World

if os.name == "nt":
    kernel = c.WinDLL("kernel32", use_last_error=True)

    def bind(name, result, *args):
        function = getattr(kernel, name)
        function.argtypes = args
        function.restype = result
        return function

    create_pipe = bind("CreateNamedPipeW", w.HANDLE, w.LPCWSTR, w.DWORD, w.DWORD, w.DWORD,
                       w.DWORD, w.DWORD, w.DWORD, w.LPVOID)
    connect = bind("ConnectNamedPipe", w.BOOL, w.HANDLE, w.LPVOID)
    disconnect = bind("DisconnectNamedPipe", w.BOOL, w.HANDLE)
    flush = bind("FlushFileBuffers", w.BOOL, w.HANDLE)
    open_pipe = bind("CreateFileW", w.HANDLE, w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE)
    read = bind("ReadFile", w.BOOL, w.HANDLE, w.LPVOID, w.DWORD, c.POINTER(w.DWORD), w.LPVOID)
    write = bind("WriteFile", w.BOOL, w.HANDLE, w.LPCVOID, w.DWORD, c.POINTER(w.DWORD), w.LPVOID)
    close = bind("CloseHandle", w.BOOL, w.HANDLE)
    invalid = c.c_void_p(-1).value


class PipeMock:
    def __init__(self, read_delay=0):
        self.name = f"krita-agent-test-{os.getpid()}"
        self.path = "\\\\.\\pipe\\" + self.name
        self.endpoint = "pipe://" + self.name
        self.world = World(f"test-{os.getpid()}")
        self.read_delay = read_delay
        self.ready, self.stop = threading.Event(), threading.Event()
        self.failure = None

    def _serve_client(self, handle):
        if self.read_delay:
            time.sleep(self.read_delay)
        buf, count = c.create_string_buffer(4093), w.DWORD()
        pending = bytearray()
        while read(handle, buf, len(buf), c.byref(count), None) and count.value:
            pending.extend(buf[:count.value])
            while b"\n" in pending:
                end = pending.index(b"\n") + 1
                data, shutdown = self.world.reply(bytes(pending[:end]))
                del pending[:end]
                for offset in range(0, len(data), 4091):
                    part = data[offset:offset + 4091]
                    if not write(handle, part, len(part), c.byref(count), None):
                        return
                    if count.value != len(part):
                        raise AssertionError("Short write from synchronous mock pipe")
                flush(handle)
                if shutdown:
                    self.stop.set()
                    return

    def _run(self):
        try:
            handle = create_pipe(self.path, 3, 8, 1, 4096, 4096, 0, None)
            if handle == invalid:
                raise c.WinError(c.get_last_error())
            try:
                self.ready.set()
                while not self.stop.is_set():
                    if not connect(handle, None) and c.get_last_error() != 535:
                        raise c.WinError(c.get_last_error())
                    if not self.stop.is_set():
                        self._serve_client(handle)
                    disconnect(handle)
            finally:
                close(handle)
        except BaseException as exc:
            self.failure = exc
        finally:
            self.ready.set()

    def __enter__(self):
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        if not self.ready.wait(5):
            raise TimeoutError("Mock named pipe did not start")
        if self.failure:
            raise self.failure
        return self

    def __exit__(self, *exc):
        self.stop.set()
        deadline = time.monotonic() + 5
        while self.thread.is_alive() and time.monotonic() < deadline:
            h = open_pipe(self.path, 0xC0000000, 0, None, 3, 0, None)
            if h != invalid:
                close(h)
            self.thread.join(0.02)
        if self.thread.is_alive():
            raise TimeoutError("Mock named pipe did not stop")
        if self.failure:
            raise self.failure
