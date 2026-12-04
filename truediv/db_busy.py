"""Database currently unavailable: in use by another program, inaccessible, or reporting an I/O error.

On startup, the engine waits. If an access error escapes, `DB_BUSY_EXIT` keeps Electron waiting.
Repeated read failures on startup can trigger `db_recovery` diagnostics after checking locks.
"""

import errno
from pathlib import Path
import sys

DB_BUSY_EXIT = 77  # The main process recognizes this code. Waits for the database and tries again.
READ_ERRORS = ("SQLITE_IOERR_READ", "SQLITE_IOERR_SHORT_READ")
READ_ATTEMPTS = 8
_UNAVAILABLE = ("SQLITE_BUSY", "SQLITE_LOCKED", "SQLITE_CANTOPEN", "SQLITE_IOERR", "SQLITE_READONLY", "SQLITE_PERM",
                "SQLITE_PROTOCOL")
_READABLE = ("SQLITE_READONLY", "SQLITE_PERM")  # Prevents writes but permits the diagnostic read, which decides before the wait.
_WINDOWS_LOCK_ERRORS = (32, 33)  # ERROR_SHARING_VIOLATION, ERROR_LOCK_VIOLATION


def unavailable(error: BaseException | None) -> bool:
    """The error concerns database access. Use the actual error because a later probe can read through a write-only
    lock, and a lock that was just released would look like an engine crash."""
    return (getattr(error, "sqlite_errorname", None) or "").startswith(_UNAVAILABLE)


def held(error: BaseException | None) -> bool:
    """Unavailable with an unreliable diagnosis: `quick_check` reports a portion locked by another program as corrupt."""
    return unavailable(error) and not error.sqlite_errorname.startswith(_READABLE)


def probe_exclusive(path: Path) -> None:
    """Tests immediate exclusive access without writing. Raises BlockingIOError if another process prevents the probe."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        kernel.CreateFileW.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        # GENERIC_READ, no sharing, OPEN_EXISTING.
        handle = kernel.CreateFileW(str(path), 0x80000000, 0, None, 3, 0, None)
        if handle == wintypes.HANDLE(-1).value:
            error = ctypes.WinError(ctypes.get_last_error())
            if error.winerror in _WINDOWS_LOCK_ERRORS:
                raise BlockingIOError(errno.EAGAIN, "arquivo em uso") from error
            raise error
        kernel.CloseHandle(handle)
        return

    import fcntl

    with path.open("r+b") as stream:
        try:
            fcntl.lockf(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except PermissionError as error:
            if error.errno == errno.EACCES:  # lockf may report lock contention as EACCES or EAGAIN.
                raise BlockingIOError(errno.EAGAIN, "arquivo em uso") from error
            raise
