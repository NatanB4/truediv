"""Value provenance for each loot stack: price, source, quote date, and Ex/Div rate.

A `Lot` is the portion of a stack valued at the same quote. A newly read stack has
one lot. Loot from a map with reentries may have several (one per quote), each
preserving the value in effect at reading time. Never revalue the accumulated quantity
with the latest quote.

- `Lot.unit` None = **unquoted**, distinct from a quote of 0. The lot is excluded from the sum,
  and the stack counts in `Stack.unpriced`.
- A stack without lots was saved before provenance ("unrecorded"). It uses
  `quantity * value_divine_unit`, and a 0 there counts as unquoted (legacy rule).
- `Stack.value_divine_unit` remains for calculations. It is the stack value
  divided by quantity (unquoted lots contribute 0).

In the database, loot for a run stays in `loot_json` (`{key: [quantity, unit]}`) and
provenance goes into `quotes_json` (`{key: [lot, ...]}`). When reading, accept lots only if they
match the stored quantity and value. Explicitly empty records keep the saved price with uncertain provenance.
"""

from dataclasses import dataclass, replace
import json
import logging
import math
from typing import Iterable

from truediv.price_range import SOURCE_CONFIDENCE, SOURCE_EXCHANGE
from truediv.run_check import sound, sound_unit

_LOG = logging.getLogger(__name__)

SOURCE_NINJA = "ninja"  # poe.ninja quote from the feed.
SOURCE_COMMUNITY = "community"  # Community price within the poe.ninja band.
SOURCE_COMMUNITY_ONLY = "community_only"  # Community price without a poe.ninja quote.
SOURCE_MANUAL = "manual"  # Fixed price from the server extra catalog.
SOURCE_CATALOG = "catalog"  # Cached local catalog without a fresh feed quote.
SOURCE_NONE = "none"  # Unquoted.
SOURCE_UNRECORDED = "unrecorded"  # Saved before provenance.
SOURCE_MIXED = "mixed"  # Payload only: lots from different sources.
# Total width divided by the quoted value. In the 2026-12-06 Runes of Aldur snapshot,
# GGG widths cluster at 150% (p90); only 9 of 404 exceed it. The ninja p90 is 136%.
# Rows with other or missing range sources retain the historical width threshold.
_MAX_RELATIVE_WIDTH = {SOURCE_EXCHANGE: 1.50, SOURCE_CONFIDENCE: 1.35}
_LEGACY_RELATIVE_WIDTH = 0.30
# The lowest liquidity tiers in the ninja band model. GGG quotes use the Divine
# turnover in their exchange window; absent liquidity is distinct from zero.
_MIN_LISTINGS = 5
_MIN_VOLUME_DIVINE = 0.5
# Reason a stack's price is not firm (same codes as `confidence.Reason`).
REASON_UNPRICED = "unpriced"
REASON_WIDE_RANGE = "wide_range"
REASON_RANGE_UNKNOWN = "range_unknown"
REASON_OUTSIDE_RANGE = "outside_range"
REASON_LOW_VOLUME = "low_volume"
REASON_DAMAGED_PRICE = "damaged_price"
UNCERTAIN_PRICE_REASONS = (REASON_DAMAGED_PRICE, REASON_OUTSIDE_RANGE, REASON_RANGE_UNKNOWN,
                           REASON_LOW_VOLUME, REASON_WIDE_RANGE)
_KEYS = (("quantity", "q"), ("unit", "u"), ("source", "s"), ("quoted_at", "t"), ("rate", "r"),
         ("low", "lo"), ("high", "hi"), ("range_source", "rs"), ("ninja", "n"), ("range_unknown", "ru"),
         ("listing_count", "lc"), ("volume_divine", "vd"), ("liquidity_invalid", "li"))
_TOLERANCE = 1e-9


def valid_price_band(low: object, high: object) -> bool:
    return sound_unit(low) and sound_unit(high) and low <= high


