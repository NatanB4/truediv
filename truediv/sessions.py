"""Sessões do jogador: um começo do zero escolhido por ele (não confundir com estratégia/perfil de custo).

Cada run tem `session_id`. Só existe uma sessão ativa (configuração
`active_session`); é nela que o motor grava os mapas novos. Ao abrir o app, a
configuração `session_on_open` diz o que fazer com a sessão anterior: perguntar
(`ask`, padrão: segue nela até a resposta), continuar ou começar uma nova.

Migração: bancos de antes das sessões têm runs sem `session_id`. Elas são
divididas pelos arquivamentos e aberturas do motor registrados no
`truediv.log` (cada abertura do motor começava uma sessão nova); o que vem
antes do primeiro registro vai para a sessão "Anterior". Só toca runs sem
sessão, então rodar de novo não muda nada.
"""

from __future__ import annotations

from bisect import bisect_right
from datetime import datetime
from pathlib import Path
import re

from truediv import coverage
from truediv.db_schema import ACTIVE_SETTING as ACTIVE_SETTING
from truediv.payloads import stacks
from truediv.quality_store import unread
from truediv.quotes import inventory_from_json
from truediv.run_check import LEAGUE, READABLE, START_INSTANT, aware
from truediv.runs import Run
from truediv.store import RunStore, history_record

OPEN_SETTING = "session_on_open"
OPEN_MODES = ("ask", "continue", "new")
OPEN_CHOICES = ("continue", "new")
# Com "Sempre perguntar": continua sem perguntar se a sessão anterior teve mapa há menos destes minutos
# (o app fechou e abriu de novo no meio do jogo). 0 desliga.
OPEN_RECENT_SETTING = "session_open_recent_min"
OPEN_RECENT_CHOICES = (0, 15, 30, 60)
OPEN_RECENT_DEFAULT = 30
DATE_NAME = "date"
PREVIOUS_NAME = "previous"
MAX_NAME = 60
# Linhas do truediv.log que começavam uma sessão nova antes desta versão.
_BOUNDARY = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}[+-]\d{4}) (?:Lendo |Sessão arquivada)")


class SessionError(ValueError):
    """Pedido inválido (nome vazio, sessão inexistente): vira mensagem para o usuário."""


def session_identity(session: dict) -> dict:
    return {key: session[key] for key in ("id", "name", "name_kind", "started_at") if key in session}


