"""Simulated capture state for demo (state.capture), cycling through all phases.

Engine format: {phase, at, items, gained, uncertain, base_at, reason}, with `phase` in
base | reading | done | failed | pending and ISO timestamps (UTC).
"""

from datetime import UTC, datetime, timedelta

# (seconds on screen, phase, and fields). The full cycle lasts ~116 s.
_CYCLE = [
    (7, {"phase": "base", "items": 23}),
    (3, {"phase": "reading"}),
    (8, {"phase": "done", "items": 27, "gained": 4, "uncertain": 1}),
    (6, {"phase": "base", "items": 24}),
    (3, {"phase": "reading"}),
    (7, {"phase": "done", "items": 24, "gained": 0, "uncertain": 0}),
    (9, {"phase": "failed", "reason": "no_focus"}),
    (8, {"phase": "pending", "return_pending": True}),
    (7, {"phase": "failed", "reason": "grid_timeout"}),
    (7, {"phase": "pending", "reason": "blank_cells", "return_pending": True}),
    (7, {"phase": "pending", "reason": "unread_items", "return_pending": True}),
    # Only a dirty Hideout baseline (item on cursor): "Incomplete baseline · keep the inventory still for 1 s".
    (7, {"phase": "pending", "reason": "unread_items", "uncertain": 1, "return_pending": False}),
    # Mouse resting on changed items: "Incomplete baseline · move the mouse off the items".
    (7, {"phase": "pending", "reason": "mouse_over_items", "return_pending": False}),
    (7, {"phase": "pending", "reason": "no_base", "return_pending": False}),  # Dirty baseline, with no return waiting.
    (7, {"phase": "base", "items": 22, "reason": "no_base"}),
    (7, {"phase": "base", "items": 22, "reason": "return_mismatch"}),
    # Failure followed by a complete Hideout reading. The notice immediately becomes "Baseline read".
    (6, {"phase": "failed", "reason": "left_hideout"}),
    (6, {"phase": "base", "items": 25}),
]
_TOTAL = sum(seconds for seconds, _ in _CYCLE)


def capture_at(elapsed: float, now: datetime | None = None) -> dict:
    now = (now or datetime.now(UTC)).astimezone(UTC)
    t = elapsed % _TOTAL
    for seconds, fields in _CYCLE:
        if t < seconds:
            started = (now - timedelta(seconds=t)).replace(microsecond=0)  # Stable between state ticks.
            base_at = started - timedelta(minutes=6)
            return {"phase": fields["phase"], "at": started.isoformat(), "items": fields.get("items"),
                    "gained": fields.get("gained"), "uncertain": fields.get("uncertain"),
                    "base_at": base_at.isoformat(), "reason": fields.get("reason"),
                    "return_pending": fields.get("return_pending", False)}
        t -= seconds
    raise AssertionError("ciclo sem fase")  # Unreachable: t < _TOTAL.