@dataclass(frozen=True)
class Lot:
    quantity: int
    unit: float | None  # Divine per unit. None = unquoted.
    source: str
    quoted_at: str | None = None  # Date and time of the quote used (ISO with a time zone).
    rate: float | None = None  # Exalted per Divine from the snapshot used.
    low: float | None = None  # Low/high range per unit when provided by the source.
    high: float | None = None
    range_source: str | None = None
    ninja: float | None = None  # poe.ninja value at the time, when another price (community) was used.
    range_unknown: bool | None = None  # Market quote without a usable band. Old lots may predate the flag.
    listing_count: int | None = None
    volume_divine: float | None = None
    liquidity_invalid: bool | None = None  # Saved liquidity was malformed, so the quote still needs review.

    @property
    def mid(self) -> float | None:
        """Reference quote (`unit` itself when using the official source)."""
        return self.ninja if self.ninja is not None else self.unit

    def to_json(self) -> dict:
        return {short: getattr(self, name) for name, short in _KEYS if getattr(self, name) is not None}

    @classmethod
    def from_json(cls, data: dict) -> "Lot":
        values = {name: data.get(short) for name, short in _KEYS}
        quantity, source = values["quantity"], values["source"]
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0 or not isinstance(source, str):
            raise ValueError("lote de procedência inválido")
        for name in ("unit", "rate", "ninja"):
            value = values[name]
            if value is not None and not sound_unit(value):
                raise ValueError("número inválido no lote de procedência")
        if values["quoted_at"] is not None and not isinstance(values["quoted_at"], str):
            raise ValueError("texto inválido no lote de procedência")
        if values["range_unknown"] is not None and not isinstance(values["range_unknown"], bool):
            raise ValueError("confiança inválida no lote de procedência")
        range_source = values["range_source"]
        if range_source is not None and not isinstance(range_source, str):
            values.update(low=None, high=None, range_source=None, range_unknown=True)
        elif ("lo" in data or "hi" in data) and not valid_price_band(values["low"], values["high"]):
            values.update(low=None, high=None, range_unknown=True)
        # Optional observations can be missing. Drop a malformed observation, but keep
        # the lot and remember the malformed data across subsequent saves.
        if values["liquidity_invalid"] is not None:
            values["liquidity_invalid"] = values["liquidity_invalid"] is not False
        for name in ("listing_count", "volume_divine"):
            value = values[name]
            if value is not None and (not sound_unit(value) or (name == "listing_count" and type(value) is not int)):
                values.update({name: None, "liquidity_invalid": True})
        return cls(**values)


@dataclass(frozen=True)
class Stack:
    quantity: int
    value_divine_unit: float
    lots: tuple[Lot, ...] = ()
    incomplete_quote: bool = False  # Explicit empty saved provenance. The price still uses the legacy arithmetic.

    @property
    def value(self) -> float:
        """Divine value of quoted items."""
        if self.lots:
            return sum(lot.quantity * lot.unit for lot in self.lots if lot.unit is not None)
        return self.quantity * self.value_divine_unit

    @property
    def unpriced(self) -> int:
        """Unquoted units, excluded from the sum."""
        if self.lots:
            return sum(lot.quantity for lot in self.lots if lot.unit is None)
        return 0 if self.value_divine_unit else self.quantity


Inventory = dict[str, Stack]


def stamped(quantity: int, unit: float | None, source: str, quoted_at: str | None = None, rate: float | None = None,
            **extra) -> Stack:
    """Newly read stack with value provenance. `unit` None = unquoted (including non-finite quotes:
    an `Infinity` saved in loot would exclude the map from every sum, truediv/run_check.py)."""
    if unit is None or not math.isfinite(unit):
        return Stack(quantity, 0.0, (Lot(quantity, None, SOURCE_NONE, None, rate),))
    return Stack(quantity, unit, (Lot(quantity, unit, source, quoted_at, rate, **extra),))


def _as_lots(stack: Stack) -> tuple[Lot, ...]:
    """Stack lots. The portion saved before provenance becomes an "unrecorded" lot."""
    if stack.lots or stack.quantity <= 0:
        return stack.lots
    return (Lot(stack.quantity, stack.value_divine_unit or None, SOURCE_UNRECORDED),)


def _stack(lots: Iterable[Lot]) -> Stack:
    """Stack from lots: merge lots with the same quote and recalculate quantity and unit value."""
    merged: list[Lot] = []
    for lot in lots:
        if lot.quantity <= 0:
            continue
        same = next((i for i, other in enumerate(merged) if replace(other, quantity=lot.quantity) == lot), None)
        if same is None:
            merged.append(lot)
        else:
            merged[same] = replace(merged[same], quantity=merged[same].quantity + lot.quantity)
    quantity = sum(lot.quantity for lot in merged)
    if not merged:
        return Stack(0, 0.0)
    units = {lot.unit for lot in merged}
    if len(units) == 1:  # Common case: no floating-point arithmetic for unit value.
        unit = next(iter(units)) or 0.0
    else:
        unit = sum(lot.quantity * lot.unit for lot in merged if lot.unit is not None) / quantity
    if all(lot.source == SOURCE_UNRECORDED for lot in merged):
        return Stack(quantity, unit)  # Nothing recorded. Keep the old-style stack.
    return Stack(quantity, unit, tuple(merged))


