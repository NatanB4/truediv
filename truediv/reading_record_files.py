"""Local-path checks and staging for reading records."""

from contextlib import contextmanager, suppress
import ctypes
import os
from pathlib import Path
import re
import stat
from time import time
from uuid import uuid4

from truediv.engine_lock import try_file_lock
from truediv.game_access import process_alive

FILES = {"grid.png", "reading.json"}
QUOTA_LOCK = ".rr-quota.lock"
_STAGE = re.compile(r"\.rr-(?:stage-([1-9][0-9]{0,9})-)?[0-9a-f]{32}\.tmp")
_ATOMIC_TEMP = re.compile(r"\.[0-9a-f]{16}\.tmp")
_ABANDONED_AFTER = 60


def plain(path: Path, check) -> bool:
    info = path.lstat()
    return check(info.st_mode) and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT


def _local_drive(folder: Path) -> None:
    if folder.as_posix().startswith("//"):
        raise OSError("Reading records require a local drive")
    if os.name == "nt" and ctypes.windll.kernel32.GetDriveTypeW(folder.anchor) not in (2, 3, 6):
        raise OSError("Reading records require a local drive")


def local_folder(folder: Path) -> Path:
    if os.fspath(folder).replace("\\", "/").startswith("//"):
        raise OSError("Reading records require a local drive")
    folder = Path(os.path.abspath(folder))
    if os.name == "nt" and any(part.endswith((".", " ")) or ":" in part for part in folder.parts[1:]):
        raise OSError("Reading records require unambiguous local directory names")
    _local_drive(folder)
    current = Path(folder.anchor)
    for parent in (*reversed(folder.parents), folder):
        candidate = current / parent.name
        try:
            if not plain(candidate, stat.S_ISDIR):
                raise NotADirectoryError("Reading record parent must be a local directory")
        except FileNotFoundError:
            return current / folder.relative_to(parent.parent)
        try:
            current = candidate.resolve(strict=True)
        except PermissionError:
            if candidate == Path(folder.anchor):
                raise
            # lstat already proved this is a plain directory on a checked local drive.
            current = candidate
        _local_drive(current)
    return current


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


def _marker(stage: Path, storage: str) -> tuple[Path, bytes]:
    return stage.with_name(stage.name + ".owner"), f"truediv-reading-stage-v1 {storage} {stage.name}\n".encode("ascii")


def _abandoned(stage: Path, pid: str, storage: str) -> bool:
    owner, expected = _marker(stage, storage)
    try:
        if not plain(owner, stat.S_ISREG) or time() - owner.stat().st_mtime < _ABANDONED_AFTER:
            return False
        with owner.open("rb") as stream:
            return stream.read(len(expected) + 1) == expected and _owner_dead(int(pid))
    except FileNotFoundError:
        return False


def stage_usage(folder: Path, storage: str) -> tuple[int, int]:
    """Account for every recognizable stage and only remove verified dead writers' files."""
    count = size = 0
    for stage in folder.iterdir():
        entry = stage.name.removesuffix(".owner")
        match = _STAGE.fullmatch(entry)
        if match is None:
            continue
        if stage.name != entry:
            # Also collect a marker left by a crash before creation or after publication.
            target = stage.with_name(entry)
            if match[1] and _abandoned(target, match[1], storage) and not os.path.lexists(target):
                stage.unlink()
            else:
                with suppress(FileNotFoundError):
                    if plain(stage, stat.S_ISREG):
                        size += stage.stat().st_size
            continue
        if not plain(stage, stat.S_ISDIR):
            continue
        files = list(stage.iterdir())
        # An app stage contains only ordinary files at its top level.
        if not all(plain(path, stat.S_ISREG) for path in files):
            raise OSError("Unable to measure reading record stage")
        if (match[1] and all(path.name in FILES or _ATOMIC_TEMP.fullmatch(path.name) for path in files)
                and _abandoned(stage, match[1], storage)):
            for path in files:
                path.unlink()
            stage.rmdir()
            with suppress(FileNotFoundError):
                _marker(stage, storage)[0].unlink()
        else:
            count += 1
            size += sum(path.stat().st_size for path in files)
    return count, size


@contextmanager
def quota_lock(folder: Path):
    folder.mkdir(parents=True, exist_ok=True)
    if not plain(folder, stat.S_ISDIR):
        raise OSError("Reading record folder must be a directory")
    path = folder / QUOTA_LOCK
    try:
        stream = path.open("x+b")
    except FileExistsError:
        if not plain(path, stat.S_ISREG):
            raise OSError("Invalid reading record lock")
        stream = path.open("r+b")
    # Keep one stable lock file. Closing its handle, including after a crash, releases the OS lock.
    with stream:
        if not try_file_lock(stream):
            raise BlockingIOError("Reading record quota is in use")
        yield


@contextmanager
def create_stage(folder: Path, storage: str):
    stage = folder / f".rr-stage-{os.getpid()}-{uuid4().hex}.tmp"
    owner, marker = _marker(stage, storage)
    with owner.open("xb") as stream:
        stream.write(marker)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        stage.mkdir()
    except BaseException:
        owner.unlink()
        raise
    try:
        yield stage
    finally:
        if os.path.lexists(stage):
            for name in FILES:
                with suppress(FileNotFoundError):
                    (stage / name).unlink()
            stage.rmdir()
        with suppress(OSError):
            owner.unlink()
