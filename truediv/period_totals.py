"""Os números do período inteiro que vão no `history` (G1 da revisão de 29/11/2026).

A lista do `history` traz só os `HISTORY_LIMIT` mapas mais recentes, e os números da tela contam todos os
mapas da sessão e do período escolhidos. Uma regra só: as somas são as de `coverage.totals` e a confiança é a
de `confidence.combine`, as mesmas do acumulado ao vivo e do recibo, sobre os mesmos mapas
(`coverage.scope_figures`).

`history.totals` soma todos os mapas do período **menos o mapa em andamento**, que muda a cada segundo e vem
também no `state`. Para a tela não o contar duas vezes nem deixá-lo de fora, em qualquer ordem das mensagens:
- `open`: o mapa em andamento como estava nesta mensagem (None = nenhum, ou ele é de fora do período);
- `active` e `known`: a sessão ativa e quantos mapas dela (`Run.number`) já estavam no tracker. Um mapa do
  `state` com número maior que `known` começou depois desta mensagem; com número até `known`, já está na soma
  (ou é o `open`, ou é de antes do período).

`totals.coverage` (`counted` e `left_out`) e `totals.rate_level`: quantos mapas entraram nas taxas, quantos "?" ficaram
de fora e se a taxa é "~" (G2, truediv/coverage.py). A tela soma o mapa em andamento por cima com a mesma regra
(coverage.js), conferida em tests/test_rate_rule.py.

`totals.unreadable`: quantos mapas do período não dá para somar (truediv/run_check.py). Eles ficam fora da lista, de
`total` e de todas as somas.

`history.older`: o que a tela soma mapa a mapa e que falta na lista: o loot por item e as ligas dos mapas que
ficaram fora dela.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import datetime
import math

from truediv import coverage
from truediv.confidence import combine
from truediv.coverage import Figures
from truediv.payloads import stacks
from truediv.quality_store import RunKey
from truediv.quotes import SOURCE_UNRECORDED, Inventory, Lot, Stack
from truediv.runs import counted
from truediv.store import history_record


def key_of(run: dict) -> RunKey:
    return run["started_at"], run["seed"]


def history_totals(closed: list[Figures], confidences: Iterable[dict | None], pause_hideout: bool,
                   lost_cells: int = 0) -> dict:
    """Somas, taxas, cobertura e confiança dos mapas do período (fora o que está em andamento). `lost_cells`: células da
    sessão cujo mapa não se lê (`QualityStore.lost_cells`); elas contam em todos os períodos."""
    known, totals = [part for part in confidences if part], coverage.totals(closed, pause_hideout)
    lost = totals["unreadable"]
    return {**totals, "confidence": combine(known, lost, lost_cells) if known or lost or lost_cells else None}


def open_map(figures: Figures, key: RunKey, confidence: dict | None) -> dict:
    """O mapa em andamento, com os campos que a tela soma (os mesmos nomes do payload de um mapa)."""
    return {"started_at": key[0], "seed": key[1], "state": figures.state.value, "loot_divine": figures.loot,
            "cost_divine": figures.cost, "profit_divine": figures.profit, "seconds": figures.map_seconds,
            "deaths": figures.deaths, "confidence": confidence}


@dataclass(frozen=True)
class _Map:
    """O que interessa de um mapa fora da lista."""

    confidence: dict | None
    league: str | None
    loot: Inventory


def _averaged(by_source: dict[tuple[str, bool, bool], list[tuple[int, float]]]) -> Stack:
    """(fonte, tem cotação?, negativa?) → [(quantidade, valor)] de um item, numa pilha com um lote por fonte. Pilha
    negativa (banco mexido à mão) fica num lote à parte: somada às outras, a quantidade podia dar 0."""
    lots = []
    for (source, priced, _), parts in by_source.items():
        quantity = sum(part[0] for part in parts)
        lots.append(Lot(quantity, math.fsum(part[1] for part in parts) / quantity if priced else None, source))
    quantity = sum(lot.quantity for lot in lots)
    value = math.fsum(lot.quantity * (lot.unit or 0.0) for lot in lots)
    return Stack(quantity, value / quantity if quantity else 0.0, tuple(lots))


class OlderMaps:
    """Os mapas do período que não cabem na lista. Cada um é lido uma vez e refeito só quando a linha dele no
    banco muda ou quando muda o que a confiança dele usa (`mark`); cotação nova não o refaz, porque o valor e a
    faixa do loot são os gravados. O loot por item é uma conta de quantidades inteiras: entra ou sai mapa, e a
    soma continua exata."""

    def __init__(self, build: Callable[[dict], dict]) -> None:
        self.build = build  # registro do banco → payload com `confidence` (o mesmo da lista)
        self._cache: dict[RunKey, tuple[tuple, _Map]] = {}
        self._shown: dict[RunKey, _Map] = {}  # os que estão na soma do loot
        self._lots: dict[tuple[str, Lot], int] = {}  # (item, cotação) → quantidade

    def show(self, rows: list[tuple], mark: Callable[[RunKey], object]) -> None:
        """`rows`: linhas cruas de `RunStore.history_rows` dos mapas fora da lista."""
        wanted = {row[:2]: self._read(row, mark(row[:2])) for row in rows}
        for key, shown in list(self._shown.items()):
            if wanted.get(key) is not shown:
                self._count(shown, -1)
                del self._shown[key]
        for key, found in wanted.items():
            if key not in self._shown:
                self._count(found, 1)
                self._shown[key] = found

    def _read(self, row: tuple, mark: object) -> _Map:
        key, signature = row[:2], (row, mark)
        cached = self._cache.get(key)
        if cached is None or cached[0] != signature:
            record = history_record(row)
            # O mesmo loot do payload (`Payloads.record`): sem os "não foi drop" e com a procedência gravada.
            loot = stacks(counted(record["loot"], record["excluded"]), record["quotes"])
            found = _Map(self.build(record).get("confidence"), record["league"], loot)
            cached = self._cache[key] = (signature, found)
        return cached[1]

    def _count(self, shown: _Map, sign: int) -> None:
        for item, stack in shown.loot.items():
            # Pilha de antes da procedência: um lote "não registrada", em que 0 é sem cotação (como em quotes.py).
            for lot in stack.lots or (Lot(stack.quantity, stack.value_divine_unit or None, SOURCE_UNRECORDED),):
                key = (item, replace(lot, quantity=1))
                left = self._lots.get(key, 0) + sign * lot.quantity
                if left:
                    self._lots[key] = left
                else:
                    self._lots.pop(key, None)

    def confidences(self, skip: RunKey | None) -> list[dict | None]:
        return [shown.confidence for key, shown in self._shown.items() if key != skip]

    def payload(self, items: Callable[[Inventory], list[dict]]) -> dict:
        """`items` = `Payloads.items`. Uma linha por item, com um lote por fonte de preço: a quantidade, o total e as
        unidades sem cotação são os dos mapas; a unidade do lote é a média deles (`average`). Um lote por cotação,
        como num mapa só, daria milhares (cada hora de jogo tem a sua) em toda resposta do motor."""
        sums: dict[str, dict[tuple[str, bool, bool], list[tuple[int, float]]]] = {}
        for (item, lot), quantity in self._lots.items():
            by_source = sums.setdefault(item, {}).setdefault((lot.source, lot.unit is not None, quantity < 0), [])
            by_source.append((quantity, quantity * (lot.unit or 0.0)))
        loot = items({item: _averaged(by_source) for item, by_source in sums.items()})
        for row in loot:
            row["quotes"] = [{**lot, "average": True} for lot in row["quotes"]]
        leagues: dict[str | None, int] = {}
        for shown in self._shown.values():
            leagues[shown.league] = leagues.get(shown.league, 0) + 1
        return {"maps": len(self._shown), "loot": loot,
                "leagues": [{"league": league, "maps": maps} for league, maps in leagues.items()]}


class PeriodTotalsMixin:
    """Usa `store`, `history`, `tracker`, `stats`, `session_id`, `_live_runs` e, quando há, `quality` e `payloads`."""

    def _history_page(self, since: str | None, scope: int | None, now: datetime) -> dict:
        """`runs` (a lista, com teto), `total` (quantos mapas o período tem), `totals` e `older`."""
        recent, rest = self.history.page(since, scope)
        older = self.__dict__.get("_older_maps")
        if older is None:
            older = self.__dict__["_older_maps"] = OlderMaps(self.history.build)
        older.show(rest, self._confidence_marks())
        runs = self._live_runs(recent, now)
        closed, live = coverage.scope_figures(self.store.db, self.tracker, self.session_id, scope, now, since)
        current = self.tracker.current
        key = (current.started_at.isoformat(), current.seed) if live is not None and current is not None else None
        parts = {key_of(run): run.get("confidence") for run in runs}
        shown = parts.pop(key, None)
        payloads, quality = getattr(self, "payloads", None), getattr(self, "quality", None)
        lost_cells = quality.lost_cells(scope) if quality is not None else 0
        return {
            "runs": runs, "total": len(recent) + len(rest),
            "totals": {
                **history_totals(closed, [*parts.values(), *older.confidences(key)], self.stats.pause_hideout, lost_cells),
                "open": open_map(live, key, shown) if live is not None and key is not None else None,
                "active": self.session_id, "known": len(self.tracker.runs)},
            "older": older.payload(payloads.items if payloads is not None else lambda inventory: []),
        }

    def _confidence_marks(self) -> Callable[[RunKey], object]:
        """O que a confiança de um mapa usa e não está na linha dele: as células a conferir, a base à mão e desde quando
        se joga sem liga escolhida."""
        quality = getattr(self, "quality", None)
        if quality is None:
            return lambda key: None
        counts, manual = quality.counts(), quality.manual_bases()
        since = getattr(getattr(self, "league", None), "open_since", None)
        return lambda key: (tuple(counts.get(key, {}).items()), key in manual, since)
