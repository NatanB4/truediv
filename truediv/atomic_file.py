"""Writes a whole file or nothing: a temporary file in the same folder, `fsync`, and rename.

A full disk or a crash partway through used to leave a partial file under the final name. A temporary file
that never becomes the final file is deleted here (it belongs to this process). Any existing file stays as it was.
"""

from contextlib import suppress
import os
from pathlib import Path
import secrets
from time import sleep

_TRIES = 20  # Number of names to try if the randomly chosen one already exists.
_REPLACE_PAUSES = (0.02, 0.05, 0.1, 0.2) if os.name == "nt" else ()


def _temporary(folder: Path) -> tuple[int, Path]:
    """Creates a new file in the folder. When the folder lacks write permission, `mkstemp` treats that as a name collision
    and tries billions of names on Windows. This implementation raises the permission error on the first attempt."""
    for _ in range(_TRIES):
        name = folder / f".{secrets.token_hex(8)}.tmp"
        try:
            return os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600), name
        except FileExistsError:
            continue
    raise FileExistsError("nenhum nome livre para o arquivo temporário")


def write_atomic(path: Path, data: bytes) -> None:
    handle, name = _temporary(path.parent)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        # On Windows, a reader with the destination open can briefly prevent the replacement.
        for pause in _REPLACE_PAUSES:
            try:
                os.replace(name, path)
                return
            except PermissionError:
                sleep(pause)
        os.replace(name, path)
    except BaseException:
        with suppress(OSError):
            name.unlink()
        raise
