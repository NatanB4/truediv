"""Converts runs, items, and costs to the JSON read by the overlay and dashboard."""

from datetime import UTC, datetime
import re
from typing import Callable

from truediv.area_classification import AreaKind, classify_area
from truediv.contracts import Catalog
from truediv.costs import RunCost, check_cost, price_now
from truediv.coverage import RunState, run_state
from truediv.price_reliability import Market, PriceReliability
from truediv.quotes import attach, describe, fully_recorded, inventory_from_json
from truediv.runs import Inventory, Run, RunTracker, counted, value_of
from truediv.store import RunStore


def baseline_read_at(tracker: RunTracker) -> str | None:
    """`state.baseline_read_at`: first grid read in the active session, ISO in UTC. None before that."""
    at: datetime | None = tracker.first_inventory_at
    return at.astimezone(UTC).isoformat() if at else None


def free_cells_state(tracker: RunTracker) -> tuple[int | None, str | None]:
    """`state.free_cells` and `state.free_cells_at` (ISO in UTC) from the active session's latest reading."""
    at = tracker.free_cells_at
    return tracker.free_cells, at.astimezone(UTC).isoformat() if at else None


def display_area(area: str | None) -> str:
    """'MapIceCave' → 'Ice Cave'; 'HideoutRemidusMonastery_' → 'Hideout'."""
    if not area:
        return ""
    if classify_area(area) is AreaKind.HIDEOUT:
        return "Hideout"
    name = area.removeprefix("Map").strip("_")
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name)


def stacks(raw: dict, quotes: str | None = None) -> Inventory:
    """Stacks from database JSON. `quotes` is provenance stored alongside it (`runs.quotes_json`)."""
    return attach(raw, quotes)


Description = tuple[str, str, str | None]


