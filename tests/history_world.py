"""Mapas de teste da G1 (totais do período): o `Engine` de verdade com mapas gravados como o motor grava, e a soma
ingênua de cada mapa, feita aqui à mão, para comparar com tudo o que a tela mostra.

Uso: tests/test_period_totals.py e o gerador da amostra da tela (tests/fixtures/history_totals.json)."""

import csv
from datetime import datetime, timedelta, timezone
from fractions import Fraction
import io
import random
import sys
from types import SimpleNamespace
from unittest import mock

from truediv import quote_age
from truediv.costs import CostLine, RunCost
from truediv.league import Choice
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.quotes import Lot, Stack, combined, stamped
from truediv.runs import Run
from truediv.session_receipt import UNREADABLE

BRT = timezone(timedelta(hours=-3))


class Clock(datetime):
    """O relógio do motor de teste, parado em `NOW`: "hoje" não vira no meio do teste, e o fuso local é sempre o de
    Brasília, qualquer que seja o da máquina (o CI roda em UTC)."""

    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz)

    def astimezone(self, tz=None):
        return super().astimezone(tz or BRT)


NOW = Clock(2026, 11, 29, 20, 30, 0, 250000, BRT)
PERIODS = {"today": NOW.replace(hour=0, minute=0, second=0, microsecond=0), "week": NOW - timedelta(days=7),
           "month": NOW - timedelta(days=30), "all": None}
LEAGUES = (("Runes of Aldur", True), ("Runes of Aldur", False), ("Forbidden Rites", True), (None, False))
ITEMS = ("divine", "chaos", "exalted", "unique:Headhunter", "gem:x", "unique_unidentified")
HIDEOUT = "HideoutRemidusMonastery_"


def freeze(monkeypatch):
    """Para o relógio de todas as partes do motor (`truediv.engine*`), onde quer que cada comando more. E o motor abre sem
    o leitor de imagem: nenhum destes testes lê tela, e montar as artes do catálogo era quase todo o tempo deles."""
    monkeypatch.setattr("truediv.engine.InventoryReader", lambda catalog: SimpleNamespace())
    for name, module in list(sys.modules.items()):
        if name.startswith("truediv.engine") and getattr(module, "datetime", None) is datetime:
            monkeypatch.setattr(module, "datetime", Clock)


def random_stack(rng: random.Random) -> Stack:
    """Pilha com procedência, com lotes sem cotação, de várias cotações, ou de antes da procedência."""
    def lot():
        unit = None if rng.random() < 0.25 else round(rng.uniform(0.0005, 3), rng.choice((2, 5, 9)))
        wide = {"low": unit * 0.5, "high": unit * 1.6} if unit and rng.random() < 0.3 else {}
        return stamped(rng.randint(1, 40), unit, "ninja", f"2026-11-{rng.randint(10, 28)}T00:00:00+00:00", 400.0, **wide)

    kind = rng.random()
    if kind < 0.25:
        return Stack(rng.randint(1, 30), rng.choice((0.0, 0.37, 1.0)))  # de antes da procedência
    stack = lot()
    for _ in range(rng.randint(0, 2)):
        stack = combined(stack, lot() if kind > 0.4 else Stack(rng.randint(1, 9), 0.21))
    return stack


def random_cost(rng: random.Random) -> RunCost | None:
    if rng.random() < 0.2:
        return None
    lines = [CostLine("Waystone", 1, round(rng.uniform(0.001, 0.4), 4), None, "manual"),
             CostLine("Exalted Orb", rng.randint(1, 5), 0.0025, "exalted", "catalog")]
    if rng.random() < 0.3:  # linha sem cotação: fora do custo, não custa 0
        lines.append(CostLine("Runa", 3, 0.0, "rune", "catalog", unpriced=True))
    return RunCost("profile", lines, "T15", 1)


