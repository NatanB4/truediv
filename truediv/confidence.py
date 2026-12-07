"""Confidence in a map's profit: how much value has reliable readings and prices, and why.

Levels:
- `firm`: nothing to check.
- `approx` ("~"): a value exists, but part of it is estimated (stale baseline, unquoted item in loot
  or cost, wide price range, current league not confirmed by the player, dismissed notice).
- `unknown` ("?"): value is missing and cannot be estimated (inventory unread before the
  map, unrecognized cells still visible, or more than half the loot without a price: `mostly_unpriced`).

A firm price is an item with a quote and a range within ±15% of the value used (the Sprint 4
range). Launch quotes without a known range are estimated during a partial or first collection. The quote and range are
the ones saved with the stack when read (truediv/quotes.py). A local confirmation can clear the warning for a
specific price until a different quote arrives. An unquoted item stays out of the sum rather than counting as 0.
"""

from enum import StrEnum
from math import isfinite

from truediv.contracts import UNIDENTIFIED_UNIQUE_KEY
from truediv.quotes import FIRM_SPREAD, REASON_RANGE_UNKNOWN, REASON_UNPRICED, REASON_WIDE_RANGE, Inventory, describe

# G3 (user decision, 30/11/2026): if MORE than this share of loot lacks prices, map profit is "?". Up to and
# including that share, it is "~". The share is by loot row (one per item) because unpriced loot has no value to sum.
# If everything were unpriced, a value-based calculation would say "nothing is missing".
# - Unpriced row: none of its units has a quote. A partially quoted row counts as priced because the unit price
# is known and the missing part can be estimated (the map is already "~").
# - Unconfirmed unique: each piece is an unpriced row. They are different items that share a key only until named.
# - Items marked "not a drop" do not count. With no loot, no prices are missing.
UNPRICED_SHARE = 0.5


class Level(StrEnum):
    FIRM = "firm"
    APPROX = "approx"
    UNKNOWN = "unknown"


class Reason(StrEnum):
    UNREADABLE = "unreadable"  # Maps in the set that cannot be summed (run_check.py), causing the total to understate the true amount.
    UNKNOWN_CELLS = "unknown_cells"  # Unrecognized cells still visible.
    NO_BASE = "no_base"  # An entry had no pre-map reading, so its loot was omitted.
    TOOLTIP_PARTIAL = "tooltip_partial"  # Readable loot credited without confirmation of covered cells.
    CONSUMPTION_PENDING = "consumption_pending"  # Some consumption was excluded because the quantity was missing.
    MOSTLY_UNPRICED = "mostly_unpriced"  # More than half the loot has no price (`UNPRICED_SHARE`).
    STALE_BASE = "stale_base"  # Stale reading: loot may include items that were already there.
    DAMAGED = "damaged"  # Unreadable secondary database field read as a neutral value (run_check.py).
    # The player neither selected nor confirmed the current league, so prices may be from another economy.
    LEAGUE_UNCONFIRMED = "league_unconfirmed"
    UNPRICED = REASON_UNPRICED  # Item with no quote stays out of the sum instead of counting as 0.
    UNNAMED_UNIQUE = "unnamed_unique"  # Unconfirmed unique stays out of the sum until the player chooses its name.
    COST_UNPRICED = "cost_unpriced"  # A cost item has no quote, so the cost is understated.
    WIDE_RANGE = REASON_WIDE_RANGE  # Quote with a range wider than ±15%.
    RANGE_UNKNOWN = REASON_RANGE_UNKNOWN
    DISMISSED = "dismissed"  # Notice dismissed by the player ("does not count").


_UNKNOWN = {Reason.UNKNOWN_CELLS, Reason.NO_BASE, Reason.TOOLTIP_PARTIAL, Reason.CONSUMPTION_PENDING,
            Reason.MOSTLY_UNPRICED, Reason.UNREADABLE}


def item_firmness(item: dict) -> Reason | None:
    """None if the item price is firm, otherwise the reason."""
    if "reason" in item:  # `Payloads.items` row. The reason already came from the data saved with the stack.
        return Reason(item["reason"]) if item["reason"] else None
    if not item.get("unit"):
        return Reason.UNPRICED
    low, high, mid = item.get("low"), item.get("high"), item.get("mid") or item.get("unit")
    if low is None or high is None or not mid:
        return None
    return Reason.WIDE_RANGE if (high - low) / 2 > FIRM_SPREAD * mid else None


def _unpriced(item: dict) -> bool:
    """No part of the row has a quote (a stored quote of 0 is a price). A row without `reason` predates provenance, so 0 means missing."""
    return item.get("unit") is None if "reason" in item else not item.get("unit")


def _missing_price(item: dict) -> bool:
    return item.get("id") == UNIDENTIFIED_UNIQUE_KEY or _unpriced(item)


def mostly_unpriced(items: list[dict]) -> bool:
    """Does more than half the loot have no price? The single G3 rule (`UNPRICED_SHARE`)."""
    lines = missing = 0
    for item in items:
        if not item.get("quantity", 1):
            continue  # A row with no units is not loot.
        if item.get("id") == UNIDENTIFIED_UNIQUE_KEY:
            pieces = int(item.get("quantity") or 1)
        else:
            pieces = 1
        lines += pieces
        if _missing_price(item):
            missing += pieces
    return missing > UNPRICED_SHARE * lines


