"""Part of `Engine` for capture health and the inbox (W1). Reads only the log and state."""

from datetime import UTC, datetime
import sqlite3

from truediv.capture_status import RELOG_RETURN, RETURN_UNPROVEN, capture_state
from truediv.capture_health import health
from truediv.payloads import display_area
from truediv.quality_store import CellStatus, RunKey

NOTICE_COMMANDS = {"capture_health", "notice_dismiss"}


class NoticesMixin:
    """Uses `notices` (NoticeDesk), `tracker`, `quality`, `sessions`, `session_id`, `capture_log_path`, and `emit`."""

    def _restore_relog_capture(self) -> None:
        """The engine restarted before the last return's character could be confirmed."""
        run = self.tracker.runs[-1] if self.tracker.runs else None
        if run is None or not run.missing_segments:
            return
        key = run.started_at.isoformat(), run.seed
        at = self.notices.pending_relog_at(self.session_id, key)
        if at is not None:
            self.capture_status = capture_state("failed", at, reason=RETURN_UNPROVEN)
            self._capture_run_key = key

    def _notices_state(self) -> dict:
        """Observes the current capture phase and builds the active session's inbox."""
        runs = self.tracker.runs
        last = runs[-1] if runs else None
        key = (last.started_at.isoformat(), last.seed) if last else None
        capture = self.capture_status
        capture_key = getattr(self, "_capture_run_key", None)
        if (capture or {}).get("phase") == "pending" and capture.get("reason") in {RELOG_RETURN, RETURN_UNPROVEN}:
            capture = self._visible_capture(datetime.now(UTC))
        self.notices.observe(capture, capture_key or key, self.session_id)
        waiting = self.tracker.current if self.tracker.pending else None
        current = self.tracker.current
        by_key = {}
        for r in runs:
            run_key = (r.started_at.isoformat(), r.seed)
            closed = r is not current and r is not waiting
            by_key[run_key] = {"name": display_area(r.area), "missing": r.missing_segments,
                               "at": r.started_at.astimezone(UTC).isoformat(), "pending": r is waiting, "open": not closed,
                               "relog_reason": ((capture or {}).get("reason") if r is waiting and
                                                self.tracker.relog_can_confirm is not None else None),
                               # Choosing a baseline requires a closed map and its stored return reading.
                               "can_rebase": closed and self._has_entries(run_key)}
        counts = self.quality.counts()
        pending = {k: counts.get(k, {}).get(CellStatus.PENDING, 0) for k in by_key}
        return self.notices.payload(self.session_id, by_key, pending)

    def _has_entries(self, run_key: RunKey) -> bool:
        try:
            return bool(self.quality.entries(run_key))
        except sqlite3.DataError:  # Unreadable reading. Choosing it as a baseline would be rejected.
            return False

    def _notice_command(self, command: str, message: dict) -> None:
        if command == "notice_dismiss":
            if self.notices.dismiss(message.get("id"), self.session_id):
                self.publish(force=True)
            return
        session = message.get("session")
        session_id = session if isinstance(session, int) and not isinstance(session, bool) else self.session_id
        meta = self.sessions.get(session_id) if session_id is not None else None
        start = datetime.fromisoformat(meta["started_at"]) if meta else None
        end = datetime.fromisoformat(meta["ended_at"]) if meta and meta["ended_at"] else None
        self.emit({"type": "capture_health", "session_id": session_id,
                   **health(self.capture_log_path, start, end, datetime.now(UTC))})
