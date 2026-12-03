"""Regra única do que conta nos números do TrueDiv e o relógio da sessão.

Estado de um mapa (`RunState`, o campo `state` de cada mapa na dashboard e no overlay):
- `waiting` (aguardando): a entrada em andamento ainda não tem a volta lida (o jogador está no
  mapa, ou voltou e a leitura está pendente). O que aparece é só o custo de entrada;
- `partial` (lucro parcial): alguma entrada ficou sem leitura (`missing_segments`), ou o mapa
  ficou aberto sem ser o mapa em andamento (o motor fechou sem encerrá-lo). O loot é um piso;
- `confirmed`: todas as entradas lidas. Loot zero aqui é zero confirmado.

O que cada número usa, igual no acumulado ao vivo, no recibo, na tabela e nas estatísticas:
- totais (lucro, loot, custo, mapas, mortes, tempo em mapa e de sessão): todos os mapas, com a
  contagem por estado ao lado (`coverage`) para o jogador ver quantos sustentam o número;
- taxas (Div/h em mapa e com Hideout) e comparação entre sessões (G2, decisão do usuário de 30/11/2026):
  ficam de fora só os mapas de lucro "?" (leitura incompleta ou mais da metade do loot sem preço,
  confidence.py) e o que ainda espera a volta. O lucro e o tempo saem dos mesmos mapas; `counted` e
  `left_out` (em `coverage`) dizem quantos entraram e quantos "?" ficaram de fora, e o mapa "~" entra e
  marca a taxa (`rate_level`). Sem mapa nenhum, a taxa não existe (None, nunca 0);
- percentis, medianas e taxas por mapa, estratégia e nível (stats.py, map_median.py): os mesmos mapas da
  taxa, já fechados (`COUNTED_SQL`); o mapa aberto entra ao fechar, porque uma reentrada ainda muda o lucro;
- melhor mapa: os confirmados (o selo dele vai junto); drops por mapa (map_drops.py): os confirmados e
  fechados (`CLOSED_CONFIRMED_SQL`);
- selo de confiança (firme, estimado, incompleto): segue o estado. O mapa parcial nunca é firme, e o aguardando
  fica fora só da contagem de firmes: a dúvida dele ("~" ou "?") conta, porque o que ele já trouxe está no total
  (`in_seal`; no CSV ele sai "aguardando a volta"). Só com ele, sem dúvida nenhuma, ainda não há selo.

Mapa que não dá para somar (número não finito, data ou JSON ilegível; truediv/run_check.py) fica fora de
tudo isso, em todas as telas, e conta em `unreadable`.

Relógio da sessão: a soma das janelas dos mapas (do mapa carregar até o próximo carregar ou a
sessão fechar; no mapa aberto, até agora). É a mesma janela da Div/h com Hideout por mapa. Tempo
com o motor fechado não entra: ao sair o motor fecha o mapa aberto, e o mapa que ficou aberto
numa queda é fechado no último instante visto quando a sessão dele volta a ser a ativa ou é
encerrada na abertura do app (`QualityMixin._settle_open_run`). Limite: se o motor reabre em
menos de 30 min e a sessão continua, o mapa segue aberto para a reentrada e o intervalo conta. O
mesmo vale para o mapa que fechou ao sair do app e é reencontrado na mesma instância nesse prazo
(`RunTracker._closed_map`): ele volta a abrir sem cobrar de novo, e o intervalo fechado conta.
"""

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
import math
import sqlite3

from truediv.confidence import Level
from truediv.costs import RunCost
from truediv.run_check import IN_PERIOD, READABLE, aware, rows as clean_rows, sound, unreadable
from truediv.run_level import LEVEL

MIN_RATE_SECONDS = 60.0  # abaixo disto a taxa por hora é ruído: fica sem valor (com 60 s exatos, ela existe)
# Mapa fechado, com todas as entradas lidas e que dá para somar: a base dos drops por mapa.
CLOSED_CONFIRMED_SQL = f"ended_at IS NOT NULL AND missing_segments = 0 AND {READABLE}"
# O mesmo, sem os de lucro "?": a base dos percentis, das medianas e das taxas por mapa.
COUNTED_SQL = f"{CLOSED_CONFIRMED_SQL} AND {LEVEL} != '{Level.UNKNOWN.value}'"


class RunState(StrEnum):
    WAITING = "waiting"
    PARTIAL = "partial"
    CONFIRMED = "confirmed"


