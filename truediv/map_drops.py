"""What each map drops (F6): personal drop table by map and item.

Basis: closed, complete runs (no `missing_segments`), honoring "not a drop"
flags, filtered in the database by session and period start. Per map:

- `frequency`: maps where the item appeared ÷ maps.
- `avg_quantity`: average quantity when it appears.
- `value_per_map`: total item value ÷ maps (value frozen when read).
- `share`: quoted item value ÷ quoted value of all loot for the map.

Only items with at least `MIN_APPEARANCES` appearances enter the list, so one
misread item does not become a "map drop". Sum the rest under `others` so
the shares add to 100% of the quoted value.

Count excluded maps by reason (`left_out`). Without this, a session of only partial
maps looked like it had no closed maps. Unquoted items are excluded from values.
`quantity` and `unpriced` count total units and unquoted units, including
those under `others`.
"""

import json

from truediv.run_check import IN_PERIOD, LEAGUE, READABLE, as_text, drop_row
from truediv.coverage import CLOSED_CONFIRMED_SQL
from truediv.payloads import display_area
from truediv.quotes import UNCERTAIN_PRICE_REASONS, attach, lot_confidence
from truediv.runs import Stack, counted
from truediv.store import ANY_LEAGUE, RunStore, league_filter

MIN_APPEARANCES = 3
COMMAND = "map_drops"


def _rows(store: RunStore, since: str | None, session_id: int | None, league: object = ANY_LEAGUE) -> list[tuple]:
    return store.db.execute(
        f"""SELECT area, loot_json, excluded_json, area_level, quotes_json, {LEAGUE}, estimated_counts IS NOT 0 FROM runs
           WHERE {CLOSED_CONFIRMED_SQL}
             AND {IN_PERIOD} AND (? IS NULL OR session_id = ?)
             AND (? OR {LEAGUE} IS ?)""",
        (since, since, session_id, session_id, *league_filter(league)),
    ).fetchall()


def _price_warnings(reasons: set[str]) -> dict:
    return {"price_reasons": [reason for reason in UNCERTAIN_PRICE_REASONS if reason in reasons]} if reasons else {}


def aggregate(rows: list[tuple], *, reliable=None) -> list[dict]:
    """Per map: maps, average loot, and items (without names or icons, which `Payloads` fills in)."""
    maps: dict[str, dict] = {}
    for area, loot_json, excluded_json, *rest in rows:
        entry = maps.setdefault(area, {"runs": 0, "loot": 0.0, "items": {}, "levels": set(),
                                       "unpriced_runs": 0, "estimated_items_by_run": []})
        entry["runs"] += 1
        if rest and rest[0] is not None:
            entry["levels"].add(rest[0])
        loot = attach(counted(json.loads(loot_json), json.loads(excluded_json)), rest[1] if len(rest) > 1 else None)
        run_league = rest[2] if len(rest) > 2 else None
        estimated = len(rest) > 3 and bool(rest[3])
        if estimated:
            entry["estimated_items_by_run"].append(set(loot))
        unpriced_run = False
        for key, stack in loot.items():
            quantity, unit, unpriced = stack.quantity, stack.value_divine_unit, stack.unpriced
            value = stack.value
            item = entry["items"].setdefault(
                key, {"appearances": 0, "quantity": 0, "value": 0.0, "unit": unit, "unpriced": 0,
                      "price_reasons": set(), "estimated_runs": 0})
            item["appearances"] += 1
            item["estimated_runs"] += estimated
            item["quantity"] += quantity
            item["value"] += value
            item["unpriced"] += unpriced
            _, reasons = lot_confidence(stack, reliable(run_league, key) if reliable is not None else None)
            item["price_reasons"].update(reasons)
            entry["loot"] += value
            unpriced_run |= unpriced > 0
        entry["unpriced_runs"] += unpriced_run
    result = []
    for area, entry in maps.items():
        runs, loot = entry["runs"], entry["loot"]
        items = []
        quantity = unpriced = 0
        other_value = 0.0
        other_quantity = other_unpriced = 0
        all_reasons, other_reasons = set(), set()
        other_keys = set()
        for key, item in entry["items"].items():
            quantity += item["quantity"]
            unpriced += item["unpriced"]
            all_reasons.update(item["price_reasons"])
            if item["appearances"] < MIN_APPEARANCES:
                other_keys.add(key)
                other_value += item["value"]
                other_quantity += item["quantity"]
                other_unpriced += item["unpriced"]
                other_reasons.update(item["price_reasons"])
                continue
            items.append({
                "id": key, "appearances": item["appearances"], "frequency": item["appearances"] / runs,
                "avg_quantity": item["quantity"] / item["appearances"], "value_per_map": item["value"] / runs,
                "share": item["value"] / loot if loot > 0 else 0.0, "unit": item["unit"],
                "quantity": item["quantity"], "unpriced": item["unpriced"], "estimated_runs": item["estimated_runs"],
                **_price_warnings(item["price_reasons"]),
            })
        items.sort(key=lambda row: -row["value_per_map"])
        result.append({
            "area": area, "area_name": display_area(area), "runs": runs, "loot_per_map": loot / runs,
            "levels": sorted(entry["levels"]), "unpriced_runs": entry["unpriced_runs"],
            "quantity": quantity, "unpriced": unpriced, "estimated_runs": len(entry["estimated_items_by_run"]),
            **_price_warnings(all_reasons),
            "items": items, "others": {
                "value_per_map": other_value / runs, "share": other_value / loot if loot > 0 else 0.0,
                "quantity": other_quantity, "unpriced": other_unpriced,
                "estimated_runs": sum(not other_keys.isdisjoint(keys) for keys in entry["estimated_items_by_run"]),
                **_price_warnings(other_reasons),
            },
        })
    return sorted(result, key=lambda row: (-row["runs"], row["area_name"]))


