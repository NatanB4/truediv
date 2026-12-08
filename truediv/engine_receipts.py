"""The part of `Engine` for session receipts (F2) and CSV export."""

from datetime import datetime

from truediv.messages import say
from truediv import coverage
from truediv.run_check import unreadable
from truediv.session_receipt import csv_filename, csv_text, receipt

RECEIPT_COMMANDS = {"session_receipt", "session_csv"}


class ReceiptMixin:
    """Uses `sessions`, `store`, `tracker`, `stats`, `session_id`, `_history_runs`, and `emit` from `Engine`."""

    def _receipt_command(self, command: str, message: dict) -> None:
        session = message.get("session")
        session_id = session if isinstance(session, int) and not isinstance(session, bool) else self.session_id
        meta = self.sessions.get(session_id)
        if meta is None:
            self.emit({"type": "error", **say("engine.session.no_longer_exists")})
            return
        runs = self._history_runs(None, session_id)
        if command == "session_csv":
            broken = unreadable(self.store.db, session_id)
            self.emit({"type": "session_csv", "session": session_id, "filename": csv_filename(meta),
                       "text": csv_text(runs, broken, language=message.get("language")), "unreadable": len(broken)})
            return
        self.emit(self._receipt(meta, runs))

    def _receipt(self, meta: dict, runs: list[dict]) -> dict:
        stored = coverage.stored_figures(self.store.db)
        totals = {session: coverage.totals(figures) for session, figures in stored.items()}
        keys = ("profit_level", "rate_map", "rate_map_seconds", "rate_level")
        others = [{**s, **{key: totals.get(s["id"], {}).get(key) for key in keys}}
                  for s in self.sessions.list()
                  if s["id"] != meta["id"] and s["maps"] > s["unreadable"] and s["started_at"] < meta["started_at"]]
        # The active session comes from the tracker, as in live totals. Count the open map through now.
        closed, live = coverage.scope_figures(self.store.db, self.tracker, self.session_id, meta["id"],
                                              datetime.now().astimezone())
        figures = closed if live is None else [*closed, live]
        quality = getattr(self, "quality", None)
        return receipt(meta, runs, others, coverage.totals(figures, self.stats.pause_hideout),
                       quality.lost_cells(meta["id"]) if quality is not None else 0)

    def _receipt_after_close(self, session_id: int) -> None:
        """When a session has just closed (new session), send its receipt to the dashboard."""
        meta = self.sessions.get(session_id)
        if meta and meta["maps"] > 0:
            self.emit({**self._receipt(meta, self._history_runs(None, session_id)), "closed": True})