def random_run(rng: random.Random, number: int, started: datetime) -> Run:
    minutes = rng.randint(2, 12)
    loot = {key: random_stack(rng) for key in rng.sample(ITEMS, rng.randint(0, 4))}
    if "unique_unidentified" in loot:  # único a confirmar: uma ou duas peças, sempre sem preço
        loot["unique_unidentified"] = stamped(rng.randint(1, 2), None, "none")
    league, confirmed = rng.choice(LEAGUES)
    return Run(number, rng.choice(("MapPit", "MapIceCave")), 5000 + number, started, started + timedelta(minutes=minutes),
               entries=rng.randint(1, 3), deaths=rng.choice((0, 0, 1, 2)), map_seconds=60.0 * minutes - rng.random(),
               loot=loot, missing_segments=int(rng.random() < 0.15), cost=random_cost(rng),
               stale_baseline_entries=[1] if rng.random() < 0.1 else [], hideout_seconds=rng.uniform(0, 50), excluded=rng.sample(sorted(loot), rng.randint(0, min(1, len(loot)))),
               league=league, league_confirmed=confirmed, area_level=rng.choice((79, 80, None)))


def plain_run(number: int, started: datetime) -> Run:
    """O caso da revisão: mapa de 1 div, 1 morte e custo 0,0324."""
    return Run(number, "MapPit", 5000 + number, started, started + timedelta(minutes=5), deaths=1, map_seconds=240.0,
               loot={"divine": stamped(1, 1.0, "ninja", "2026-11-20T00:00:00+00:00", 400.0)},
               cost=RunCost("profile", [CostLine("Waystone", 1, 0.0324)], "T15", 1), league="Runes of Aldur",
               league_confirmed=True)


class World:
    """O motor de teste e a lista de mapas como o teste os criou: (sessão, mapa)."""

    def __init__(self, engine):
        self.engine, self.maps = engine, []
        self.engine.store.db.execute("PRAGMA synchronous = OFF")  # milhares de mapas: banco de teste, sem esperar o disco
        self.engine.store.db.execute("PRAGMA journal_mode = MEMORY")
        self._number = 0

    def session(self, name: str) -> int:
        return self.engine.sessions.create(name, NOW - timedelta(days=60 - len(self.engine.sessions.list())))

    def add(self, session: int, count: int, build=plain_run, newest=timedelta(minutes=20), step=timedelta(minutes=13)):
        """`count` mapas na sessão, do mais antigo ao mais novo, o último `newest` antes de agora."""
        for index in range(count):
            self._number += 1
            started = (NOW - newest - (count - 1 - index) * step).replace(microsecond=0)
            run = build(self._number, started)
            self.engine.store.save(run, session)
            self.maps.append((session, run))

    def without_league_since(self, since: datetime) -> None:
        """A partir daqui o jogador jogou sem liga escolhida (PC novo): o primeiro mapa sem liga, pelo caminho do motor (a
        marca vale desde um dia antes dele)."""
        desk = self.engine.league
        choice, desk.choice = desk.choice, Choice(None)
        with mock.patch.object(quote_age, "now", lambda: since + timedelta(days=1)):
            assert self.engine._league_tag() == (None, False)
        desk.choice = choice

    def activate(self, session: int) -> None:
        """A sessão vira a ativa como na abertura do app: os mapas dela voltam ao tracker."""
        self.engine._continue(session)
        tracked = {(run.started_at, run.seed): run for run in self.engine.tracker.runs}
        self.maps = [(owner, tracked.get((run.started_at, run.seed), run)) for owner, run in self.maps]

    def enter_map(self, seconds_ago: int = 90) -> Run:
        """Um mapa em andamento, com o custo de entrada já cobrado e aguardando a volta."""
        tracker, at = self.engine.tracker, NOW - timedelta(seconds=seconds_ago)
        tracker.pricing = lambda: RunCost("profile", [CostLine("Waystone", 1, 0.125)], "T15", 1)
        tracker.league = lambda: LEAGUES[1]  # em uso e não confirmada, qualquer que seja a liga inicial do motor
        for event in (AreaGenerated(at - timedelta(seconds=60), HIDEOUT, 1), AreaLoaded(at - timedelta(seconds=50), HIDEOUT, 1)):
            tracker.feed(event)
        tracker.snapshot({"divine": Stack(2, 1.0)}, at - timedelta(seconds=40))
        for event in (AreaGenerated(at, "MapCrypt", 77), AreaLoaded(at, "MapCrypt", 77)):
            tracker.feed(event)
        return self._track()

    def return_with(self, quantity: int, seconds_ago: int = 30) -> Run:
        """A volta lida: o mapa continua aberto, agora confirmado, com o loot."""
        tracker, at = self.engine.tracker, NOW - timedelta(seconds=seconds_ago)
        for event in (AreaGenerated(at, HIDEOUT, 1), AreaLoaded(at, HIDEOUT, 1)):
            tracker.feed(event)
        tracker.snapshot({"divine": Stack(2 + quantity, 1.0)}, at)
        return self._track()

    def _track(self) -> Run:
        run = self.engine.tracker.current
        self.engine._persist()
        self.maps = [(owner, kept) for owner, kept in self.maps if kept is not run] + [(self.engine.session_id, run)]
        return run

    def send(self, **message) -> dict:
        self.engine.emitted.clear()
        self.engine.commands.put(message)
        assert self.engine._handle_commands() is False
        errors = [m for m in self.engine.emitted if m["type"] == "error"]
        assert not errors, errors
        return next(m for m in self.engine.emitted if m["type"] in (message["cmd"], "notice"))

    def history(self, scope, period: str = "all") -> dict:
        return self.send(cmd="history", range=period, session=scope)

    def chosen(self, scope, period: str = "all") -> list[Run]:
        since = PERIODS[period]
        return [run for owner, run in self.maps if scope in ("all", owner) and (since is None or run.started_at >= since)]


