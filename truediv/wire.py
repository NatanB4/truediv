"""Engine message to the UI: one JSON line that is always valid (C2 from the 28/11 QA).

Default `json.dumps` writes `Infinity` and `NaN`, which Electron's `JSON.parse` rejects. The line disappears and the UI
stays on "Engine not responding" with stale numbers. Here a non-finite value becomes `null`, its path is
logged (once per set of paths because state is published every second), and the line is valid.
"""

import json
import logging
import math

_LOG = logging.getLogger(__name__)
_SEEN: set[tuple[str, ...]] = set()


def _finite(value, path: str, found: list[str]):
    if isinstance(value, float) and not math.isfinite(value):
        found.append(path or "$")
        return None
    if isinstance(value, dict):
        return {key: _finite(item, f"{path}.{key}", found) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_finite(item, f"{path}[{index}]", found) for index, item in enumerate(value)]
    return value


def dumps(message) -> str:
    """`message` as one JSON line with no `Infinity` or `NaN`."""
    try:
        return json.dumps(message, ensure_ascii=False, allow_nan=False)
    except ValueError as error:
        if "Out of range float" not in str(error):
            raise  # Different defect (circular reference). Replacing it with null does not apply.
    found: list[str] = []
    clean = _finite(message, "", found)
    key = tuple(found[:20])
    if key not in _SEEN:
        _SEEN.add(key)
        kind = message.get("type") if isinstance(message, dict) else type(message).__name__
        _LOG.warning("Mensagem %s com valor não finito trocado por null: %s%s", kind, ", ".join(found[:20]),
                     f" (+{len(found) - 20})" if len(found) > 20 else "")
    return json.dumps(clean, ensure_ascii=False, allow_nan=False)
