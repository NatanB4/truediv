"""Classifies database or disk exceptions. "Could not open it now" does not indicate corruption.

Locks held by another program and disk-full errors can pass. Unsaved work is retained and retried. Only
`SQLITE_CORRUPT` and `SQLITE_NOTADB` prove a damaged database. Permission failures, I/O errors, and a file that fails to open
(OneDrive, antivirus, network) mean the status is unknown, never confirmed corruption.
"""

from enum import StrEnum
import errno
import sqlite3


class Trouble(StrEnum):
    BUSY = "busy"  # Another program holds the database lock.
    FULL = "full"  # Disk full.
    UNAVAILABLE = "unavailable"  # Permission denied, failure to open, or I/O error.
    CORRUPT = "corrupt"
    OTHER = "other"


CORRUPT_ERRORS = ("SQLITE_CORRUPT", "SQLITE_NOTADB")
_UNAVAILABLE = ("SQLITE_IOERR", "SQLITE_CANTOPEN", "SQLITE_READONLY", "SQLITE_PERM", "SQLITE_PROTOCOL", "SQLITE_AUTH")
# Without the error name (hand-built exception or Python without `sqlite_errorname`), use SQLite's text.
_TEXTS = ((Trouble.BUSY, ("database is locked", "database table is locked", "database schema is locked")),
          (Trouble.FULL, ("database or disk is full",)),
          (Trouble.CORRUPT, ("database disk image is malformed", "file is not a database")),
          (Trouble.UNAVAILABLE, ("disk I/O error", "unable to open database file", "attempt to write a readonly database")))
_WIN_FULL = (39, 112)  # ERROR_HANDLE_DISK_FULL and ERROR_DISK_FULL: Python does not map the former to ENOSPC.


def disk_full(error: BaseException | None) -> bool:
    """SQLite out of space (SQLITE_FULL) or a file out of space (ENOSPC, quota), including as another error's cause
    (`raise BackupError(...) from error`)."""
    for _ in range(5):
        if error is None:
            return False
        if isinstance(error, sqlite3.Error) and classify(error) is Trouble.FULL:
            return True
        if isinstance(error, OSError) and (error.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC))
                                           or getattr(error, "winerror", None) in _WIN_FULL):
            return True
        error = error.__cause__
    return False


def classify(error: BaseException) -> Trouble:
    """Problem type for a SQLite error. Any other exception is `OTHER` (or `FULL` if the disk is full)."""
    if not isinstance(error, sqlite3.Error):
        return Trouble.FULL if disk_full(error) else Trouble.OTHER
    name, text = getattr(error, "sqlite_errorname", None) or "", str(error)
    if name.startswith(("SQLITE_BUSY", "SQLITE_LOCKED")):
        return Trouble.BUSY
    if name == "SQLITE_FULL":
        return Trouble.FULL
    if name.startswith(CORRUPT_ERRORS):
        return Trouble.CORRUPT
    if name.startswith(_UNAVAILABLE):
        return Trouble.UNAVAILABLE
    return next((kind for kind, texts in _TEXTS if any(part in text for part in texts)), Trouble.OTHER)


def passes(error: BaseException) -> bool:
    """The problem clears by itself (lock) or when the player acts (disk space). Keep the work and retry."""
    return classify(error) in (Trouble.BUSY, Trouble.FULL)