def naive(run: Run) -> dict:
    """A conta de um mapa à mão, em frações exatas."""
    loot = Fraction(0)
    for key, stack in run.loot.items():
        if key in run.excluded:
            continue
        for lot in stack.lots or (Lot(stack.quantity, stack.value_divine_unit, "unrecorded"),):
            loot += lot.quantity * Fraction(lot.unit or 0)
    cost = sum((Fraction(line.quantity) * Fraction(line.unit_divine) for line in (run.cost.lines if run.cost else ())),
               Fraction(0))
    return {"loot": loot, "cost": cost, "profit": loot - cost, "deaths": run.deaths, "maps": 1}


def naive_cells(world: "World", run: Run) -> dict:
    """Quantas células do mapa estão à vista e quantas o jogador descartou, direto da tabela."""
    rows = world.engine.store.db.execute("SELECT status FROM unknown_cells WHERE run_started_at = ? AND run_seed = ?",
                                         (run.started_at.isoformat(), run.seed)).fetchall()
    return {status: sum(1 for row in rows if row[0] == status) for status in ("pending", "dismissed")}


def naive_sum(runs) -> dict:
    found = {"loot": Fraction(0), "cost": Fraction(0), "profit": Fraction(0), "deaths": 0, "maps": 0}
    for run in runs:
        for key, value in naive(run).items():
            found[key] += value
    return {key: float(value) for key, value in found.items()}


def screen(message: dict) -> dict:
    """O que a tela mostra de um `history` sozinho: os totais mais o mapa em andamento da própria mensagem. A
    tela de verdade (useRunHistory.js) é provada em tools/coverage_test.mjs com as mensagens deste motor."""
    totals, live = message["totals"], message["totals"]["open"]
    return {"loot": totals["gross_divine"] + (live["loot_divine"] if live else 0.0),
            "cost": totals["cost_divine"] + (live["cost_divine"] if live else 0.0),
            "profit": totals["loot_divine"] + (live["profit_divine"] if live else 0.0),
            "deaths": totals["deaths"] + (live["deaths"] if live else 0), "maps": totals["runs"] + (1 if live else 0)}


def card(message: dict) -> dict:
    """O cartão do recibo."""
    return {"loot": message["loot_divine"], "cost": message["cost_divine"], "profit": message["profit_divine"],
            "deaths": message["deaths"], "maps": message["maps"]}


def csv_rows(message: dict) -> list[dict]:
    return list(csv.DictReader(io.StringIO(message["text"].removeprefix("﻿")), delimiter=";"))


def csv_sum(message: dict) -> dict:
    """A soma das colunas do CSV, como o Excel em português soma (o mapa que não dá para somar vem sem números)."""
    rows = [row for row in csv_rows(message) if row["Confiança"] != UNREADABLE]

    def column(name):
        return float(sum((Fraction(row[name].replace(",", ".")) for row in rows), Fraction(0)))

    return {"loot": column("Loot (div)"), "cost": column("Custo (div)"), "profit": column("Lucro (div)"),
            "deaths": int(column("Mortes")), "maps": len(rows)}


def same(found: dict, expected: dict, tolerance: float = 1e-6) -> bool:
    return found.keys() == expected.keys() and all(abs(found[key] - expected[key]) <= tolerance for key in expected)
