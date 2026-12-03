"""Cache do comando `history`: cada run do SQLite vira payload uma vez só.

A run é refeita quando a linha crua dela no banco muda (fechou, mudou o custo,
ganhou loot). O que não está na linha (cotações, fonte de preço, catálogo de
únicos) entra no `token`: quando ele muda, tudo é refeito.
"""

from typing import Callable, Hashable

from truediv.store import HISTORY_LIMIT, RunStore, history_record


class HistoryCache:
    def __init__(self, store: RunStore, build: Callable[[dict], dict], token: Callable[[], Hashable]) -> None:
        self.store = store
        self.build = build  # registro do banco → payload (Payloads.record)
        self.token = token
        self._token: Hashable = None
        self._runs: dict[tuple, tuple[tuple, dict]] = {}  # (started_at, seed) → (linha crua, payload)

    def runs(self, since: str | None, session_id: int | None = None) -> list[dict]:
        """Payloads de todos os mapas, sem o teto da lista (recibo e CSV); sem sessão, de todas. Os que não cabem na
        lista não ficam guardados."""
        self._refresh()
        rows = self.store.history_rows(since, -1, session_id)
        return [self._payload(row, keep=index < HISTORY_LIMIT) for index, row in enumerate(rows)]

    def page(self, since: str | None, session_id: int | None = None) -> tuple[list[dict], list[tuple]]:
        """Os payloads da lista do `history` (os `HISTORY_LIMIT` mapas mais recentes) e as linhas cruas dos mapas do
        período que não cabem nela, da mesma leitura."""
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