def run_state(missing: int, *, closed: bool, live: bool = False, waiting: bool = False) -> RunState:
    """`live`: é o mapa aberto do tracker (o motor sabe o que falta nele); `waiting`: a entrada em
    andamento dele ainda não tem a volta lida."""
    if live and waiting:
        return RunState.WAITING
    if missing > 0 or not (closed or live):
        return RunState.PARTIAL
    return RunState.CONFIRMED


def in_seal(state: RunState | str, level: str) -> bool:
    """O mapa conta no selo de um conjunto (sessão, período, recibo)? Enquanto espera a volta ele não é firme ainda, e a
    dúvida dele conta. A tela usa a mesma regra (`inSeal`, coverage.js)."""
    return state != RunState.WAITING or level != Level.FIRM


@dataclass(frozen=True)
class Figures:
    """Os números de um mapa que entram nas somas."""

    state: RunState
    loot: float  # loot contado (sem os itens "não foi drop")
    cost: float
    map_seconds: float
    window_seconds: float  # do mapa carregar até o próximo carregar (aberto: até agora)
    hideout_seconds: float = 0.0
    deaths: int = 0
    level: Level = Level.FIRM  # o do selo do mapa (run_level.py)

    @property
    def in_rate(self) -> bool:
        """Entra no Div/h: o resultado está lido e o lucro não é "?"."""
        return self.state is RunState.CONFIRMED and self.level is not Level.UNKNOWN

    @property
    def left_out(self) -> bool:
        """Ficou fora do Div/h por ser "?". O que espera a volta não conta aqui: ainda não tem resultado."""
        return self.state is not RunState.WAITING and not self.in_rate

    @property
    def sound(self) -> bool:
        """Dá para somar (run_check.py)? O mapa que não dá fica fora das somas e conta em `unreadable`."""
        return sound(self.loot, self.cost, self.map_seconds, self.window_seconds, self.hideout_seconds, self.deaths)

    @property
    def profit(self) -> float:
        return self.loot - self.cost

    def real_seconds(self, pause_hideout: bool) -> float:
        return max(0.0, self.window_seconds - (self.hideout_seconds if pause_hideout else 0.0))


# Um mapa que não dá para somar: só entra na contagem `unreadable`.
UNREADABLE = Figures(RunState.PARTIAL, math.nan, 0.0, 0.0, 0.0)


def per_hour(profit: float, seconds: float) -> float | None:
    """A taxa por hora, ou None sem tempo para ela existir. A mesma regra do `perTime` da tela (format.js)."""
    return profit / (seconds / 3600) if seconds >= MIN_RATE_SECONDS else None


def rate_level(levels: Iterable[Level]) -> str | None:
    """A marca de uma taxa: "approx" ("~") se algum mapa dela é "~"; None sem mapa nenhum."""
    found = set(levels)
    return (Level.APPROX if Level.APPROX in found else Level.FIRM).value if found else None


def profit_level(levels: Iterable[Level | str | None]) -> str | None:
    """Marca dos totais de lucro, incluindo valores incompletos ou mapas que não se leem."""
    found = set(levels)
    return next((level.value for level in (Level.UNKNOWN, Level.APPROX, Level.FIRM) if level in found), None)


def window_seconds(started_at: datetime, ended_at: datetime | None, map_seconds: float) -> float:
    """Janela do mapa; sem fim conhecido (mapa que ficou aberto), só o tempo dentro dele."""
    span = (ended_at - started_at).total_seconds() if ended_at is not None else 0.0
    return max(span, map_seconds)


def totals(runs: Iterable[Figures], pause_hideout: bool = False) -> dict:
    """Somas e taxas de um conjunto de mapas (a sessão ao vivo, um recibo, uma sessão anterior)."""
    every = list(runs)
    rows = [row for row in every if row.sound]
    counted = [row for row in rows if row.in_rate]
    rate_divine = sum(row.profit for row in counted)
    rate_map_seconds = sum(row.map_seconds for row in counted)
    rate_real_seconds = sum(row.real_seconds(pause_hideout) for row in counted)
    return {
        "runs": len(rows),
        "unreadable": len(every) - len(rows),
        # Por estado e, à parte, o que sustenta as taxas: quantos entraram e quantos "?" ficaram de fora.
        "coverage": {**{state.value: sum(1 for row in rows if row.state is state) for state in RunState},
                     "counted": len(counted), "left_out": sum(1 for row in rows if row.left_out)},
        "loot_divine": sum(row.profit for row in rows),  # lucro líquido: loot − custo
        "profit_level": profit_level(row.level for row in rows) if len(rows) == len(every) else Level.UNKNOWN.value,
        "gross_divine": sum(row.loot for row in rows),
        "cost_divine": sum(row.cost for row in rows),
        "deaths": sum(row.deaths for row in rows),
        "map_seconds": sum(row.map_seconds for row in rows),
        "session_seconds": sum(row.window_seconds for row in rows),
        # Com a pausa do Hideout ligada, o tempo parado no Hideout sai do tempo real.
        "real_seconds": sum(row.real_seconds(pause_hideout) for row in rows),
        # Numerador e denominadores das taxas: só os mapas que entram nelas.
        "rate_divine": rate_divine,
        "rate_map_seconds": rate_map_seconds,
        "rate_real_seconds": rate_real_seconds,
        "rate_map": per_hour(rate_divine, rate_map_seconds),
        "rate_real": per_hour(rate_divine, rate_real_seconds),
        "rate_level": rate_level(row.level for row in counted),
    }


