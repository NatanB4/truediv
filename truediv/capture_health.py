"""Capture health (W1): the fraction of returns read and the most common failure reasons, from
`data/capture_log.jsonl` (and the `.1` left by rotation). Only reads the log, without affecting capture.

Return = a line with `trigger: "return"` and no `event`. Fully read = `quality: "complete"`
with no `reason`. Reasons come from returns and Hideout reads the player can fix.
Internal baseline events (`event: "dirty"` with `map_exit`, `close_jump`, and so on) are excluded.
"""

from collections import Counter
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path

# Codes the player can understand and act on (text and actions are in overlay/src/capture.js).
REASONS = (
    "no_focus", "left_hideout", "dark_screen", "key_blocked", "grid_timeout", "no_icons", "chat_open",
    "read_error", "blank_cells", "unread_items", "unique_reader_off", "no_base", "return_mismatch", "return_unproven",
    "mouse_over_items", "tooltip_covered", "tooltip_partial", "game_closed",
)
# Codes representing the same reason to the player count together (the top 3 does not repeat "lost focus").
ALIASES = {"game_unfocused": "no_focus"}
TOP = 3
HEALTHY = 0.98  # At or above this threshold, with enough returns, the panel simply says everything is up to date.
MIN_RETURNS = 5


def _at(record: dict) -> datetime | None:
    try:
        at = datetime.fromisoformat(record.get("at") or record.get("logged_at") or "")
    except (TypeError, ValueError):
        return None
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def read_records(path: Path) -> Iterator[dict]:
    """Log lines (rotated file first, to preserve order). Skips malformed lines."""
    for file in (path.with_name(path.name + ".1"), path):
        try:
            with file.open(encoding="utf-8") as stream:
                for line in stream:
                    try:
                        record = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(record, dict):
                        yield record
        except OSError:
            continue


def summarize(records: Iterable[dict], start: datetime | None = None, end: datetime | None = None) -> dict:
    """Returns, fully read returns, the rate, and the most common reasons in [start, end)."""
    returns = clean = 0
    reasons: Counter[str] = Counter()
    last: dict[str, str] = {}
    for record in records:
        if record.get("event"):
            continue  # Baseline state change for internal diagnostics.
        at = _at(record)
        if at is None or (start and at < start) or (end and at >= end):
            continue
        reason = ALIASES.get(record.get("reason"), record.get("reason"))
        if record.get("trigger") == "return":
            returns += 1
            if record.get("quality") == "complete" and not reason:
                clean += 1
        if reason in REASONS:
            reasons[reason] += 1
            last[reason] = at.astimezone(UTC).isoformat()
    rate = clean / returns if returns else None
    return {
        "returns": returns,
        "clean": clean,
        "rate": rate,
        "healthy": rate is not None and returns >= MIN_RETURNS and rate >= HEALTHY,
        "reasons": [{"code": code, "count": count, "last_at": last[code]} for code, count in reasons.most_common(TOP)],
    }


def health(path: Path, session_start: datetime | None, session_end: datetime | None, now: datetime) -> dict:
    """Summary for the session and the last 7 days in a single pass through the log."""
    records = list(read_records(path))
    return {
        "session": summarize(records, session_start, session_end),
        "week": summarize(records, now - timedelta(days=7), None),
    }
