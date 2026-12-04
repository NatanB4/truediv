"""Reads and writes images by path consistently across directories.

`cv2.imread`/`cv2.imwrite` opens a file using its path as bytes. On Windows, a path with accents, Cyrillic, or Japanese
returned `None` (or failed to write), silently dropping currency, gem, and unique art. Here Python opens the file and
OpenCV only decodes the content. Pixels are identical (tests/test_image_file.py compares them one at a time). The
only known difference is truncated JPEGs, which `imread` fills with gray but which return `None` here. The app only reads PNG.

Writing: temporary file in the same directory, `fsync`, then rename. A partial icon used to remain indefinitely because the
downloader checks only whether the file exists. The temporary file has its own name and is created exclusively. Python 3.12's `tempfile`
on Windows tries 2^31 names before giving up in a folder without write permission. Leftovers from a dead engine are removed on
the next launch (`sweep_partials`), only if they match our naming pattern and are more than an hour old.
"""

from contextlib import suppress
import os
from pathlib import Path
import re
from secrets import token_hex
from time import sleep, time

import cv2
import numpy as np

_PARTIAL = re.compile(r"td-parcial-[0-9]+-[0-9a-f]{16}\.tmp")  # Naming pattern from write_atomic. Delete nothing outside that pattern.
_PARTIAL_AGE = 3600  # Seconds: a running engine's temporary file is never this old.
_swept: set[str] = set()  # Directories already swept in this process.
_REPLACE_PAUSES = (0.02, 0.05, 0.1, 0.2)  # On Windows, replacement fails while another thread is reading the destination.


def read_image(path: Path | str, flags: int = cv2.IMREAD_COLOR) -> np.ndarray | None:
    """Like `cv2.imread`: `None` if the path is invalid or the file does not exist, cannot open, is empty, or is not an
    image."""
    if path is None:  # The old `imread(str(None))` did not find anything either.
        return None
    try:
        data = np.fromfile(path, np.uint8)
    except (OSError, ValueError):  # ValueError: NUL or a character not representable in a path.
        return None
    return cv2.imdecode(data, flags) if data.size else None


def _replace(source: Path, target: Path) -> None:
    for pause in _REPLACE_PAUSES:
        try:
            return os.replace(source, target)
        except PermissionError:
            sleep(pause)
    os.replace(source, target)


def sweep_partials(folder: Path) -> int:
    """Deletes temporary files from `write_atomic` left by a dead engine. Once per folder per process. Never raises,
    never enters subdirectories, and never touches files with other names, newer files, or links."""
    key = os.path.abspath(folder)
    if key in _swept:
        return 0
    removed = 0
    with suppress(OSError, ValueError):  # ValueError: path containing NUL.
        with os.scandir(folder) as entries:
            found = [e for e in entries if _PARTIAL.fullmatch(e.name)]
        _swept.add(key)
        for entry in found:
            with suppress(OSError):
                if entry.is_file(follow_symlinks=False) and time() - entry.stat(follow_symlinks=False).st_mtime > _PARTIAL_AGE:
                    os.unlink(entry.path)
                    removed += 1
    return removed


def _create(partial: Path):
    return open(partial, "xb")  # Exclusive: never truncate or reuse another process's file.


def write_atomic(path: Path, data: bytes) -> None:
    """Writes to a temporary file alongside the destination and renames it. Never leaves a partial `path`. Disk errors raise `OSError`."""
    sweep_partials(path.parent)
    partial = path.with_name(f"td-parcial-{os.getpid()}-{token_hex(8)}.tmp")
    temporary = _create(partial)
    try:
        try:
            temporary.write(data)
            temporary.flush()
            os.fsync(temporary.fileno())
        finally:
            temporary.close()  # If the disk is full, close also fails. Remove the temporary file anyway.
        _replace(partial, path)
    except BaseException:
        with suppress(OSError):  # Propagate the write error.
            partial.unlink()
        raise


def write_png(path: Path, image: np.ndarray) -> None:
    """PNG with the same bytes as `cv2.imwrite`, written in full or not written at all (`OSError`)."""
    ok, data = cv2.imencode(".png", image)
    if not ok:
        raise OSError(f"não foi possível codificar {path.name}")
    write_atomic(path, data.tobytes())