class Payloads:
    def __init__(self, catalog: Catalog) -> None:
        self.catalog = catalog
        # Icon and description already found, by key. Resolving the icon path on disk takes
        # 0.4 ms per item on Windows, and history has thousands of items. Cache only items whose
        # icon was found, so icons downloaded later still appear.
        self.revision = 0
        self.price_reliability: PriceReliability | None = None
        self._icons: dict[str, str] = {}
        self._described: dict[str, Description] = {}
        self._describe: Callable[[str], Description | None] = lambda key: None
        # Integrated-reader items outside the currency catalog (UniqueReader.label_items), for review.
        self.label_items: Callable[[], list[tuple[str, str, str, str | None, float | None, bool]]] = list
        # An item's two CURRENT quotes (poe.ninja and community), for comparison and price suggestions.
        # Loot value, source, and range always come from the data saved with the stack (truediv/quotes.py).
        self.quote: Callable[[str, float], dict] = lambda key, unit: {
            "ninja_divine": unit or None, "community_divine": None, "votes": 0}

    def attach_price_reliability(self, store: RunStore, market: Market) -> None:
        self.price_reliability = store.db.level.reliability = PriceReliability(store, market)

    @property
    def reliability_revision(self) -> int:
        return self.price_reliability.revision if self.price_reliability is not None else 0

    def price_confirmations(self) -> list[dict]:
        return [{**entry, "id": entry["item_id"], "name": self.name(entry["item_id"])}
                for entry in self.price_reliability.listed()] if self.price_reliability is not None else []

    def price_reliability_state(self) -> dict:
        return {"price_confirmations": self.price_confirmations(), "price_reliability_revision": self.reliability_revision}

    @property
    def describe(self) -> Callable[[str], Description | None]:
        """Items outside the currency catalog (uniques). Returns (name, category, icon) or None."""
        return self._cached_describe

    @describe.setter
    def describe(self, function: Callable[[str], Description | None]) -> None:
        self._describe = function
        self.revision += 1  # Unique names and icons change, so rebuild the payload caches.
        self._described.clear()
        self._icons.clear()

    def _cached_describe(self, key: str) -> Description | None:
        found = self._described.get(key)
        if found is None:
            found = self._describe(key)
            if found is not None and found[2] is not None:
                self._described[key] = found
        return found

    def name(self, key: str) -> str:
        """Name for an app item key (the currency catalog takes precedence, as for the price range)."""
        item = self.catalog.get(key)
        extra = None if item else self.describe(key)
        return item.name if item else extra[0] if extra else key

    def icon(self, key: str) -> str | None:
        extra = self.describe(key)
        if extra:
            return extra[2]
        found = self._icons.get(key)
        if found is None:
            item = self.catalog.get(key)
            found = item.icon_path.resolve().as_uri() if item and item.icon_path.exists() else None
            if found is not None:
                self._icons[key] = found
        return found

    def excluded(self, keys: list) -> list[dict]:
        rows = []
        for key in dict.fromkeys(k for k in keys if isinstance(k, str)):
            item, extra = self.catalog.get(key), self.describe(key)
            rows.append({"id": key, "name": extra[0] if extra else item.name if item else key, "icon": self.icon(key)})
        return rows

    def items(self, inventory: Inventory, league: str | None = None, *, price_actions: bool = False) -> list[dict]:
        """Loot rows. `unit` (None = unquoted), `total`, `source`, `quotes`, and the range are the values
        saved with the stack rather than current state. A stack predating provenance has
        `recorded` false. Profit sums `total`. Unquoted items are excluded and counted in `unpriced`."""
        rows = []
        for key, stack in inventory.items():
            item = self.catalog.get(key)
            extra = self.describe(key)
            now = self.quote(key, stack.value_divine_unit)
            reliability = self.price_reliability if league else None
            trusted = reliability.confirmed(league, key) if reliability is not None else None
            actions = reliability.actions(league, key, stack) if reliability is not None and price_actions else []
            rows.append({
                "id": key,
                "name": extra[0] if extra else item.name if item else key,
                "icon": self.icon(key),
                "category": extra[1] if extra else item.category if item else "Other",
                "quantity": stack.quantity,
                **describe(stack, trusted),
                **({"price_reliability": actions} if actions else {}),
                "ninja_divine": now.get("ninja_divine"),
                "community_divine": now.get("community_divine"),
                "votes": now.get("votes", 0),
            })
        return sorted(rows, key=lambda row: -row["total"])

    def revelation(self, run: Run, loot: Inventory, reference_divine: float, median: dict | None = None) -> dict:
        """`median`: map profit versus its median (truediv/map_median.py), or None without a sample."""
        return {"type": "loot_revelation", "items": self.items(loot, run.league),
                "profit_divine": run.profit_divine, "reference_divine": reference_divine, "median": median}

    def cost(self, cost: RunCost | None) -> dict | None:
        if cost is None:
            return None
        data = cost.to_dict()
        for line in data["lines"]:
            line["icon"] = self.icon(line["item_id"]) if line["item_id"] else None
        return data

    def _common(self, *, started_at: str, area: str, seed: int, entries: int, deaths: int, seconds: float,
                loot: Inventory, missing: int, cost: RunCost | None, consumed: Inventory,
                stale: list[int], level: int | None = None, league: str | None = None,
                confirmed: bool = False, state: RunState = RunState.CONFIRMED, excluded: list | None = None,
                damaged: bool = False, recorded: bool = False, consumption_pending: bool = False,
                tooltip_partial: int = 0, estimated_counts: bool = False) -> dict:
        """`loot` already excludes items marked "not a drop". `league` None means the map predates league recording.
        `state`: waiting, partial, or confirmed (coverage.py)."""
        loot_divine = value_of(loot)
        cost_divine = cost.total if cost else 0.0
        return {
            "league": league,
            "league_confirmed": confirmed,
            "loot_recorded": recorded,  # All recorded loot, including "not a drop" items, has complete provenance.
            # Loot items with unquoted units are excluded from `loot_divine` instead of counting as 0.
            "unpriced_items": sum(1 for stack in loot.values() if stack.unpriced),
            "started_at": started_at,
            "area": area,
            "name": display_area(area),
            "area_level": level,
            "seed": seed,
            "entries": entries,
            "deaths": deaths,
            "seconds": seconds,
            "loot_divine": loot_divine,
            "cost_divine": cost_divine,
            "profit_divine": loot_divine - cost_divine,
            "incomplete": missing > 0,
            **({"missing_segments": missing, "tooltip_partial_segments": tooltip_partial} if tooltip_partial else {}),
            **({"estimated_counts": True} if estimated_counts else {}),
            "damaged": damaged,  # Unreadable secondary database field read as a neutral value (run_check.py).
            "state": state.value,
            # Entries whose baseline was not read in the Hideout before the map.
            "stale_entries": list(stale),
            "loot": self.items(loot, league, price_actions=True),
            # Items marked "not a drop": the dashboard lists them and can restore them after the notice disappears.
            "excluded": self.excluded(excluded or []),
            "cost": self.cost(cost),
            "cost_unpriced": cost.unpriced if cost else 0,  # Unquoted cost rows stay out of `cost_divine`.
            "consumed": self.items(consumed),
            "consumption_pending": consumption_pending,
            "cost_check": check_cost(cost, {key: stack.quantity for key, stack in consumed.items()}),
        }

    def run(self, run: Run, seconds: float, active: bool, waiting: bool = False) -> dict:
        """`active`: the tracker's open map. `waiting`: its current entry awaits the return."""
        return {"number": run.number, "active": active, **self._common(
            started_at=run.started_at.isoformat(), area=run.area, seed=run.seed, entries=run.entries,
            deaths=run.deaths, seconds=seconds, loot=run.counted_loot, missing=run.missing_segments,
            cost=run.cost, consumed=run.consumed, stale=run.stale_baseline_entries, level=run.area_level,
            league=run.league, confirmed=run.league_confirmed, excluded=list(run.excluded or []), damaged=run.damaged,
            recorded=fully_recorded(run.loot), consumption_pending=run.consumption_pending,
            tooltip_partial=run.tooltip_partial_segments, estimated_counts=run.estimated_counts,
            state=run_state(run.missing_segments, closed=run.ended_at is not None, live=active, waiting=waiting),
        )}

    def record(self, record: dict) -> dict:
        """Run read from SQLite (history)."""
        return self._common(
            started_at=record["started_at"], area=record["area"], seed=record["seed"],
            entries=record["entries"], deaths=record["deaths"], seconds=record["map_seconds"],
            loot=stacks(counted(record["loot"], record.get("excluded") or []), record.get("quotes")),
            missing=record["missing_segments"], cost=record["cost"],
            consumed=inventory_from_json(record["consumed"]), stale=record.get("stale_baseline_entries", []),
            level=record.get("area_level"), league=record.get("league"),
            confirmed=bool(record.get("league_confirmed")), excluded=record.get("excluded") or [],
            damaged=bool(record.get("damaged")), recorded=fully_recorded(stacks(record["loot"], record.get("quotes"))),
            consumption_pending=bool(record.get("consumption_pending")),
            tooltip_partial=record.get("tooltip_partial_segments", 0), estimated_counts=bool(record.get("estimated_counts")),
            state=run_state(record["missing_segments"], closed=record["ended_at"] is not None),
        )

    def catalog_items(self, label: bool = False) -> list[dict]:
        """Picker catalog. `label`: for review, extended with what the integrated reader recognizes
        (uniques and extra valuables), so misreads of any supported item can be corrected.
        `value_divine` None = no current quote, distinct from a value of 0."""
        rows = [{"id": item.id, "name": item.name, "category": item.category, "icon": self.icon(item.id),
                 "value_divine": price_now(self.catalog, item), "stackable": True}
                for item in self.catalog.items() if not label or (item.id.strip() and item.name.strip())]
        if label:
            known = {row["id"] for row in rows}
            rows += [{"id": key, "name": name, "category": category, "icon": icon, "value_divine": value,
                      "stackable": stackable}
                     for key, name, category, icon, value, stackable in self.label_items()
                     if key.strip() and name.strip() and key not in known]
        return sorted(rows, key=lambda row: row["name"])
