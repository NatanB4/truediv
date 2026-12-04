"""Demo mode's temporary folder: one per execution, removed on exit. Also cleans up folders left by dead demos.

Electron kills demo on exit, and every execution used to leave four folders in %TEMP%. Now there is just one folder
with a file locked by the process (`owner.lock`). The lock disappears when the process dies, even if killed, and the next demo deletes
the folder. **Delete only with proof that the owner is dead**. The name and age prove nothing. In doubt, leave the folder:

- `owner.lock` belongs to this app and this folder (its contents are a signature including the folder name, so a copy saved
  under another name does not qualify) **and** its lock is free.
- The folder has the exact name demo assigns, is older than `GRACE_SECONDS`, and contains **only** files created by demo. Do
  not follow links or junctions.

Folders from older versions have no lock, so there is no way to prove that their owners died. Leave them in place.
"""

from pathlib import Path
import re
import shutil
import sys
import tempfile
import time

PREFIX = "truediv-demo-"
LOCK = "owner.lock"
DATABASE = "demo.db"
GRACE_SECONDS = 120.0  # A newly created folder may not yet have the lock or database.
_NAME = re.compile(r"^truediv-demo-[a-z0-9_]{8}$")
# Files demo writes. Anything else in the folder means the folder does not belong solely to demo.
_OURS = re.compile(r"^(?:owner\.lock|demo\.db(?:-journal|-wal|-shm)?|backups|live|log|cells|"
                   r"truediv-\d{8}-\d{6}-\w+\.(?:db|partial)|truediv\.log(?:\.1)?|capture_log\.jsonl(?:\.1)?|"
                   r"\d{8}T\d{6}_\w+\.(?:png|json)|\d+_\d+_\d+\.png)$")


def _lock(stream) -> bool:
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


def _linked(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _only_ours(folder: Path) -> bool:
    for path in folder.rglob("*"):
        if _linked(path) or not _OURS.match(path.name):
            return False
    return True


def _candidates(base: Path, now: float) -> list[Path]:
    found = []
    for path in base.glob(f"{PREFIX}*"):
        try:
            if (_NAME.match(path.name) and not _linked(path) and path.is_dir() and now - path.stat().st_mtime > GRACE_SECONDS
                    and _only_ours(path)):
                found.append(path)
        except OSError:
            continue  # Gone or unreadable. Skip this time.
    return found


def _signature(folder: Path) -> bytes:
    """What the owner writes to `owner.lock` after the locked byte."""
    return f"1 TrueDiv demo: {folder.name}\n".encode()


def _abandoned(folder: Path) -> bool:
    """`owner.lock` belongs to this folder and its lock is available, proving that the owner died."""
    try:
        with (folder / LOCK).open("r+b") as stream:
            if not _lock(stream):
                return False
            stream.seek(0)
            return stream.read(200) == _signature(folder)
    except OSError:
        return False


def sweep(base: Path | None = None, now: float | None = None) -> int:
    """Deletes folders of demos known to have died. Returns how many. Never raises."""
    base = base or Path(tempfile.gettempdir())
    removed = 0
    for folder in _candidates(base, time.time() if now is None else now):
        if _abandoned(folder):
            shutil.rmtree(folder, ignore_errors=True)  # A file in use stays for next time.
            removed += not folder.exists()
    return removed


class DemoFolder:
    """The folder for this execution, with the lock held until `close`."""

    def __init__(self, base: Path | None = None) -> None:
        self.path = Path(tempfile.mkdtemp(prefix=PREFIX, dir=base))
        self._stream = (self.path / LOCK).open("w+b")
        self._stream.write(_signature(self.path))
        self._stream.flush()
        _lock(self._stream)

    def close(self) -> None:
        self._stream.close()  # Releases the lock.
        shutil.rmtree(self.path, ignore_errors=True)
