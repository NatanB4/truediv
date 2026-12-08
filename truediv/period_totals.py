"""Whole-period figures included in `history` (G1 from the 29/11/2026 review).

The `history` list includes only the `HISTORY_LIMIT` most recent maps, and the UI figures count all
maps in the selected session and period. One rule: sums use `coverage.totals`, and confidence uses
`confidence.combine`, as for the live totals and receipt, over the same maps
(`coverage.scope_figures`).

`history.totals` sums all maps in the period **except the current map**, which changes every second and also
appears in `state`. To prevent double-counting or omission in the UI regardless of message order:
- `open`: the current map as it was in this message (None if none exists or it falls outside the period).
- `active` and `known`: the active session and how many of its maps (`Run.number`) were already in the tracker. A `state`
  map numbered above `known` started after this message. A number at or below `known` is already in the sum
  unless it is `open` or predates the period.

`totals.coverage` (`counted` and `left_out`) and `totals.rate_level`: how many maps are included in the rates, how many "?" were
excluded, and whether the rate is "~" (G2, truediv/coverage.py). The UI adds the current map using the same rule
(coverage.js), checked in tests/test_rate_rule.py.

`totals.unreadable`: how many maps from the period cannot be summed (truediv/run_check.py). Incomplete legacy records
are shown via `incomplete_runs`. They remain excluded from sums.

`history.older`: data that the UI sums map by map and that the list lacks: loot by item and leagues for maps
outside the list.
"""

from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import datetime
import math

from truediv import coverage
from truediv.confidence import combine
from truediv.coverage import Figures
from truediv.payloads import stacks
from truediv.quality_store import RunKey
from truediv.quotes import SOURCE_UNRECORDED, UNCERTAIN_PRICE_REASONS, Inventory, Lot, Stack
from truediv.runs import counted
from truediv.store import history_record
from truediv.unreadable_runs import incomplete_history


def key_of(run: dict) -> RunKey:
    return run["started_at"], run["seed"]


def history_totals(closed: list[Figures], confidences: Iterable[dict | None], pause_hideout: bool,
                   lost_cells: int = 0) -> dict:
    """Sums, rates, coverage, and confidence of the period's maps, excluding the current map. `lost_cells`: session cells
    whose map cannot be read (`QualityStore.lost_cells`). They count in every period."""
    known, totals = [part for part in confidences if part], coverage.totals(closed, pause_hideout)
    lost = totals["unreadable"]
    return {**totals, "confidence": combine(known, lost, lost_cells) if known or lost or lost_cells else None}


def open_map(figures: Figures, key: RunKey, confidence: dict | None) -> dict:
    """Current map with fields the UI sums (same names as in a map payload)."""
    return {"started_at": key[0], "seed": key[1], "state": figures.state.value, "loot_divine": figures.loot,
            "cost_divine": figures.cost, "profit_divine": figures.profit, "seconds": figures.map_seconds,
            "deaths": figures.deaths, "confidence": confidence}


@dataclass(frozen=True)
class _Map:
    """Relevant data for a map outside the list."""

    confidence: dict | None
    league: str | None
    loot: Inventory
    price_warnings: list[tuple[str, str]]
    firm_lots: set[tuple[str, int]]


_Batch = tuple[str, bool, bool, bool]  # Source, quoted, negative, firm.


def _averaged(by_source: dict[_Batch, list[tuple[int, float]]]) -> Stack:
    """Average each batch separately by source and confidence. Negative batches stay separate to avoid zero quantity."""
    lots = []
    for (source, priced, _, _), parts in by_source.items():
        quantity = sum(part[0] for part in parts)
        lots.append(Lot(quantity, math.fsum(part[1] for part in parts) / quantity if priced else None, source))
    quantity = sum(lot.quantity for lot in lots)
    value = math.fsum(lot.quantity * (lot.unit or 0.0) for lot in lots)
    return Stack(quantity, value / quantity if quantity else 0.0, tuple(lots))


