"""`state.capture` (the reading state for the overlay) and the line for each attempt.

Phases of `state.capture`:
- `map`: frozen map-entry baseline, including during loading. `no_base` means this
  entry had no valid pre-map inventory reading.
- `base`: complete Hideout reading that became the baseline for the next map, with a `reason` when it
  closed an entry without loot (`no_base`: no pre-map baseline. `base_lost_on_restart`: resumed without a baseline.
  `return_mismatch`: a partial return
  the passive reader did not confirm. `return_unproven`: the entry had a baseline, but the return failed without
  an image and the inventory changed or was visible without a complete reading before this reading).
- `reading`: reading the map return (emitted before capture, which blocks the engine).
- `done`: return read, with loot (by capture or by a passive read that resolved the pending return).
- `failed`: return capture failed (see `reason`).
- `waiting`: the return is waiting for the game to regain focus (`reason` = `game_unfocused`), without a keypress
  or time limit. Ends in capture, a passive read, or `failed` (`left_hideout`, `game_closed`).
- `pending`: partial read, unclassified transition, or a relog return awaiting confirmation by the same map instance.

`items`, `gained`, and `uncertain` are counts. `at` and `base_at` are ISO timestamps in UTC.
`return_pending` indicates whether a map return is awaiting a reading when the state changes.
In the Hideout, `base_lost` marks in the screen state that a complete reading existed and is now invalid.
The `reason` codes come from the REASONS table in `overlay/src/capture.js`.
"""

from datetime import UTC, datetime

from truediv.capture import Capture
from truediv.read_quality import Assessment

READ_ERROR = "read_error"  # Exception while capturing, reading, or saving the grid.
NO_BASE = "no_base"  # Return read, but the entry had no complete, fresh baseline.
ITEM_ART_RELOAD = "item_art_reload"
BASE_LOST_ON_RESTART = "base_lost_on_restart"
MOUSE_OVER_ITEMS = "mouse_over_items"  # The tooltip covers the very cell that changed. Move the mouse away.
TOOLTIP_COVERED = "tooltip_covered"  # Part of the return was behind the game's tooltip.
TOOLTIP_PARTIAL = "tooltip_partial"  # The return already credited visible loot and still has unchecked cells.
TOOLTIP_REASONS = frozenset({TOOLTIP_COVERED, TOOLTIP_PARTIAL})
RETURN_MISMATCH = "return_mismatch"  # Partial return the passive reader did not confirm (a piece moved).
# The entry had a baseline, but the late reading cannot prove the return. The inventory changed, passed through
# another area, or was visible without a complete reading after arrival. Leave it unread without inventing loot.
RETURN_UNPROVEN = "return_unproven"
RELOG_RETURN = "relog_return"
RELOG_ABANDONED = "relog_abandoned"  # A different map loaded before the held return was confirmed.
UNCLASSIFIED_TRANSITION = "unclassified_transition"
BLANK_CELLS = "blank_cells"  # Partial read: occupied cell without art.
UNREAD_ITEMS = "unread_items"  # Partial read: a potentially valuable item remained unread.
UNIQUE_READER_OFF = "unique_reader_off"  # Partial read: the unique-item model did not open at startup.
GAME_UNFOCUSED = "game_unfocused"  # Return waiting for the game to regain focus.
GAME_CLOSED = "game_closed"  # The game closed while waiting for focus.
LEFT_HIDEOUT = "left_hideout"  # Left the Hideout before the reading (same code as capture).


def _iso(at: datetime | None) -> str | None:
    return at.astimezone(UTC).isoformat() if at else None


def reason_of(capture: Capture) -> str:
    """Reason code for a capture without a grid (`Capture.reason`, the overlay codes)."""
    return capture.reason or READ_ERROR


def partial_reason(assessment: Assessment, *, unique_reader_off: bool = False) -> str:
    if unique_reader_off:
        return UNIQUE_READER_OFF
    if assessment.tooltip:
        return TOOLTIP_COVERED
    return BLANK_CELLS if assessment.blank else UNREAD_ITEMS


def capture_state(phase: str, at: datetime, *, items: int | None = None, gained: int | None = None,
                  uncertain: int | None = None, base_at: datetime | None = None, reason: str | None = None,
                  return_pending: bool = False) -> dict:
    """`return_pending`: a map return is waiting for a reading (otherwise `pending` just means a dirty baseline)."""
    return {"phase": phase, "at": _iso(at), "items": items, "gained": gained, "uncertain": uncertain,
            "base_at": _iso(base_at), "reason": reason, "return_pending": return_pending}


def attempt_record(at: datetime, trigger: str, *, capture: Capture | None = None, grid: tuple[int, int] | None = None,
                   read_ms: float | None = None, items: int | None = None, assessment: Assessment | None = None,
                   base_id: object | None = None, base_at: datetime | None = None, gained: int | None = None,
                   reason: str | None = None) -> dict:
    """One line per reading attempt (for `capture_log.write`). JSON data only.

    `capture.record()` supplies the capture fields (outcome, reason, attempts = keypresses,
    tries, timings, blank_cells). The reading fields take precedence."""
    base = capture.record() if capture is not None else {}
    timings = dict(base.get("timings") or {})
    if read_ms is not None:
        timings["read_ms"] = round(read_ms, 1)
    return {
        **base,
        "at": _iso(at),
        "trigger": trigger,  # "return" (return from a map) or "passive" (inventory opened by the user).
        "focus": capture is None or capture.reason != "no_focus",
        "grid": f"{grid[1]}x{grid[0]}" if grid else None,
        "timings": timings,
        "items": items,
        "uncertain": assessment.uncertain + assessment.blank if assessment else None,
        "quality": assessment.quality.value if assessment else "failed",
        "base_id": base_id if isinstance(base_id, (int, str)) else None,
        "base_age_s": round((at - base_at).total_seconds(), 1) if base_at else None,
        "gained": gained,
        "reason": reason,
    }


def base_event(at: datetime, fresh: bool, reason: str | None, tracker) -> dict:
    """capture_log line when the baseline changes state: `dirty` (with the reason) or `base_clean`.

    Reasons: moved (grid changed while visible), close_unread / leave_hideout (closed or left with a
    different, steady, unread frame), close_jump / leave_jump (closed or left right after a manual
    change, before the image settled), partial_read, map_exit, other_area, read_error,
    item_art_reload (new item art requires a fresh baseline).
    With `pending` (a map return waiting for a reading), the line means the return can no longer be
    proven and will close as unread (truediv/engine_proof.py): capture_saw_grid (capture
    saw the grid open without certifying a frame), close_unread / leave_hideout (the period the inventory was open ended
    without a complete reading), screen_blind / not_watching (the engine lost sight of the screen) and, between
    the first frame after opening and the reading, item_after_open (an item in a previously empty cell),
    item_gone_after_open (an occupied cell that became empty), hidden_at_open (a covered cell now showing an
    item), and stack_after_open (a stack with a different count)."""
    return {"at": _iso(at), "trigger": "passive", "event": "base_clean" if fresh else "dirty",
            "reason": reason, "base_id": tracker._last_ref if isinstance(tracker._last_ref, (int, str)) else None,
            "base_at": _iso(tracker.last_inventory_at), "pending": tracker.pending}
