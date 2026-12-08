"""Ownership and cleanup of the files prepared by a database restore."""

from collections.abc import Iterator
from contextlib import contextmanager, suppress
import os
from pathlib import Path
import re
import stat
import time
from uuid import uuid4

from truediv.game_access import process_alive

_STEM = r"truediv-\d{8}-\d{6}-pre_restore"
_SUFFIX = ".staged.partial"
_OWNED = re.compile(_STEM + r"-([1-9][0-9]{0,9})-[0-9a-f]{32}\.staged\.partial")
_GRACE_SECONDS = 5 * 60


@contextmanager
def reserve(saved: Path) -> Iterator[Path]:
    staged = saved.with_name(f"{saved.stem}-{os.getpid()}-{uuid4().hex}{_SUFFIX}")
    staged.touch(exist_ok=False)
    try:
        yield staged
    finally:
        with suppress(OSError):
            staged.unlink(missing_ok=True)


def _owner_dead(pid: int) -> bool:
    if os.name == "nt":
        return process_alive(pid) is False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except (OSError, OverflowError):
        pass
    return False


def clean(folder: Path) -> bool:
    """Remove aged staging files with a dead owner. Legacy filenames did not record the owner."""
    cutoff = time.time() - _GRACE_SECONDS
    removed = False
    try:
        info = folder.lstat()
        if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            return False
        candidates = list(folder.glob(f"*{_SUFFIX}"))
    except OSError:
        return False
    for path in candidates:
        owner = _OWNED.fullmatch(path.name)
        if owner is None:
            continue
        with suppress(OSError):
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_mtime >= cutoff
                    or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                continue
            pid = int(owner.group(1))
            if pid > 0xFFFFFFFF or not _owner_dead(pid):
                continue
            path.unlink()
            removed = True
    return removed
