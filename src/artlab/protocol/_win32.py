"""Typed bindings for local pipes and process completion handles on Windows."""

import ctypes as c
from ctypes import wintypes as w


class Overlapped(c.Structure):
    _fields_ = [
        ("Internal", c.c_size_t), ("InternalHigh", c.c_size_t),
        ("Offset", w.DWORD), ("OffsetHigh", w.DWORD), ("hEvent", w.HANDLE),
    ]


_dll = c.WinDLL("kernel32", use_last_error=True)


def bind(name, result, *arguments):
    function = getattr(_dll, name)
    function.restype = result
    function.argtypes = arguments
    return function


_pointer = c.POINTER(Overlapped)
_count = c.POINTER(w.DWORD)
CreateFile = bind("CreateFileW", w.HANDLE, w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE)
WaitNamedPipe = bind("WaitNamedPipeW", w.BOOL, w.LPCWSTR, w.DWORD)
ReadFile = bind("ReadFile", w.BOOL, w.HANDLE, w.LPVOID, w.DWORD, _count, _pointer)
WriteFile = bind("WriteFile", w.BOOL, w.HANDLE, w.LPCVOID, w.DWORD, _count, _pointer)
CloseHandle = bind("CloseHandle", w.BOOL, w.HANDLE)
CreateEvent = bind("CreateEventW", w.HANDLE, w.LPVOID, w.BOOL, w.BOOL, w.LPCWSTR)
GetOverlappedResult = bind("GetOverlappedResult", w.BOOL, w.HANDLE, _pointer, _count, w.BOOL)
CancelIoEx = bind("CancelIoEx", w.BOOL, w.HANDLE, _pointer)
WaitForSingleObject = bind("WaitForSingleObject", w.DWORD, w.HANDLE, w.DWORD)
OpenProcess = bind("OpenProcess", w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
INVALID_HANDLE = c.c_void_p(-1).value


def signaled(handle, milliseconds: int) -> bool:
    status = WaitForSingleObject(handle, milliseconds)
    if status == 0:
        return True
    if status == 258:
        return False
    raise c.WinError(c.get_last_error())
