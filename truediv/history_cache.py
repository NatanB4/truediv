"""`history` command cache: render each SQLite run as a payload once.

Rebuild a run when its raw database row changes (closed, cost changed, or
loot added). Data outside the row (quotes, price source, unique catalog)
goes into the `token`. When it changes, rebuild everything.
"""

from typing import Callable, Hashable

from truediv.store import HISTORY_LIMIT, RunStore, history_record


class HistoryCache:
    def __init__(self, store: RunStore, build: Callable[[dict], dict], token: Callable[[], Hashable]) -> None:
        self.store = store
        self.build = build  # Database record → payload (Payloads.record).
        self.token = token
        self._token: Hashable = None
        self._runs: dict[tuple, tuple[tuple, dict]] = {}  # (started_at, seed) → (raw row, payload)

    def runs(self, since: str | None, session_id: int | None = None) -> list[dict]:
        """Payloads for all maps, without the list limit (receipt and CSV). Without a session, include every session.
        Maps outside the list are not cached."""
        self._refresh()
        rows = self.store.history_rows(since, -1, session_id)
        return [self._payload(row, keep=index < HISTORY_LIMIT) for index, row in enumerate(rows)]

    def page(self, since: str | None, session_id: int | None = None) -> tuple[list[dict], list[tuple]]:
        """Payloads for the `history` list (the `HISTORY_LIMIT` most recent maps), and raw rows from the same
        read for maps in the period that do not fit the list."""
        self._refresh()
        rows = self.store.history_rows(since, -1, session_id)
        return [self._payload(row) for row in rows[:HISTORY_LIMIT]], rows[HISTORY_LIMIT:]

    def _refresh(self) -> None:
        token = self.token()
        if token != self._token:
            self._token, self._runs = token, {}

    def _payload(self, row: tuple, keep: bool = True) -> dict:
        cached = self._runs.get(row[:2])
        if cached is None or cached[0] != row:
            cached = (row, self.build(history_record(row)))
            if keep:
                self._runs[row[:2]] = cached
        return cached[1]
