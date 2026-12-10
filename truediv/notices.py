"""Session inbox (W1): what needs the player's attention, with the action that resolves it.

Breu's speech bubble disappears within seconds. The notice stays here until resolved or dismissed. Only observes
`state.capture` and run state without affecting capture:
- Unread return (`failed`) or lost baseline (`base` with `no_base`/`return_mismatch`/`return_unproven`):
  show the reading issue while the map still has a missing or pending return.
- Pending reading (`pending`): resolved by the next complete reading.
- Unread items (F1) in a session map: resolved when all cells have been reviewed.
"""

from datetime import UTC, datetime
from enum import StrEnum
import sqlite3

from truediv import db_schema
from truediv.capture_status import RELOG_RETURN, RETURN_UNPROVEN, TOOLTIP_REASONS

MAX_SHOWN = 30
LOST_RETURN = {"no_base", "return_mismatch", "return_unproven"}  # New baseline, but the previous return was omitted.
UNKNOWN_CELLS = "unknown_cells"


class Status(StrEnum):
    OPEN = "open"
    RESOLVED = "resolved"
    DISMISSED = "dismissed"


class Action(StrEnum):
    BASE = "base"  # Choose the map's baseline ("Review profit" panel).
    LABEL = "label"  # Label the map's unread items.
    WAIT = "wait"  # Resolves automatically on the next complete reading (can only be dismissed).
    AFTER_MAP = "after_map"  # Map still open. Choose a baseline after it ends.


def _utc(at: datetime) -> str:
    return at.astimezone(UTC).isoformat()