def resized(stack: Stack, quantity: int) -> Stack:
    """`quantity` units from the stack with the same provenance, from newest lots to oldest."""
    if not stack.lots:
        return replace(stack, quantity=quantity)
    taken, left = [], quantity
    for lot in reversed(stack.lots):
        part = min(lot.quantity, left)
        if part > 0:
            taken.append(replace(lot, quantity=part))
            left -= part
    if left > 0:  # More units requested than the stack holds. Use the latest quote for the remainder.
        taken.append(replace(stack.lots[-1], quantity=left))
    result = _stack(reversed(taken))
    return replace(result, incomplete_quote=True) if stack.incomplete_quote else result


def combined(first: Stack, second: Stack) -> Stack:
    """Adds two stacks of the same item without revaluing either. Each lot keeps its quote."""
    incomplete = first.incomplete_quote or second.incomplete_quote
    if not first.lots and not second.lots:
        quantity = first.quantity + second.quantity
        if first.value_divine_unit == second.value_divine_unit or quantity <= 0:
            return Stack(quantity, second.value_divine_unit, incomplete_quote=incomplete)
        return Stack(quantity, (first.value + second.value) / quantity, incomplete_quote=incomplete)
    stack = _stack((*_as_lots(first), *_as_lots(second)))
    return replace(stack, incomplete_quote=True) if incomplete else stack


def removed(stack: Stack, part: Stack) -> Stack | None:
    """Stack without `part`: take from lots with the same quote first, then from the newest ones. None when emptied."""
    if stack.quantity - part.quantity <= 0:
        return None
    if not stack.lots:
        return replace(stack, quantity=stack.quantity - part.quantity)
    lots = list(stack.lots)
    left = 0
    for gone in _as_lots(part):
        need = gone.quantity
        for index, lot in enumerate(lots):
            if need and replace(lot, quantity=gone.quantity) == gone:
                cut = min(lot.quantity, need)
                lots[index] = replace(lot, quantity=lot.quantity - cut)
                need -= cut
        left += need
    for index in range(len(lots) - 1, -1, -1):
        cut = min(lots[index].quantity, left)
        lots[index] = replace(lots[index], quantity=lots[index].quantity - cut)
        left -= cut
    remaining = _stack(lots)
    return replace(remaining, incomplete_quote=True) if stack.incomplete_quote else remaining


def total(stacks: Iterable[tuple[str, Stack]]) -> Inventory:
    """Adds many stacks together per item at once (session loot), with one lot per distinct quote."""
    lots: dict[str, dict[Lot, int]] = {}
    incomplete = set()
    for key, stack in stacks:
        if stack.incomplete_quote:
            incomplete.add(key)
        found = lots.setdefault(key, {})
        for lot in _as_lots(stack):
            quote = replace(lot, quantity=1)
            found[quote] = found.get(quote, 0) + lot.quantity
    totals = {key: _stack(replace(quote, quantity=quantity) for quote, quantity in found.items())
              for key, found in lots.items() if found}
    for key in incomplete & totals.keys():
        totals[key] = replace(totals[key], incomplete_quote=True)
    return totals


# Database: `loot_json` stores [quantity, unit]. Provenance is separate.
def dump_pairs(inventory: Inventory) -> str:
    """`loot_json` for an inventory: `{key: [quantity, unit]}`."""
    return json.dumps({key: [stack.quantity, stack.value_divine_unit] for key, stack in inventory.items()})


def _quote_record(stack: Stack) -> list | dict:
    lots = [lot.to_json() for lot in stack.lots]
    return {"lots": lots, "incomplete": True} if lots and stack.incomplete_quote else lots


def dump_quotes(inventory: Inventory) -> str | None:
    """`quotes_json` for loot. None if no stack has recorded provenance."""
    quotes = {key: _quote_record(stack) for key, stack in inventory.items() if stack.lots or stack.incomplete_quote}
    return json.dumps(quotes) if quotes else None


def fully_recorded(inventory: Inventory) -> bool:
    """Loot exists, and each stack has complete recorded provenance. For a map predating provenance, later changes by the player
    (named unique, labeled cell, reentry) gain provenance, but the rest of the loot remains unrecorded."""
    stacks = [stack for stack in inventory.values() if stack.quantity]
    return bool(stacks) and all(
        stack.lots and all(lot.source != SOURCE_UNRECORDED for lot in stack.lots) for stack in stacks)


