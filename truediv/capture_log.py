"""Log of capture attempts: one JSON line per return, in data/capture_log.jsonl.

Measures capture reliability with real data (the reason for each failure,
keypresses sent, timings, and what the reader found). Includes only numbers, codes, and item names.
File paths become "<path>", and images and non-JSON objects become null.
"""

from datetime import UTC, datetime
from enum import Enum
import json
import math
from pathlib import Path
import re
import threading

import numpy as np

LOG_PATH = Path("data/capture_log.jsonl")
MAX_BYTES = 2_000_000  # Above this size, the file becomes capture_log.jsonl.1 (one backup only).
_MAX_TEXT = 200
_MAX_ITEMS = 200
_PATH = re.compile(r"([A-Za-z]:[\\/])|(^[\\/])|([\\/](Users|home)[\\/])", re.IGNORECASE)
_lock = threading.Lock()


def _clean(value, depth: int = 0):
    if isinstance(value, np.generic):
        value = value.item()
    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, float):
        return round(value, 4) if math.isfinite(value) else None
    if isinstance(value, Enum):
        return value.name
    if isinstance(value, str):
        return "<path>" if _PATH.search(value) else value[:_MAX_TEXT]
    if depth >= 4 or isinstance(value, np.ndarray | bytes | bytearray):
        return None  # Images and binary data never go into the log.
    if isinstance(value, dict):
        return {str(k)[:_MAX_TEXT]: _clean(v, depth + 1) for k, v in list(value.items())[:_MAX_ITEMS]}
    if isinstance(value, list | tuple | set):
        return [_clean(v, depth + 1) for v in list(value)[:_MAX_ITEMS]]
    return None


def write(record: dict, path: Path | None = None) -> None:
    """Appends `record` (one attempt) to the log. A disk failure never brings capture down."""
    target = Path(path) if path is not None else LOG_PATH
    line = json.dumps({"logged_at": datetime.now(UTC).isoformat(timespec="milliseconds"), **_clean(record)},
                      ensure_ascii=False, separators=(",", ":"))
    with _lock:
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists() and target.stat().st_size + len(line) > MAX_BYTES:
                target.replace(target.with_name(target.name + ".1"))
            with target.open("a", encoding="utf-8") as stream:
                stream.write(line + "\n")
        except OSError:
            return