def map_drops(store: RunStore, describe, since: str | None, session_id: int | None,
              league: object = ANY_LEAGUE, *, reliable=None) -> list[dict]:
    """`describe(inventory)` = `Payloads.items`: name, icon, and category for each item.
    `league`: only maps from that league, since values from different leagues are not summed."""
    maps = aggregate([drop_row(*row) for row in _rows(store, since, session_id, league)], reliable=reliable)
    for entry in maps:
        named = {row["id"]: row for row in describe({item["id"]: Stack(1, item["unit"]) for item in entry["items"]})}
        for item in entry["items"]:
            row = named.get(item["id"], {})
            item.update(name=row.get("name", item["id"]), icon=row.get("icon"), category=row.get("category"))
    return maps


def left_out(store: RunStore, since: str | None, session_id: int | None, league: object = ANY_LEAGUE,
             current: tuple[str, int] | None = None) -> dict:
    """How many maps from the session and period enter the table (`counted`) and how many are excluded, by reason:

    - `partial`: closed with an unread entry (loot is a lower bound).
    - `open`: the current map (`current`: start and seed), included when it closes.
    - `unfinished`: left open but no longer current (engine closed without ending it).
    - `other_league`: another league. `no_league`: no league recorded. Both apply in any map state.
    - `unreadable`: record excluded from sums by the same rule as the unreadable maps list.

    `areas`: partial and unfinished runs per map, to show which maps have excluded data."""
    found = dict.fromkeys(("counted", "partial", "open", "unfinished", "unreadable", "other_league", "no_league"), 0)
    areas: dict[str, dict] = {}
    for area, started, seed, ended, complete, run_league, readable in store.db.execute(
            f"""SELECT area, started_at, seed, ended_at, missing_segments = 0, {LEAGUE}, {READABLE} FROM runs
                WHERE {IN_PERIOD} AND (? IS NULL OR session_id = ?)""",
            (since, since, session_id, session_id)):
        if league is not ANY_LEAGUE and run_league != league:
            reason = "no_league" if run_league is None else "other_league"
        elif not readable:
            reason = "unreadable"
        elif ended is not None:
            reason = "counted" if complete else "partial"
        else:
            reason = "open" if (started, seed) == current else "unfinished"
        found[reason] += 1
        area = area if isinstance(area, str) else as_text(area)  # Unreadable name. Use what can be displayed.
        if reason in ("partial", "unfinished"):
            entry = areas.setdefault(area, {"area": area, "area_name": display_area(area), "partial": 0, "unfinished": 0})
            entry[reason] += 1
    ordered = sorted(areas.values(), key=lambda row: (-row["partial"] - row["unfinished"], row["area_name"]))
    return {**found, "areas": ordered}