class NoticeDesk:
    def __init__(self, db: sqlite3.Connection) -> None:
        self.db = db
        db_schema.ensure_notice_tables(db)  # The table belongs to schema version 3 (truediv/db_schema.py).
        self._seen: tuple | None = None  # Last observed phase (do not save the same one twice).

    # State observation.
    def observe(self, capture: dict | None, run_key: tuple[str, int] | None, session_id: int | None) -> bool:
        """Records a notice for a new `state.capture` phase. Returns True if anything changed."""
        if not capture or not capture.get("phase"):
            return False
        phase, reason = capture["phase"], capture.get("reason")
        marker = (capture.get("at"), phase, reason, capture.get("return_pending"))
        if marker == self._seen:
            return False
        changed = self._record(capture, run_key, session_id)
        self._seen = marker  # Only after saving. When the database is locked, retry the notice.
        return changed

    def _record(self, capture: dict, run_key: tuple[str, int] | None, session_id: int | None) -> bool:
        phase, reason = capture["phase"], capture.get("reason")
        if phase == "pending" and reason in TOOLTIP_REASONS and not capture.get("return_pending"):
            phase = "base"  # Definitive partial profit, even before a new baseline.
        at = capture.get("at") or _utc(datetime.now(UTC))
        if phase in {"base", "done"} and (not reason or reason in TOOLTIP_REASONS):
            # Complete reading. Resolves pending baseline issues.
            cursor = self.db.execute("UPDATE notices SET status = ? WHERE status = ? AND phase = 'pending' AND session_id IS ?",
                                     (Status.RESOLVED, Status.OPEN, session_id))
            if not reason:
                self.db.commit()
                return cursor.rowcount > 0
        if not reason or phase not in {"failed", "pending", "base"} or (
                phase == "base" and reason not in LOST_RETURN and reason not in TOOLTIP_REASONS):
            return False
        if run_key is not None and phase in {"base", "failed"}:
            self.db.execute(
                """UPDATE notices SET status = ? WHERE status = ? AND session_id IS ?
                   AND phase = 'pending' AND reason IN (?, ?) AND run_started_at = ? AND run_seed = ?""",
                (Status.RESOLVED, Status.OPEN, session_id, RELOG_RETURN, RETURN_UNPROVEN, *run_key))
        # A pending or lost return belongs to a map. A dirty Hideout baseline does not.
        mapped = phase in {"failed", "base"} or bool(capture.get("return_pending"))
        started_at, seed = run_key if (mapped and run_key) else (None, None)
        # One notice per map and phase (the latest reason wins). One per reason for a dirty Hideout baseline.
        key = f"{phase}:{started_at}|{seed}" if started_at else f"{phase}:{reason}"
        cursor = self.db.execute(
            "UPDATE notices SET at = ?, reason = ?, attempts = attempts + 1 WHERE key = ? AND status = ? AND session_id IS ?",
            (at, reason, key, Status.OPEN, session_id))
        if cursor.rowcount == 0:
            self.db.execute(
                "INSERT INTO notices (key, session_id, at, phase, reason, run_started_at, run_seed) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (key, session_id, at, phase, reason, started_at, seed))
        self.db.commit()
        return True

    def dismiss(self, notice_id: int | str, session_id: int | None) -> bool:
        """Dismisses a stored notice (ID) or a derived notice ("cells:<started_at>|<seed>")."""
        if isinstance(notice_id, int) and not isinstance(notice_id, bool):
            cursor = self.db.execute("UPDATE notices SET status = ? WHERE id = ? AND status = ?",
                                     (Status.DISMISSED, notice_id, Status.OPEN))
        elif isinstance(notice_id, str) and notice_id.startswith("cells:"):
            started_at, _, seed = notice_id.removeprefix("cells:").rpartition("|")
            if not seed.lstrip("-").isdigit():
                return False
            cursor = self.db.execute(
                "INSERT INTO notices (key, session_id, at, phase, reason, run_started_at, run_seed, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (notice_id, session_id, _utc(datetime.now(UTC)), "cells", UNKNOWN_CELLS, started_at, int(seed), Status.DISMISSED))
        else:
            return False
        self.db.commit()
        return cursor.rowcount > 0

    # List for the dashboard.
    def pending_relog_at(self, session_id: int | None, run_key: tuple[str, int]) -> datetime | None:
        row = self.db.execute(
            """SELECT at FROM notices WHERE session_id IS ? AND run_started_at = ? AND run_seed = ?
               AND status = ? AND phase = 'pending' AND reason IN (?, ?) ORDER BY id DESC LIMIT 1""",
            (session_id, *run_key, Status.OPEN, RELOG_RETURN, RETURN_UNPROVEN)).fetchone()
        try:
            return datetime.fromisoformat(row[0]) if row else None
        except (TypeError, ValueError):
            return None

    def payload(self, session_id: int | None, runs: dict[tuple[str, int], dict], pending_cells: dict[tuple[str, int], int]) -> dict:
        """`runs`: session maps by key ({name, missing, at, pending, open, can_rebase}). `pending_cells`: visible cells.
        `pending`: the map return still awaits reading (the entry becomes "no baseline" only on the next map)."""
        rows = self.db.execute(
            """SELECT id, key, at, phase, reason, run_started_at, run_seed, status, attempts FROM notices
               WHERE session_id IS ? ORDER BY at DESC LIMIT 200""", (session_id,)).fetchall()
        dismissed = {row[1] for row in rows if row[7] == Status.DISMISSED}
        items = []
        for notice_id, _key, at, phase, reason, started_at, seed, status, attempts in rows:
            if status != Status.OPEN:
                continue
            run = runs.get((started_at, seed)) if started_at else None
            if phase == "pending" and reason in {RELOG_RETURN, RETURN_UNPROVEN} and (
                    not run or run.get("relog_reason") != reason):
                if not run or not run["missing"]:
                    continue
                # Restart leaves the prior entry unread. A later read cannot confirm its character.
                phase, reason = "failed", RETURN_UNPROVEN
            if run is not None and phase in {"failed", "base"} and not run["missing"] and not run.get("pending"):
                continue  # The map gained a baseline or the return was read later. The notice no longer applies.
            if phase == "base" and reason in TOOLTIP_REASONS:
                action = None  # A later reading does not certify covered cells from the return.
            elif run is not None and phase in {"failed", "base"}:
                # Choose a baseline only once the map is closed and has saved readings. Until then, wait for it to end.
                action = Action.BASE if run.get("can_rebase") else Action.AFTER_MAP if run.get("open") else None
            else:
                action = Action.WAIT if phase == "pending" else None
            items.append({"id": notice_id, "at": at, "phase": phase, "reason": reason, "action": action, "attempts": attempts,
                          "run": {"started_at": started_at, "seed": seed, "name": run["name"]} if run else None})
        for (started_at, seed), count in pending_cells.items():
            key = f"cells:{started_at}|{seed}"
            run = runs.get((started_at, seed))
            if count and run is not None and key not in dismissed:
                items.append({"id": key, "at": run["at"], "phase": "cells", "reason": UNKNOWN_CELLS, "action": Action.LABEL,
                              "count": count, "run": {"started_at": started_at, "seed": seed, "name": run["name"]}})
        items.sort(key=lambda item: item["at"] or "", reverse=True)
        return {"open": len(items), "items": items[:MAX_SHOWN]}