class OlderMaps:
    """Maps in the period that do not fit in the list. Each is read once and rebuilt only when its database row
    changes or its confidence inputs change (`mark`), including local price confirmations. Per-item loot uses integer quantities,
    so adding or removing a map
    keeps the sum exact."""

    def __init__(self, build: Callable[[dict], dict]) -> None:
        self.build = build  # Database record → payload with `confidence` (same as for the list).
        self._cache: dict[RunKey, tuple[tuple, _Map]] = {}
        self._shown: dict[RunKey, _Map] = {}  # Entries included in the loot sum.
        self._lots: dict[tuple[str, Lot, bool], int] = {}  # (item, quote, firm) → quantity
        self._price_warnings: Counter[tuple[str, str]] = Counter()

    def show(self, rows: list[tuple], mark: Callable[[RunKey], object]) -> None:
        """`rows`: raw rows from `RunStore.history_rows` for maps outside the list."""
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
            # Same loot as the payload (`Payloads.record`), skipping "not a drop" items and using stored provenance.
            loot = stacks(counted(record["loot"], record["excluded"]), record["quotes"])
            payload = self.build(record)
            items = payload.get("loot", [])
            warnings = [(item["id"], reason) for item in items
                        for reason in item.get("price_reasons", (item.get("reason"),))
                        if reason in UNCERTAIN_PRICE_REASONS]
            # The payload describes the same saved lots in order and includes active confirmations.
            firm_lots = {(item["id"], index) for item in items for index, quote in enumerate(item["quotes"]) if quote["firm"]}
            found = _Map(payload.get("confidence"), record["league"], loot, warnings, firm_lots)
            cached = self._cache[key] = (signature, found)
        return cached[1]

    def _count(self, shown: _Map, sign: int) -> None:
        for warning in shown.price_warnings:
            self._price_warnings[warning] += sign
            if not self._price_warnings[warning]:
                del self._price_warnings[warning]
        for item, stack in shown.loot.items():
            # Stack predating provenance: one "unrecorded" batch in which 0 means unquoted (as in quotes.py).
            lots = stack.lots or (Lot(stack.quantity, stack.value_divine_unit or None, SOURCE_UNRECORDED),)
            legacy_firm = not stack.incomplete_quote and not stack.lots and stack.value_divine_unit > 0
            for index, lot in enumerate(lots):
                key = (item, replace(lot, quantity=1), legacy_firm or (item, index) in shown.firm_lots)
                left = self._lots.get(key, 0) + sign * lot.quantity
                if left:
                    self._lots[key] = left
                else:
                    self._lots.pop(key, None)

    def confidences(self, skip: RunKey | None) -> list[dict | None]:
        return [shown.confidence for key, shown in self._shown.items() if key != skip]

    def payload(self, items: Callable[[Inventory], list[dict]]) -> dict:
        """`items` = `Payloads.items`. One row per item, with batches by price source and confidence. Quantity, total, and
        unquoted units come from the maps. Each batch's unit value is their average (`average`). A batch per quote,
        as on a single map, would mean thousands (every hour of play has one) in every engine response."""
        sums: dict[str, dict[_Batch, list[tuple[int, float]]]] = {}
        for (item, lot, firm), quantity in self._lots.items():
            by_source = sums.setdefault(item, {}).setdefault((lot.source, lot.unit is not None, quantity < 0, firm), [])
            by_source.append((quantity, quantity * (lot.unit or 0.0)))
        loot = items({item: _averaged(by_source) for item, by_source in sums.items()})
        for row in loot:
            batches = sums[row["id"]]
            row["quotes"] = [{**lot, "average": True, "firm": firm}
                             for (_, _, _, firm), lot in zip(batches, row["quotes"], strict=True)]
            row["firm_divine"] = math.fsum(value for (_, _, _, firm), parts in batches.items() if firm for _, value in parts)
            reasons = [reason for reason in UNCERTAIN_PRICE_REASONS if self._price_warnings[row["id"], reason]]
            if reasons:
                row["price_reasons"] = reasons
                if row["reason"] is None:
                    row["reason"] = reasons[0]
        leagues: dict[str | None, int] = {}
        for shown in self._shown.values():
            leagues[shown.league] = leagues.get(shown.league, 0) + 1
        return {"maps": len(self._shown), "loot": loot,
                "leagues": [{"league": league, "maps": maps} for league, maps in leagues.items()]}


class PeriodTotalsMixin:
    """Uses `store`, `history`, `tracker`, `stats`, `session_id`, `_live_runs`, and, when present, `quality` and `payloads`."""

    def _history_page(self, since: str | None, scope: int | None, now: datetime) -> dict:
        """`runs` (the capped list), `total` (how many maps the period contains), `totals`, and `older`."""
        recent, rest = self.history.page(since, scope)
        older = self.__dict__.get("_older_maps")
        if older is None:
            older = self.__dict__["_older_maps"] = OlderMaps(self.history.build)
        older.show(rest, self._confidence_marks())
        runs = self._live_runs(recent, now)
        incomplete, incomplete_total = incomplete_history(self.store.db, scope, since)
        closed, live = coverage.scope_figures(self.store.db, self.tracker, self.session_id, scope, now, since)
        current = self.tracker.current
        key = (current.started_at.isoformat(), current.seed) if live is not None and current is not None else None
        parts = {key_of(run): run.get("confidence") for run in runs}
        shown = parts.pop(key, None)
        payloads, quality = getattr(self, "payloads", None), getattr(self, "quality", None)
        lost_cells = quality.lost_cells(scope) if quality is not None else 0
        return {
            "runs": runs, "total": len(recent) + len(rest) + incomplete_total,
            **({"incomplete_runs": incomplete} if incomplete else {}),
            "totals": {
                **history_totals(closed, [*parts.values(), *older.confidences(key)], self.stats.pause_hideout, lost_cells),
                "open": open_map(live, key, shown) if live is not None and key is not None else None,
                "active": self.session_id, "known": len(self.tracker.runs)},
            "older": older.payload(payloads.items if payloads is not None else lambda inventory: []),
        }

    def _confidence_marks(self) -> Callable[[RunKey], object]:
        """Inputs to map confidence that are absent from its row: cells to review, the manual baseline, and when
        play without a selected league began."""
        quality = getattr(self, "quality", None)
        prices = getattr(getattr(self, "payloads", None), "reliability_revision", 0)
        if quality is None:
            return lambda key: prices
        counts, manual = quality.counts(), quality.manual_bases()
        since = getattr(getattr(self, "league", None), "open_since", None)
        return lambda key: (tuple(counts.get(key, {}).items()), key in manual, since, prices)
