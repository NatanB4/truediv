"""Process locks without importing the engine. Database recovery and seed repair use them too."""

import sys

ENGINE_MUTEX = "Local\\TrueDivEngine"
_ERROR_ALREADY_EXISTS = 183


class EngineLock:
    """Single-engine lock (named Windows mutex in the user session).

    Two engines used to send the inventory key at the same time (one opened it and the other
    closed it). The system releases the mutex when the process exits, even after a crash,
    so the lock cannot remain stuck.
    """

    def __init__(self, name: str | None = None):
        self.name = name or ENGINE_MUTEX
        self.handle = None

    def acquire(self) -> bool:
        if sys.platform != "win32":
            return True  # Capture and the keypress are available only on Windows.
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        kernel.CreateMutexW.restype = wintypes.HANDLE
        handle = kernel.CreateMutexW(None, False, self.name)
        if not handle:
            raise OSError("Não foi possível criar a trava do motor.")
        if ctypes.get_last_error() == _ERROR_ALREADY_EXISTS:
            kernel.CloseHandle(handle)
            return False
        self.handle = handle
        return True

    def release(self) -> None:
        if self.handle:
            import ctypes

            ctypes.WinDLL("kernel32").CloseHandle(self.handle)
            self.handle = None


def try_file_lock(stream) -> bool:
    """Exclusive process lock on the file, without waiting. False means another process holds it."""
    try:
        if sys.platform == "win32":
            import msvcrt

            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def hold() -> EngineLock | None:
    """Returns the lock to the caller, which releases it when done, or `None` if the engine is running or the lock cannot be acquired.
    Holding it while changing data prevents the app from starting partway through."""
    lock = EngineLock()
    try:
        return lock if lock.acquire() else None
    except OSError:
        return None
