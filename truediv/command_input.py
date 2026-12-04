"""Overlay command numbers and IDs, checked before any use.

The Electron bridge filters only field names. Without this check, `int(True)` and `int(1.5)` became ID 1
(deleting or activating the wrong strategy), and an integer above SQLite's limit (`2**64`, which
`JSON.stringify` sends as is) or `1e999` (infinity in Python) caused an error inside the command.
"""

import math

from truediv.messages import message_text
SQLITE_MAX = 2**63 - 1  # Largest integer SQLite can store.
OUT_OF_RANGE = message_text("engine.command.number_out_of_range")


def is_int(value: object) -> bool:
    """An actual integer: `True` and `1.5` are both distinct from 1."""
    return isinstance(value, int) and not isinstance(value, bool)


def strict_id(value: object) -> int | None:
    """Database ID: an actual integer from 1 through SQLite's maximum integer. Otherwise, None."""
    return value if is_int(value) and 0 < value <= SQLITE_MAX else None


def out_of_range(message: object) -> bool:
    """Does the request contain a number no command accepts (a non-finite float or an integer outside the SQLite range)? Only walk the data.
    Building the path text for each element multiplied memory usage for a small request by thousands."""
    stack: list[object] = [message]
    while stack:
        value = stack.pop()
        if isinstance(value, float) and not math.isfinite(value):
            return True
        if is_int(value) and not -SQLITE_MAX - 1 <= value <= SQLITE_MAX:
            return True
        if isinstance(value, dict):
            stack.extend(value.values())
        elif isinstance(value, list):
            stack.extend(value)
    return False