def tracker_figures(tracker, now: datetime) -> list[Figures]:
    """Os mapas da sessão ativa (`RunTracker`), com o mapa aberto contado até agora."""
    rows = []
    for run in tracker.runs:
        live = run is tracker.current
        map_seconds = tracker.map_seconds_now(now) if live else run.map_seconds
        rows.append(Figures(
            run_state(run.missing_segments, closed=run.ended_at is not None, live=live, waiting=tracker.waiting),
            run.loot_divine, run.cost_divine, map_seconds,
            window_seconds(run.started_at, now - tracker.clock_shift if live else run.ended_at, map_seconds),
            run.hideout_seconds + (tracker.hideout_stretch(now) if live else 0.0), run.deaths))
        unread = run.missing_segments > 0 or rows[-1].state is RunState.PARTIAL
        rows[-1] = replace(rows[-1], level=tracker.levels.of(run, unread))
    return rows


_STORED = ("session_id", "started_at", "seed", "ended_at", "map_seconds", "hideout_seconds", "missing_segments",
           "loot_divine", "cost_json", "deaths")


def stored_figures(db: sqlite3.Connection, session_id: int | None = None,
                   since: str | None = None) -> dict[int | None, list[Figures]]:
    """Os mapas gravados, por sessão (todas, ou só `session_id`), a partir de `since`. Mapa ainda aberto no
    banco conta como parcial: quem sabe o estado do mapa em andamento é o tracker (`tracker_figures`)."""
    rows = db.execute(
        f"""SELECT {', '.join(_STORED)}, {LEVEL}, {READABLE}
            FROM runs WHERE (? IS NULL OR session_id = ?) AND {IN_PERIOD}
            ORDER BY started_at""", (session_id, session_id, since, since)).fetchall()
    sessions: dict[int | None, list[Figures]] = {}
    for session, started, _, ended, seconds, hideout, missing, loot, cost_json, deaths, level, readable in clean_rows(
            db, (*_STORED, "level", "readable"), rows):
        # O mesmo custo da lista: linha inválida fica sem cotação. O do mapa que não dá para somar nem é lido.
        cost = RunCost.from_json(cost_json) if readable else None
        sessions.setdefault(session, []).append(Figures(
            run_state(missing, closed=ended is not None), loot, cost.total if cost else 0.0, seconds,
            window_seconds(aware(started), aware(ended) if ended else None, seconds), hideout, deaths, Level(level),
        ) if readable else UNREADABLE)
    return sessions


def scope_figures(db: sqlite3.Connection, tracker, active: int | None, scope: int | None, now: datetime,
                  since: str | None = None) -> tuple[list[Figures], Figures | None]:
    """Os mapas de uma sessão (`scope`; None = todas) que começaram a partir de `since` e, à parte, o mapa em
    andamento. A sessão ativa vem do tracker, como o acumulado ao vivo; as outras, do banco. É a mesma base no
    recibo e nos totais do `history`. Os que não dá para somar entram em `closed` como `UNREADABLE`."""
    closed: list[Figures] = []
    if scope is None or scope != active:
        closed = [row for session, rows in stored_figures(db, scope, since).items() if session != active for row in rows]
    if scope is not None and scope != active:
        return closed, None
    live, floor = None, aware(since) if since is not None else None
    broken = unreadable(db, active, since)  # nem foram para o tracker ao abrir a sessão (`SessionStore.runs`)
    closed += [UNREADABLE] * len(broken)
    skip = {(started, seed) for started, seed, _ in broken}
    for run, row in zip(tracker.runs, tracker_figures(tracker, now), strict=True):
        if floor is not None and run.started_at < floor or (run.started_at.isoformat(), run.seed) in skip:
            continue
        if run is tracker.current and row.sound:
            live = row
        else:
            closed.append(row)
    return closed, live