def _warning_item(item: dict, reason: Reason) -> dict | None:
    item_id, name, quantity = item.get("id"), item.get("name"), item.get("quantity")
    if reason == Reason.COST_UNPRICED:
        item_id, name = item.get("item_id"), item.get("label")
    elif reason == Reason.UNPRICED:
        quantity = item.get("unpriced", quantity)
    # Loot and cost can use the item key as a fallback when the catalog no longer knows it.
    localized_unique = reason != Reason.COST_UNPRICED and item_id == UNIDENTIFIED_UNIQUE_KEY
    if not name or (name == item_id and not localized_unique):
        return None
    row = {"id": item_id, "name": name}
    if quantity is not None and quantity > 0:
        row["quantity"] = quantity
    if reason == Reason.WIDE_RANGE:
        low, high = item.get("low"), item.get("high")
        mid = item.get("mid") or item.get("unit")
        if ("quantity" not in row or low is None or high is None or not mid
                or not (isfinite(low) and isfinite(high) and 0 <= low <= high)
                or (high - low) / 2 <= FIRM_SPREAD * mid):
            return None
        row.update(low=low, high=high)
    return row


def map_confidence(loot: Inventory, *, reliable=None, **marks) -> dict:
    """`confidence` for loot that did not go through `Payloads` (database row, map from the tracker). The same calculation
    uses the data saved with each stack."""
    return confidence([{"id": key, "quantity": stack.quantity, **describe(stack, reliable(key) if reliable else None)}
                       for key, stack in loot.items()], **marks)


def confidence(items: list[dict], *, missing: int = 0, stale: int = 0, pending: int = 0,
               dismissed: int = 0, manual_base: bool = False, league_unconfirmed: bool = False,
               cost_unpriced: int = 0, cost_lines: list[dict] | None = None, damaged: bool = False,
               consumption_pending: bool = False,
               tooltip_partial: int = 0) -> dict:
    """`items`: rows from `Payloads.items` (value used in `total`). Counts per map."""
    counts: dict[Reason, int] = {}
    affected: dict[Reason, list[dict]] = {}
    total = firm = 0.0
    for item in items:
        value = float(item.get("total") or 0.0)
        total += value
        if item.get("id") == UNIDENTIFIED_UNIQUE_KEY:  # Count each piece separately from items without quotes.
            reason, count = Reason.UNNAMED_UNIQUE, int(item.get("quantity") or 1)
        else:
            reason, count = item_firmness(item), 1
        if reason is None:
            firm += value
        else:
            counts[reason] = counts.get(reason, 0) + count
            affected.setdefault(reason, []).append(item)
    for reason, count in ((Reason.UNKNOWN_CELLS, pending), (Reason.NO_BASE, max(0, missing - tooltip_partial)),
                          (Reason.TOOLTIP_PARTIAL, tooltip_partial),
                          (Reason.CONSUMPTION_PENDING, int(consumption_pending)),
                          (Reason.STALE_BASE, stale), (Reason.DAMAGED, int(damaged)), (Reason.DISMISSED, dismissed),
                          (Reason.MOSTLY_UNPRICED, int(mostly_unpriced(items))),
                          (Reason.LEAGUE_UNCONFIRMED, int(league_unconfirmed)),
                          (Reason.COST_UNPRICED, cost_unpriced)):
        if count:
            counts[reason] = count
    if Reason.MOSTLY_UNPRICED in counts:
        affected[Reason.MOSTLY_UNPRICED] = [item for item in items if item.get("quantity", 1) and _missing_price(item)]
    if cost_unpriced:
        missing_cost = [line for line in cost_lines or () if line.get("unpriced")]
        if len(missing_cost) == cost_unpriced:
            affected[Reason.COST_UNPRICED] = missing_cost
    reasons = []
    for reason in Reason:
        if reason in counts:
            rows = [_warning_item(item, reason) for item in affected.get(reason, ())]
            details = {"items": rows} if rows and all(row is not None for row in rows) else {}
            reasons.append({"code": reason.value, "count": counts[reason], **details})
    level = Level.UNKNOWN if _UNKNOWN & counts.keys() else Level.APPROX if counts else Level.FIRM
    return {
        "level": level.value,
        "firm_share": firm / total if total > 0 else None,
        "loot_divine": total,
        "firm_divine": firm,
        "reasons": reasons,
        "manual_base": manual_base,
    }


def combine(parts: list[dict], unreadable: int = 0, lost_cells: int = 0) -> dict:
    """Confidence for multiple maps together (session or period): sums values and reasons. `unreadable` counts maps in the set
    that cannot be summed. `lost_cells` counts cells to check in the set whose map cannot be read. If either is present, the
    total is missing value and the level is "?" (same rule as the UI)."""
    lost = ((Reason.UNREADABLE, unreadable), (Reason.UNKNOWN_CELLS, lost_cells))
    counts: dict[str, int] = {reason.value: count for reason, count in lost if count}
    total = firm = 0.0
    maps = {level.value: 0 for level in Level}
    for part in parts:
        total += part["loot_divine"]
        firm += part["firm_divine"]
        maps[part["level"]] += 1
        for reason in part["reasons"]:
            counts[reason["code"]] = counts.get(reason["code"], 0) + reason["count"]
    unknown = maps[Level.UNKNOWN] or _UNKNOWN & counts.keys()
    level = Level.UNKNOWN if unknown else Level.APPROX if maps[Level.APPROX] else Level.FIRM
    return {
        "level": level.value,
        "firm_share": firm / total if total > 0 else None,
        "loot_divine": total,
        "firm_divine": firm,
        "reasons": [{"code": reason.value, "count": counts[reason.value]} for reason in Reason if reason.value in counts],
        "maps": maps,
    }