def log_boundaries(paths: list[Path]) -> list[datetime]:
    """Instantes em que uma sessão começava (abertura do motor ou arquivamento), em ordem."""
    found = []
    for path in paths:
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            match = _BOUNDARY.match(line)
            if match:
                found.append(datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S%z"))
    return sorted(found)


def migrate(store: RunStore, boundaries: list[datetime]) -> int:
    """Põe em sessões as runs sem `session_id`; devolve quantas sessões criou. Idempotente."""
    rows = store.db.execute(
        f"SELECT started_at, seed, ended_at FROM runs WHERE session_id IS NULL AND {READABLE} ORDER BY started_at").fetchall()
    if not rows:
        return 0
    groups: dict[int, list[tuple]] = {}
    for row in rows:
        groups.setdefault(bisect_right(boundaries, aware(row[0])), []).append(row)
    with store.db:  # tudo ou nada
        for index, group in groups.items():
            ends = [row[2] for row in group if row[2]]
            kind = PREVIOUS_NAME if index == 0 else DATE_NAME
            cursor = store.db.execute("INSERT INTO sessions (name, name_kind, started_at, ended_at) VALUES ('', ?, ?, ?)",
                                      (kind, group[0][0], max(ends) if ends else group[-1][0]))
            store.db.executemany("UPDATE runs SET session_id = ? WHERE started_at = ? AND seed = ?",
                                 [(cursor.lastrowid, row[0], row[1]) for row in group])
    return len(groups)


_RUN_COLUMNS = ("area", "seed", "started_at", "ended_at", "entries", "deaths", "map_seconds", "loot_json",
                "missing_segments", "cost_json", "consumed_json", "stale_entries_json", "hideout_seconds",
                "excluded_json", "area_level", "loading_seconds", "death_seconds", "league", "league_confirmed",
                "quotes_json", "consumption_pending")


class SessionStore:
    """SQL das sessões (tabela `sessions` do RunStore)."""

    def __init__(self, store: RunStore) -> None:
        self.store = store
        self.db = store.db

    def create(self, name: str | None, at: datetime, league: str | None = None) -> int:
        """`league`: a liga em uso ao começar (None = não registrada)."""
        cursor = self.db.execute("INSERT INTO sessions (name, name_kind, started_at, league) VALUES (?, ?, ?, ?)",
                                 (name or "", DATE_NAME if name is None else None, at.isoformat(), league))
        self.store.commit()
        return cursor.lastrowid

    def set_league(self, session_id: int, league: str | None) -> None:
        """Só para sessão ainda sem mapas: com mapas, a liga de cada um é a que vale."""
        self.db.execute("UPDATE sessions SET league = ? WHERE id = ?", (league, session_id))
        self.db.commit()

    def leagues(self, session_id: int | None = None) -> dict[int, list[dict]]:
        """Por sessão, as ligas dos mapas dela, na ordem em que apareceram (None = não registrada)."""
        rows = self.db.execute(
            f"""SELECT session_id, {LEAGUE} AS name, COUNT(*) FROM runs
               WHERE session_id IS NOT NULL AND {READABLE} AND (? IS NULL OR session_id = ?)
               GROUP BY session_id, name ORDER BY MIN(started_at)""", (session_id, session_id)).fetchall()
        found: dict[int, list[dict]] = {}
        for session, league, maps in rows:
            found.setdefault(session, []).append({"league": league, "maps": maps})
        return found

    _LIST = """SELECT id, name, name_kind, started_at, ended_at, league FROM sessions
               WHERE (? IS NULL OR id = ?) ORDER BY started_at DESC, id DESC"""

    def get(self, session_id: int | None) -> dict | None:
        if session_id is None:
            return None
        found = self._select(session_id)
        return found[0] if found else None

    def list(self) -> list[dict]:
        """Sessões com mapas e lucro (loot − custo), a mais recente primeiro. `maps` são todos os da sessão, os que
        saem com ela numa exclusão; `unreadable`: quantos deles não dá para somar e ficam fora do lucro."""
        return self._select(None)

    def _select(self, session_id: int | None) -> list[dict]:
        rows = self.db.execute(self._LIST, (session_id, session_id)).fetchall()
        leagues = self.leagues(session_id)
        figures = coverage.stored_figures(self.db, session_id)
        sums = {row[0]: coverage.totals(figures.get(row[0], ())) for row in rows}
        # `league`: a da sessão ao começar; `leagues`: as dos mapas (mais de uma se a liga foi trocada no meio).
        return [{"id": i, "name": name, "name_kind": kind, "started_at": started, "ended_at": ended,
                 "maps": sums[i]["runs"] + sums[i]["unreadable"],
                 "profit_divine": sums[i]["loot_divine"], "unreadable": sums[i]["unreadable"],
                 "league": league, "leagues": leagues.get(i, [])}
                for i, name, kind, started, ended, league in rows]

    def identity(self, session_id: int) -> dict:
        """Dados do nome no estado ao vivo, sem somar os mapas."""
        fields = ("id", "name", "name_kind", "started_at")
        row = self.db.execute(f"SELECT {', '.join(fields)} FROM sessions WHERE id = ?", (session_id,)).fetchone()
        return dict(zip(fields, row)) if row else {"id": session_id, "name": ""}

    def rename(self, session_id: int, name: str) -> None:
        self.db.execute("UPDATE sessions SET name = ?, name_kind = NULL WHERE id = ?", (name, session_id))
        self.db.commit()

    def set_ended(self, session_id: int, at: datetime | None) -> bool:
        cursor = self.db.execute("UPDATE sessions SET ended_at = ? WHERE id = ?",
                                 (at.isoformat() if at else None, session_id))
        self.store.commit()
        return cursor.rowcount != 0

    def delete(self, session_id: int) -> None:
        """Apaga a sessão e os mapas dela: somem de todas as vistas e estatísticas."""
        picks = self.db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'unique_picks'").fetchone()
        with self.db:
            if picks:  # únicos não identificados dos mapas da sessão (v5)
                self.db.execute("DELETE FROM unique_picks WHERE (run_started_at, run_seed) IN "
                                "(SELECT started_at, seed FROM runs WHERE session_id = ?)", (session_id,))
            self.db.execute("DELETE FROM runs WHERE session_id = ?", (session_id,))
            self.db.execute("DELETE FROM sessions WHERE id = ?", (session_id,))

    def runs(self, session_id: int, *, key: tuple[str, int] | None = None) -> list[Run]:
        """Mapas da sessão em ordem, prontos para o RunTracker continuar (sem os que não dá para somar, que ficam no
        banco como estão: um número desses no tracker estragaria os totais ao vivo). O mapa ainda aberto com leitura
        que não se lê inteira vem marcado (sem gravar): nunca confirmado nem firme."""
        exact = "AND started_at = ? AND seed = ?" if key is not None else ""
        rows = self.db.execute(
            f"""SELECT {', '.join(_RUN_COLUMNS)}
               FROM runs WHERE session_id = ? AND {READABLE} {exact}
               ORDER BY {START_INSTANT}, started_at, seed""", (session_id, *(key or ()))).fetchall()
        result = []
        check = self.db.check
        for number, row in enumerate(check.rows(_RUN_COLUMNS, rows), start=1):
            (area, seed, started, ended, entries, deaths, seconds, loot, missing, cost, consumed, stale,
             hideout, excluded, level, loading, death, league, confirmed, quotes, consumption_pending) = row
            parsed = history_record((started, seed, area, ended, entries, deaths, seconds, 0.0, loot, missing,
                                     cost, consumed, stale, excluded))
            if not ended and not missing and unread(self.db, (started, seed)):
                missing = 1
            result.append(Run(number, area, seed, aware(started), aware(ended) if ended else None, entries,
                              deaths, seconds, stacks(parsed["loot"], quotes), missing, parsed["cost"],
                              inventory_from_json(parsed["consumed"]), parsed["stale_baseline_entries"], hideout,
                              parsed["excluded"], level, loading, death, league, bool(confirmed),
                              damaged=(started, seed) in check.damaged, consumption_pending=bool(consumption_pending)))
        return result