def _matching(quantity: int, unit: float, raw: object) -> tuple[Lot, ...]:
    """Stored lots if they match the stack's quantity and value, otherwise none."""
    try:
        lots = tuple(Lot.from_json(row) for row in raw) if isinstance(raw, list) else ()
    except (ValueError, TypeError, AttributeError):
        return ()
    if not lots or sum(lot.quantity for lot in lots) != quantity:
        return ()
    value = sum(lot.quantity * lot.unit for lot in lots if lot.unit is not None)
    return lots if math.isclose(value, quantity * unit, rel_tol=1e-6, abs_tol=_TOLERANCE) else ()


def _saved_stack(quantity: int, unit: float, raw: object) -> Stack:
    if isinstance(raw, dict) and raw.get("incomplete") is True:
        return Stack(quantity, unit, _matching(quantity, unit, raw.get("lots")), incomplete_quote=True)
    lots = _matching(quantity, unit, raw)
    damaged_source = not lots and isinstance(raw, list) and any(
        isinstance(row, dict) and row.get("s") == SOURCE_NONE and sound_unit(row.get("u")) and row["u"] > 0
        for row in raw)
    return Stack(quantity, unit, lots, incomplete_quote=raw is None or raw == [] or damaged_source)


def attach(pairs: dict, raw: str | None) -> Inventory:
    """Loot read from the database (`{key: [quantity, unit]}`) with provenance from `quotes_json`."""
    try:
        quotes = json.loads(raw) if raw else {}
    except ValueError:
        quotes = {}
    if not isinstance(quotes, dict):
        quotes = {}
    return {key: _saved_stack(qty, unit, quotes[key]) if key in quotes else Stack(qty, unit)
            for key, (qty, unit) in pairs.items()}


def stack_json(stack: Stack) -> list:
    """Stack in one JSON value (inventory readings): [quantity, unit] and lots, when present."""
    base = [stack.quantity, stack.value_divine_unit]
    return [*base, _quote_record(stack)] if stack.lots or stack.incomplete_quote else base


def usable_unit(value: object) -> float | None:
    """Stored price if it is a summable number. Non-finite or negative numbers, booleans, and text mean "unpriced", never 0."""
    return value if sound_unit(value) else None


def whole(value: object) -> bool:
    """The stored stack can be read in full, including quantity and price. The 0 the app stores without a quote counts as a price."""
    return isinstance(value, list) and len(value) > 1 and sound(value[0]) and usable_unit(value[1]) is not None


def _warn_unpriced() -> None:
    _LOG.warning("Pilha gravada com preço ilegível: fica sem cotação. Nada foi regravado.")


def stack_from_json(value: list) -> Stack:
    """Stack saved in a reading. Without quantity, the stack is unreadable (`ValueError`, rejected by `_legible`). With
    quantity but no price, it stays unquoted. A short stack record never crashes startup."""
    if not isinstance(value, list) or not value:
        raise ValueError("pilha ilegível")
    quantity, unit = value[0], usable_unit(value[1]) if len(value) > 1 else None
    if not sound(quantity):
        raise ValueError("quantidade ilegível")
    if unit is None:
        _warn_unpriced()
        return stamped(quantity, None, SOURCE_NONE)
    return _saved_stack(quantity, unit, value[2]) if len(value) > 2 else Stack(quantity, unit)


def dump_inventory(inventory: Inventory) -> str:
    """Gives each item its quantity, unit value, and lots when recorded."""
    return json.dumps({key: stack_json(stack) for key, stack in inventory.items()})


def inventory_from_json(raw: dict) -> Inventory:
    return {key: stack_from_json(value) for key, value in raw.items()}


# Payload: what the overlay shows for a stack, always using saved data.
def _weighted(lots: list[Lot], field) -> float:
    return sum(lot.quantity * field(lot) for lot in lots)


QuoteKey = tuple[str, float]


def quote_key(lot: Lot | None) -> QuoteKey | None:
    if lot is None or lot.unit is None or (lot.source == SOURCE_NONE and lot.unit > 0):
        return None
    return lot.source, lot.unit


