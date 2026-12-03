"""Caixa de avisos e saúde da captura no modo demo (W1): as mesmas peças do motor."""

from datetime import UTC, datetime, timedelta

from truediv.capture_health import summarize
from truediv.notices import NoticeDesk
from truediv.payloads import display_area
from truediv.quality_store import CellStatus
from truediv.runs import RunTracker


def demo_log(now: datetime) -> list[dict]:
    """Um dia de voltas simuladas: a maioria lida, com foco perdido, base faltando e base suja."""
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
        self.lost: dict = {}  # mapa antigo sem base (fechado, com leituras): mostra "Escolher a base"

    def seed_lost_return(self, run, session_id: int) -> None:
        """Aviso de loot de fora num mapa já fechado da sessão, como o motor grava na leitura seguinte."""
        key = (run.started_at.isoformat(), run.seed)
        self.lost[key] = {"name": display_area(run.area), "missing": 1, "at": run.started_at.astimezone(UTC).isoformat(),
                          "pending": False, "open": False, "can_rebase": True}
        at = (run.ended_at or run.started_at).astimezone(UTC).isoformat()
        self.desk.observe({"phase": "base", "reason": "no_base", "at": at}, key, session_id)

    def state(self, capture: dict, tracker: RunTracker, session_id: int, counts: dict, entries, missing=None) -> dict:
        runs = tracker.runs
        last = runs[-1] if runs else None
        self.desk.observe(capture, (last.started_at.isoformat(), last.seed) if last else None, session_id)
        # No demo a volta "falha" pelo ciclo do state.capture: o último mapa fica esperando leitura.
        waiting = last if capture.get("phase") == "failed" or capture.get("return_pending") else None
        current = tracker.current
        by_key = {}
        for r in runs:
            run_key = (r.started_at.isoformat(), r.seed)
            closed = r is not current and r is not waiting
            by_key[run_key] = {"name": display_area(r.area), "missing": r.missing_segments,
                               "at": r.started_at.astimezone(UTC).isoformat(), "pending": r is waiting, "open": not closed,
                               "can_rebase": closed and bool(entries(run_key))}
        for key, info in self.lost.items():  # some quando a base for escolhida (missing volta a 0)
            by_key.setdefault(key, {**info, "missing": (missing(key) if missing else info["missing"])})
        pending = {k: counts.get(k, {}).get(CellStatus.PENDING, 0) for k in by_key}
        return self.desk.payload(session_id, by_key, pending)

    @staticmethod
    def health(now: datetime) -> dict:
        records = demo_log(now.astimezone(UTC))
        return {"type": "capture_health", "session_id": None, "session": summarize(records, now - timedelta(hours=3)),
                "week": summarize(records)}
