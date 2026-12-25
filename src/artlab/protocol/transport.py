"""One request per local connection, with a single deadline across all I/O."""

import ctypes
import itertools
import math
import os
import socket
import threading
import time
from ctypes import wintypes

from ..session.config import Config, PipeEndpoint, TcpEndpoint, seconds
from .messages import ProtocolError, RpcError, frame, loads
from .validation import validate_params

CHUNK = 65536


class EndpointUnavailable(ConnectionError):
    """No service accepted the connection."""


def remaining(deadline: float) -> float:
    value = deadline - time.monotonic()
    if value <= 0:
        raise TimeoutError("Krita IPC deadline elapsed")
    return min(value, threading.TIMEOUT_MAX)


def milliseconds(deadline: float) -> int:
    return min(math.ceil(remaining(deadline) * 1000), 0xFFFFFFFE)


def _read_frame(read_chunk) -> bytes:
    data = bytearray()
    while True:
        chunk = read_chunk()
        if not chunk:
            raise ProtocolError("Connection closed before the response LF")
        newline = chunk.find(b"\n")
        if newline >= 0:
            if newline != len(chunk) - 1:
                raise ProtocolError("Unexpected bytes following the response")
            data.extend(chunk[:newline])
            return bytes(data)
        data.extend(chunk)


class TcpTransport:
    def __init__(self, port: int):
        self.endpoint = TcpEndpoint(port)

    def exchange(self, request: bytes, deadline: float) -> bytes:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(remaining(deadline))
            try:
                sock.connect(("127.0.0.1", self.endpoint.port))
            except (ConnectionRefusedError, TimeoutError) as exc:
                raise EndpointUnavailable(f"No service at {self.endpoint}") from exc
            sock.settimeout(remaining(deadline))
            sock.sendall(request)

            def read():
                sock.settimeout(remaining(deadline))
                return sock.recv(CHUNK)

            return _read_frame(read)


class PipeTransport:
    def __init__(self, name: str):
        self.endpoint = PipeEndpoint(name)

    def _open(self, deadline):
        from . import _win32 as win

        while True:
            remaining(deadline)
            # GENERIC_READ | GENERIC_WRITE, OPEN_EXISTING, FILE_FLAG_OVERLAPPED.
            handle = win.CreateFile(self.endpoint.path, 0xC0000000, 0, None, 3, 0x40000000, None)
            if handle != win.INVALID_HANDLE:
                return handle
            error = ctypes.get_last_error()
            if error == 2:
                raise EndpointUnavailable(f"No service at {self.endpoint}")
            if error != 231:  # ERROR_PIPE_BUSY
                raise ctypes.WinError(error)
            if not win.WaitNamedPipe(self.endpoint.path, milliseconds(deadline)):
                error = ctypes.get_last_error()
                if error == 121:
                    raise TimeoutError(f"Timed out waiting for {self.endpoint}")
                if error != 2:
                    raise ctypes.WinError(error)

    @staticmethod
    def _transfer(function, handle, buffer, size, deadline):
        from . import _win32 as win

        remaining(deadline)
        event = win.CreateEvent(None, True, False, None)
        if not event:
            raise ctypes.WinError(ctypes.get_last_error())
        operation = win.Overlapped(hEvent=event)
        ref = ctypes.byref(operation)
        count = wintypes.DWORD()
        try:
            if not function(handle, buffer, size, None, ref):
                error = ctypes.get_last_error()
                if error != 997:  # ERROR_IO_PENDING
                    raise ctypes.WinError(error)
                try:
                    if not win.signaled(event, milliseconds(deadline)):
                        raise TimeoutError("Krita named pipe I/O timed out")
                except BaseException:
                    win.CancelIoEx(handle, ref)
                    # The kernel can still reference the buffer until completion.
                    win.GetOverlappedResult(handle, ref, ctypes.byref(count), True)
                    raise
            if not win.GetOverlappedResult(handle, ref, ctypes.byref(count), False):
                raise ctypes.WinError(ctypes.get_last_error())
            return count.value
        finally:
            win.CloseHandle(event)

    def exchange(self, request: bytes, deadline: float) -> bytes:
        if os.name != "nt":
            raise OSError("Windows named pipes require Windows. Select a loopback TCP endpoint.")
        from . import _win32 as win

        handle = self._open(deadline)
        try:
            offset = 0
            while offset < len(request):
                part = request[offset:offset + CHUNK]
                count = self._transfer(win.WriteFile, handle, part, len(part), deadline)
                if not count:
                    raise ProtocolError("Named pipe completed a zero-byte write")
                offset += count
            buffer = ctypes.create_string_buffer(CHUNK)

            def read():
                count = self._transfer(win.ReadFile, handle, buffer, CHUNK, deadline)
                return buffer[:count]

            return _read_frame(read)
        finally:
            win.CloseHandle(handle)


class JsonRpcClient:
    def __init__(self, config: Config | None = None):
        self.config = config or Config.load()
        endpoint = self.config.endpoint
        if isinstance(endpoint, TcpEndpoint):
            self.transport = TcpTransport(endpoint.port)
        else:
            self.transport = PipeTransport(endpoint.name)
        self._ids = itertools.count(1)

    def call(self, method: str, params: dict | None = None, *, timeout: float | None = None) -> dict:
        request_id = next(self._ids)
        arguments = validate_params(method, params)
        request = frame({"jsonrpc": "2.0", "id": request_id, "method": method, "params": arguments})
        budget = self.config.timeout if timeout is None else seconds(timeout)
        response = self.transport.exchange(request, time.monotonic() + budget)
        try:
            reply = loads(response)
        except ValueError as exc:
            raise ProtocolError(f"Invalid UTF-8 JSON response: {exc}") from exc
        if not isinstance(reply, dict) or reply.get("jsonrpc") != "2.0" or "id" not in reply:
            raise ProtocolError("Expected a JSON-RPC 2.0 response with an id")
        if ("error" in reply) == ("result" in reply):
            raise ProtocolError("Response must contain exactly one of result and error")
        error = reply.get("error")
        unidentified = (reply["id"] is None and isinstance(error, dict)
                        and error.get("code") in (-32700, -32600))
        if not unidentified and (type(reply["id"]) is not int or reply["id"] != request_id):
            raise ProtocolError("Response id does not match request id")
        if "error" in reply:
            if (not isinstance(error, dict) or type(error.get("code")) is not int
                    or not isinstance(error.get("message"), str)
                    or ("data" in error and not isinstance(error["data"], dict))):
                raise ProtocolError("Malformed Krita RPC error")
            raise RpcError(error["code"], error["message"], error.get("data"))
        if not isinstance(reply["result"], dict):
            raise ProtocolError("Krita RPC result must be an object")
        return reply["result"]