def price_reason(lot: Lot) -> str | None:
    unit, low, high = lot.unit, lot.low, lot.high
    if unit is None:
        return REASON_UNPRICED
    if lot.source == SOURCE_NONE and unit > 0:
        return REASON_DAMAGED_PRICE
    has_band = low is not None or high is not None or lot.range_source is not None
    if lot.range_unknown or (has_band and not valid_price_band(low, high)):
        return REASON_RANGE_UNKNOWN
    if has_band:
        if unit < low / (1 + _TOLERANCE) or unit > high * (1 + _TOLERANCE):
            return REASON_OUTSIDE_RANGE
    if (lot.liquidity_invalid or (lot.listing_count is not None and lot.listing_count < _MIN_LISTINGS)
            or (lot.volume_divine is not None and lot.volume_divine < _MIN_VOLUME_DIVINE)):
        return REASON_LOW_VOLUME
    if has_band:
        limit = _MAX_RELATIVE_WIDTH.get(lot.range_source, _LEGACY_RELATIVE_WIDTH)
        allowed = unit * limit * (1 + _TOLERANCE)
        if high - low > allowed:
            return REASON_WIDE_RANGE
    return None


def lot_confidence(stack: Stack, reliable: QuoteKey | None = None) -> tuple[list[bool], dict[str, list[Lot]]]:
    """Firmness per recorded lot and the lots that triggered each price warning."""
    firm = []
    warnings = {}
    for lot in stack.lots:
        reason = None if reliable is not None and quote_key(lot) == reliable else price_reason(lot)
        firm.append(not stack.incomplete_quote and lot.unit is not None and reason is None)
        if reason in UNCERTAIN_PRICE_REASONS:
            warnings.setdefault(reason, []).append(lot)
    return firm, warnings


def describe(stack: Stack, reliable: QuoteKey | None = None) -> dict:
    """Saved stack price: unit (None if unquoted), total, source, date, and range at the time."""
    known = [lot for lot in stack.lots if lot.unit is not None]
    priced_quantity = stack.quantity - stack.unpriced
    unit = None
    if priced_quantity > 0:
        unit = stack.value_divine_unit if not stack.unpriced else stack.value / priced_quantity
    low = mid = high = range_source = None
    ranged = [lot for lot in known if valid_price_band(lot.low, lot.high)]
    if ranged and priced_quantity > 0:  # Stack range: quantity-weighted average. A lot without a range uses its value.
        plain = [lot for lot in known if lot not in ranged]
        centre = _weighted(plain, lambda lot: lot.mid)
        low = (_weighted(ranged, lambda lot: lot.low) + centre) / priced_quantity
        high = (_weighted(ranged, lambda lot: lot.high) + centre) / priced_quantity
        mid = _weighted(known, lambda lot: lot.mid) / priced_quantity
        sources = {lot.range_source for lot in ranged}
        range_source = next(iter(sources)) if len(sources) == 1 else None
    sources = {lot.source for lot in stack.lots}
    firm, warnings = lot_confidence(stack, reliable)
    reasons = [reason for reason in UNCERTAIN_PRICE_REASONS
               if reason in warnings or (reason == REASON_DAMAGED_PRICE and stack.incomplete_quote)]
    warning_lots = {
        f"{reason}_lots": [{"quantity": lot.quantity, "low": lot.low, "high": lot.high} for lot in warnings[reason]]
        for reason in (REASON_OUTSIDE_RANGE, REASON_WIDE_RANGE) if reason in warnings
    }
    # A positive price saved before quote provenance still counts as firm.
    firm_value = stack.value if not stack.incomplete_quote and not stack.lots and stack.value_divine_unit > 0 else sum(
        lot.quantity * lot.unit for lot, is_firm in zip(stack.lots, firm, strict=True) if is_firm)
    reason = REASON_UNPRICED if stack.unpriced else next(iter(reasons), None)
    return {
        "unit": unit,
        "total": stack.value,
        "unpriced": stack.unpriced,
        "recorded": bool(stack.lots),
        "source": (next(iter(sources)) if len(sources) == 1 else SOURCE_MIXED) if sources else None,
        "quotes": [{"quantity": lot.quantity, "unit": lot.unit, "source": lot.source, "quoted_at": lot.quoted_at,
                    "rate": lot.rate, "ninja": lot.ninja, "firm": is_firm}
                   for lot, is_firm in zip(stack.lots, firm, strict=True)],
        "low": low, "mid": mid, "high": high, "range_source": range_source,
        "reason": reason,
        **({"price_reasons": reasons} if reasons else {}),
        **warning_lots,
        "firm_divine": firm_value,
    }
