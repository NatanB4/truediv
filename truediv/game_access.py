"""Queries Windows for process liveness and executable basenames.

Requests only the minimum query right (PROCESS_QUERY_LIMITED_INFORMATION), regardless of PID. It never opens the process's
memory or token. There are three possible answers: yes, no, and **unknown** (`None`). The process creation time
distinguishes the log's owner from another process that got the same PID.
"""

import ctypes
from ctypes import wintypes
from datetime import UTC, datetime, timedelta
from ntpath import basename
import sys

QUERY_LIMITED = 0x1000  # PROCESS_QUERY_LIMITED_INFORMATION
STILL_ACTIVE = 259
ACCESS_DENIED = 5
INVALID_PARAMETER = 87  # OpenProcess for a PID that no longer exists.
_FILETIME_EPOCH = datetime(1601, 1, 1, tzinfo=UTC)


class _System:
    """Windows functions used here with the correct types (a 64-bit handle must not turn into a 32-bit int)."""

    def __init__(self) -> None:
        dword, handle = wintypes.DWORD, wintypes.HANDLE
        times = ctypes.POINTER(wintypes.FILETIME)
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        for function, result, arguments in (
                (self.kernel.OpenProcess, handle, [dword, wintypes.BOOL, dword]),
                (self.kernel.GetExitCodeProcess, wintypes.BOOL, [handle, ctypes.POINTER(dword)]),
                (self.kernel.GetProcessTimes, wintypes.BOOL, [handle, times, times, times, times]),
                (self.kernel.QueryFullProcessImageNameW, wintypes.BOOL,
                 [handle, dword, wintypes.LPWSTR, ctypes.POINTER(dword)]),
                (self.kernel.CloseHandle, wintypes.BOOL, [handle])):
            function.restype, function.argtypes = result, arguments

    def open(self, pid: int) -> tuple[int | None, int]:
        """(handle, 0) or (None, error code)."""
        handle = self.kernel.OpenProcess(QUERY_LIMITED, False, pid)
        return (handle, 0) if handle else (None, ctypes.get_last_error())

    def exit_code(self, handle: int) -> int | None:
        code = ctypes.c_ulong()
        return code.value if self.kernel.GetExitCodeProcess(handle, ctypes.byref(code)) else None

    def creation_time(self, handle: int) -> datetime | None:
        created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
        if not self.kernel.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited),
                                           ctypes.byref(kernel), ctypes.byref(user)):
            return None
        ticks = (created.dwHighDateTime << 32) | created.dwLowDateTime
        return _FILETIME_EPOCH + timedelta(microseconds=ticks // 10)

    def close(self, handle: int) -> None:
        self.kernel.CloseHandle(handle)

    def image_path(self, handle: int) -> str | None:
        buffer = ctypes.create_unicode_buffer(32768)  # Windows extended-length path limit.
        length = wintypes.DWORD(len(buffer))
        if self.kernel.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(length)):
            return buffer.value
        return None


_system: _System | None = None


def _windows() -> _System | None:
    global _system
    if _system is None and sys.platform == "win32":
        _system = _System()
    return _system


def process_alive(pid: int | None, system=None, *, logged_at: datetime | None = None,
                  seen_alive: bool = False) -> bool | None:
    """Confirms identity using the log time. If access is denied, keeps any earlier confirmation."""
    system = system or _windows()
    if not pid or system is None:
        return None
    handle, error = system.open(pid)
    if handle is None:
        if error == ACCESS_DENIED and (logged_at is None or seen_alive):
            return True
        return False if error == INVALID_PARAMETER else None
    try:
        code = system.exit_code(handle)
        if code != STILL_ACTIVE or logged_at is None:
            return None if code is None else code == STILL_ACTIVE
        created = system.creation_time(handle)
        # Client.txt has only whole-second precision.
        return None if created is None else created.replace(microsecond=0) <= logged_at
    finally:
        system.close(handle)


def process_exe_basename(pid: int, system=None) -> str | None:
    """Reads only process image metadata. Returns no path, even on failure."""
    system = system or _windows()
    if not pid or system is None:
        return None
    handle, _ = system.open(pid)
    if handle is None:
        return None
    try:
        path = system.image_path(handle)
        return basename(path) if path else None
    finally:
        system.close(handle)
