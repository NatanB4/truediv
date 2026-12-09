"""Read and atomically publish the price server's JSON files."""

import json
from pathlib import Path

from .atomic_file import write_atomic


class PublicationError(OSError):
    """The server could not publish to its shared price volume."""


def read_json(path: Path, default: dict) -> dict:
    try:
        return json.loads(path.read_bytes())
    except FileNotFoundError:
        return default


def write_json(path: Path, data: dict) -> bool:
    encoded = json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True).encode("utf-8")
    try:
        try:
            if path.read_bytes() == encoded:
                return False
        except FileNotFoundError:
            pass
        write_atomic(path, encoded)
    except OSError as error:
        raise PublicationError(error.errno, error.strerror, path) from error
    return True
