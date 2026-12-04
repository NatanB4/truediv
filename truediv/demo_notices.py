"""Inbox and capture health in demo mode (W1), using the same components as the engine."""

from datetime import UTC, datetime, timedelta

from truediv.capture_health import summarize
from truediv.notices import NoticeDesk
from truediv.payloads import display_area
from truediv.quality_store import CellStatus
from truediv.runs import RunTracker


def demo_log(now: datetime) -> list[dict]:
    """A day of simulated returns. Most were read, with a mix of lost focus and missing or dirty baselines."""
    pattern = [None] * 14 + ["no_focus", "no_focus", "no_base", "left_hideout"]
    records = []
    for i, reason in enumerate(pattern):
        at = (now - timedelta(minutes=8 * (len(pattern) - i))).isoformat()
        quality = "failed" if reason in {"no_focus", "left_hideout"} else "complete"
        records.append({"at": at, "trigger": "return", "quality": quality, "reason": reason})
    records += [{"at": (now - timedelta(minutes=30 + i)).isoformat(), "trigger": "passive", "quality": "partial",
                 "reason": "mouse_over_items"} for i in range(2)]
    return records


class DemoNotices:
    def __init__(self, db) -> None:
        self.desk = NoticeDesk(db)
        self.lost: dict = {}  # Older map with no baseline (closed, with readings). Shows "Choose baseline".

    def seed_lost_return(self, run, session_id: int) -> None:
        """Notice of excluded loot on an already closed map in the session, as saved by the engine on the next reading."""
        key = (run.started_at.isoformat(), run.seed)
        self.lost[key] = {"name": display_area(run.area), "missing": 1, "at": run.started_at.astimezone(UTC).isoformat(),
                          "pending": False, "open": False, "can_rebase": True}
        at = (run.ended_at or run.started_at).astimezone(UTC).isoformat()
        self.desk.observe({"phase": "base", "reason": "no_base", "at": at}, key, session_id)

    def state(self, capture: dict, tracker: RunTracker, session_id: int, counts: dict, entries, missing=None) -> dict:
        runs = tracker.runs
        last = runs[-1] if runs else None
        self.desk.observe(capture, (last.started_at.isoformat(), last.seed) if last else None, session_id)
        # In demo, the return "fails" through the state.capture cycle, so the last map keeps waiting for a reading.
        waiting = last if capture.get("phase") == "failed" or capture.get("return_pending") else None
        current = tracker.current
        by_key = {}
        for r in runs:
            run_key = (r.started_at.isoformat(), r.seed)
            closed = r is not current and r is not waiting
            by_key[run_key] = {"name": display_area(r.area), "missing": r.missing_segments,
                               "at": r.started_at.astimezone(UTC).isoformat(), "pending": r is waiting, "open": not closed,
                               "can_rebase": closed and bool(entries(run_key))}
        for key, info in self.lost.items():  # Disappears when the baseline is chosen (missing returns to 0).
            by_key.setdefault(key, {**info, "missing": (missing(key) if missing else info["missing"])})
        pending = {k: counts.get(k, {}).get(CellStatus.PENDING, 0) for k in by_key}
        return self.desk.payload(session_id, by_key, pending)

    @staticmethod
    def health(now: datetime) -> dict:
        records = demo_log(now.astimezone(UTC))
        return {"type": "capture_health", "session_id": None, "session": summarize(records, now - timedelta(hours=3)),
                "week": summarize(records)}
