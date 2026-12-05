"""Map cost: cost profiles and consumption detected in the inventory.

A profile lists components:
- `catalog`: catalog item × quantity at the current quote (Exalt, Vaal,
  boss fragments, and so on).
- `manual`: non-catalog item with a price supplied in div or ex (waystone).
- `tablet`: price ÷ number of uses (Precursor Tablet).

`manual` and `tablet` can point to a cached quote (an `item_id` with a
`tablet:` or `waystone:` prefix from the extended catalog). When a quote exists, it overrides the supplied
price, and the row names the source (`source`: catalog, cache, or manual).

Each run freezes the cost calculated on entry. The hybrid suggestion is what
disappeared from the inventory between returning from the previous map and entering this one.
"""

from dataclasses import dataclass, field
from enum import StrEnum
import json
import logging
import math
from typing import Callable

from truediv.messages import message_text
from truediv.contracts import Catalog, CatalogItem

KINDS = ("catalog", "manual", "tablet")
UNITS = ("div", "ex")
SOURCES = ("catalog", "cache", "manual")
CACHE_PREFIXES = ("tablet:", "waystone:")  # Cache quotes accepted for manual/tablet.
# Strategy limits (C2 from QA on 28/11): a manual price of 1e308 ex multiplied by 1e10 became `Infinity` and froze the UI.
# The price is checked in div against the same limit as "suggest price" (100,000 div). Exalted prices are checked after
# conversion at the league rate (without a rate, up to 100,000 × `MAX_EX_PER_DIV` ex). The limits keep costs finite.
MAX_PRICE = 100_000.0  # Div per unit.
MAX_EX_PER_DIV = 1_000.0  # Highest acceptable rate when the league's rate is unknown.
MAX_QUANTITY = 10_000.0
MAX_USES = 1_000.0  # Uses of a tablet.
UNIT_CAP = MAX_PRICE * MAX_EX_PER_DIV  # Div per unit of a stored row. A value above this is an overflow instead of a price.
PRICE_CAPS = {"div": MAX_PRICE, "ex": MAX_PRICE * MAX_EX_PER_DIV}  # Limit on the entered amount, by currency.
_LOG = logging.getLogger(__name__)
_WARNED: set = set()  # Profiles and stored costs with invalid values already logged in this execution.
# Cached quote by key: (name, value in div), or None without a quote.
ExtraPrice = Callable[[str], tuple[str, float] | None]


@dataclass(frozen=True)
class CostLine:
    """Component already priced and frozen in a run."""

    label: str
    quantity: float
    unit_divine: float
    item_id: str | None = None
    source: str | None = None  # catalog, cache, or manual (None for costs saved before the source field).
    use: int | None = None  # Tablet: which use this map consumed (1..uses).
    uses: int | None = None
    # No quote on map entry (or a price in exalted without the league's Ex/Div rate). The row is
    # excluded from the cost with `unit_divine` set to 0, and the profit badge warns about it. This differs from costing 0.
    unpriced: bool = False

    @property
    def total(self) -> float:
        return self.quantity * self.unit_divine

    def to_dict(self) -> dict:
        return {"label": self.label, "quantity": self.quantity, "unit_divine": self.unit_divine,
                "item_id": self.item_id, "total": self.total, "source": self.source, "use": self.use,
                "uses": self.uses, "unpriced": self.unpriced}

    @classmethod
    def from_dict(cls, data: dict) -> "CostLine":
        """Row saved on a map. A quantity or price over the limit, non-finite, or absent (database predating the limit)
        becomes an unquoted row excluded from the total, with a log warning. The state never contains `Infinity`."""
        source = data.get("source") if data.get("source") in SOURCES else None
        use, uses = _stored(data.get("use"), MAX_USES), _stored(data.get("uses"), MAX_USES)
        quantity, unit = _stored(data.get("quantity"), MAX_QUANTITY), _stored(data.get("unit_divine"), UNIT_CAP)
        label, bad = str(data.get("label", "")), quantity is None or unit is None
        if bad:
            _warn(("line",), "Custo de mapa gravado com valor inválido: a linha fica sem cotação.")
            quantity = unit = 0.0
        item_id = data.get("item_id") if isinstance(data.get("item_id"), str) else None
        return cls(label, quantity, unit, item_id, source, int(use) if use is not None else None,
                   int(uses) if uses is not None else None, bad or data.get("unpriced") is True)


@dataclass
class RunCost:
    source: str  # "profile", "suggestion", or "custom"
    lines: list[CostLine] = field(default_factory=list)
    profile: str | None = None
    profile_id: int | None = None

    @property
    def total(self) -> float:
        return sum(line.total for line in self.lines)

    @property
    def unpriced(self) -> int:
        """Unquoted rows excluded from `total`."""
        return sum(1 for line in self.lines if line.unpriced)

    def to_dict(self) -> dict:
        return {"source": self.source, "profile": self.profile, "profile_id": self.profile_id, "total": self.total,
                "lines": [line.to_dict() for line in self.lines]}

    @classmethod
    def from_json(cls, text: str | None) -> "RunCost | None":
        """Stored `cost_json` that is unreadable or is not an object becomes "no cost", with a warning. Reading history
        or the session can continue."""
        if not text:
            return None
        try:
            data = json.loads(text)
            return cls.from_dict(data) if isinstance(data, dict) else _unreadable_cost()
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            return _unreadable_cost()

    @classmethod
    def from_dict(cls, data: dict | None) -> "RunCost | None":
        if not data:
            return None
        return cls(data.get("source", "custom"), [CostLine.from_dict(line) for line in data.get("lines", [])],
                   *(value if isinstance(value, (str, int)) else None for value in (data.get("profile"), data.get("profile_id"))))


class InvalidProfile(ValueError):
    """Profile received from the UI with a field in an unexpected format."""

    component_index: int | None = None


def profile_reply_fields(command: str, message: dict) -> dict:
    request_id = message.get("profile_request_id")
    if command == "profile_save" and isinstance(request_id, str) and len(request_id) == 36:
        return {"profile_request_id": request_id}
    return {}


def _unreadable_cost() -> None:
    _warn(("cost",), "Custo de mapa gravado ilegível: o mapa aparece sem custo.")
    return None


def _nonnegative(value, field: str, limit: float = math.inf) -> float:
    """Number from 0 through `limit`. Booleans do not count as numbers."""
    try:
        number = float(value) if not isinstance(value, bool) else math.nan
    except (TypeError, ValueError, OverflowError):
        raise InvalidProfile(message_text("engine.cost.number_required", field=field)) from None
    if math.isnan(number):
        raise InvalidProfile(message_text("engine.cost.number_required", field=field))
    if number < 0:
        raise InvalidProfile(message_text("engine.cost.number_negative", field=field))
    if number > limit:
        raise InvalidProfile(message_text("engine.cost.number_limit", field=field, limit=limit, unit=""))
    return number


def _uses(value) -> int:
    """Entered tablet uses: an integer from 1 through `MAX_USES`. Text and booleans do not count as numbers."""
    number = _nonnegative(value if isinstance(value, (int, float)) else None, "uses", MAX_USES)
    if number < 1:
        raise InvalidProfile(message_text("engine.cost.tablet_needs_use"))
    if not number.is_integer():
        raise InvalidProfile(message_text("engine.cost.uses_integer"))
    return int(number)


def whole_uses(component: dict) -> int:
    """Number of uses a strategy tablet is worth: the integer part (F16). A strategy saved before validation may
    contain a decimal (2.5). The counter always counted whole cycles, and the price follows the same cycle so the
    sum of the maps for a tablet equals its price. The saved value stays as is until the player corrects it."""
    return int(component["uses"])


def _price(raw: dict, unit: str, catalog: Catalog | None) -> float:
    """Entered price, checked in div. For exalted, uses the league rate once loaded."""
    value = raw.get("price")
    if value is None or (isinstance(value, str) and not value.strip()):
        raise InvalidProfile(message_text("engine.cost.price_required"))
    price = _nonnegative(value, "price")
    if price >= PRICE_CAPS[unit]:
        raise InvalidProfile(message_text("engine.cost.price_limit", limit=PRICE_CAPS[unit], unit=unit))
    rate = _rate(catalog) if unit == "ex" else 1.0
    if rate and price / rate >= MAX_PRICE:
        raise InvalidProfile(message_text("engine.cost.price_limit", limit=MAX_PRICE, unit="div"))
    return price


def _quantity(value, index: int) -> float:
    try:
        number = _nonnegative(value, "quantity", MAX_QUANTITY)
        if number < 1:
            raise InvalidProfile(message_text("engine.cost.quantity_minimum"))
        return number
    except InvalidProfile as error:
        error.component_index = index
        raise


def _rate(catalog: Catalog | None) -> float | None:
    try:
        rate = catalog.snapshot().exalted_per_divine if catalog is not None else None
    except (AttributeError, TypeError):
        return None
    return rate if isinstance(rate, (int, float)) and math.isfinite(rate) and rate > 0 else None


def _stored(value, limit: float) -> float | None:
    """Number stored in the database within the limit. None if absent, not finite, negative, or over the limit."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and 0 <= number <= limit else None


def _warn(key, message: str, *args) -> None:
    """Log a warning once per execution (profiles are reread for each UI state)."""
    if key not in _WARNED:
        _WARNED.add(key)
        _LOG.warning(message, *args)


def _finite_or_none(value):
    """The stored value as is if it is a finite number, even outside the limit. Everything else (non-finite, text,
    boolean) becomes None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if math.isfinite(value) else None


def stored_profile(profile: dict) -> dict:
    """Profile read from the database and validated again so a database predating the limits (or edited by hand) cannot
    freeze the UI. A component with a malformed or out-of-range price, quantity, or use count is marked
    `invalid` and returned as an unquoted row (left out of the cost, not treated as 0). Keep the stored finite value as is
    for the player to see and fix in the editor (saving validates it again). Only non-finite values become None.
    A component that is not an object is omitted, and the profile is flagged."""
    components, raw = [], profile.get("components")
    damaged = raw is not None and not isinstance(raw, list)  # There is nothing to iterate because this is not a list.
    for index, component in enumerate(raw if isinstance(raw, list) else []):
        if not isinstance(component, dict):
            damaged = True
            continue
        fixed, kind = dict(component), component.get("kind")
        bad = kind not in KINDS or (kind == "catalog" and not isinstance(fixed.get("item_id"), str)) or (
            kind != "catalog" and (fixed.get("unit") not in UNITS or not isinstance(fixed.get("label"), str)))
        limits = [("quantity", MAX_QUANTITY)] + (
            [("price", PRICE_CAPS.get(fixed.get("unit"), MAX_PRICE))] if kind in ("manual", "tablet") else []) + (
            [("uses", MAX_USES)] if kind == "tablet" else [])
        for key, limit in limits:
            number = _stored(fixed.get(key), limit)
            if number is None or (key in ("uses", "quantity") and number < 1):
                fixed[key], bad = _finite_or_none(fixed.get(key)), True
            else:
                fixed[key] = number
        if bad:
            fixed["invalid"] = True
            _warn(("profile", profile.get("id"), index), "Estratégia #%s: componente %d com valor inválido; fica "
                  "sem cotação até ser corrigido.", profile.get("id"), index)
        elif kind == "tablet" and not fixed["uses"].is_integer():
            _warn(("uses", profile.get("id"), index), "Estratégia #%s: componente %d com usos decimais; vale a parte "
                  "inteira (o ciclo que o contador já usa) até ser corrigido.", profile.get("id"), index)
        components.append(fixed)
    found = {**profile, "components": components}
    if damaged:
        found["invalid"] = True
    return found


def unreadable_profile(profile_id: int, name: str) -> dict:
    """Strategy whose stored JSON is not an object. It stays in the list for deletion or recreation, without a cost."""
    _warn(("profile", profile_id), "Estratégia #%s gravada ilegível: aparece sem componentes até ser recriada.",
          profile_id)
    return {"id": profile_id, "name": name or "?", "components": [], "invalid": True}


def validate_profile(data: dict, catalog: Catalog | None) -> dict:
    """Normalize allowed fields. With no catalog, compare a retry independently of current market data."""
    if not isinstance(data, dict) or not isinstance(data.get("components", []), list):
        raise InvalidProfile(message_text("engine.cost.profile_invalid"))
    name = str(data.get("name", "")).strip()[:60]
    if not name:
        raise InvalidProfile(message_text("engine.cost.profile_name_missing"))
    components = []
    for index, raw in enumerate(data.get("components", [])[:40]):
        if not isinstance(raw, dict):
            raise InvalidProfile(message_text("engine.cost.component_invalid"))
        kind = raw.get("kind")
        if kind not in KINDS:
            raise InvalidProfile(message_text("engine.cost.component_unknown"))
        if kind == "catalog":
            item_id = str(raw.get("item_id", "")).strip()
            if not item_id:
                raise InvalidProfile(message_text("engine.cost.choose_item"))
            if catalog is not None and catalog.get(item_id) is None:
                raise InvalidProfile(message_text("engine.cost.item_unknown", item_id=item_id))
            components.append({"kind": kind, "item_id": item_id,
                               "quantity": _quantity(raw.get("quantity"), index)})
            continue
        label = str(raw.get("label", "")).strip()[:60]
        if not label:
            raise InvalidProfile(message_text("engine.cost.component_name_missing"))
        unit = raw.get("unit", "div")
        if unit not in UNITS:
            raise InvalidProfile(message_text("engine.cost.currency_invalid"))
        try:
            price = _price(raw, unit, catalog)
        except InvalidProfile as error:
            error.component_index = index
            raise
        component = {"kind": kind, "label": label, "price": price, "unit": unit,
                     "quantity": _quantity(raw.get("quantity", 1), index)}
        cached = str(raw.get("item_id") or "").strip()
        if cached:
            if not cached.startswith(CACHE_PREFIXES) or len(cached) > 120:
                raise InvalidProfile(message_text("engine.cost.cache_unsupported"))
            component["item_id"] = cached
        if kind == "tablet":
            component["uses"] = _uses(raw.get("uses"))
        components.append(component)
    return {"name": name, "components": components}


def tablet_key(profile_id, component: dict) -> str:
    """Usage counter key for a tablet in the profile (cached quote or name)."""
    return f"{profile_id}:{component.get('item_id') or component['label']}"


def price_now(catalog: Catalog, item: CatalogItem) -> float | None:
    """Item value to include in the sum now. None means no quote. Only a catalog with provenance knows
    (`FeedCatalog.quote`). In other catalogs, use the item's value."""
    quote = getattr(catalog, "quote", None)
    found = quote(item.id) if quote else None
    return item.value_divine if found is None else found.value


def price_profile(profile: dict, catalog: Catalog, extra_price: ExtraPrice | None = None,
                  uses: dict[str, int] | None = None) -> RunCost:
    """Prices the profile now and freezes the result in the run.

    `extra_price`: cached tablet and waystone quote (fallback is the entered price).
    `uses`: current use of each tablet on this map (key from `tablet_key`), so the row can show "use 3 of 10".
    An item without a quote or an exalted price without the league's Ex/Div rate (quotes have yet to load)
    becomes an `unpriced` row. It stays out of the total instead of counting as 0 or converting 1 to 1."""
    exalted_per_divine = catalog.snapshot().exalted_per_divine
    lines = []
    if profile.get("invalid") and not profile.get("components"):  # Unreadable strategy: cost unknown.
        return RunCost("profile", [CostLine(profile.get("name") or "?", 0.0, 0.0, None, "manual", unpriced=True)],
                       profile.get("name"), profile.get("id"))
    for component in profile["components"]:
        if component.get("invalid"):  # Invalid stored value (stored_profile): excluded from the cost, without a quote.
            lines.append(CostLine(component.get("label") or component.get("item_id") or "?", 0.0, 0.0,
                                  component.get("item_id"), "manual", unpriced=True))
            continue
        if component["kind"] == "catalog":
            item = catalog.get(component["item_id"])
            if item is None:  # Removed from the catalog or ID changed at the source. The cost is unknown, rather than absent.
                lines.append(CostLine(component["item_id"], component["quantity"], 0.0, component["item_id"],
                                      "manual", unpriced=True))
                continue
            value = price_now(catalog, item)
            lines.append(CostLine(item.name, component["quantity"], value or 0.0, item.id, "catalog",
                                  unpriced=value is None))
            continue
        item_id = component.get("item_id")
        quote = extra_price(item_id) if extra_price and item_id else None
        unpriced = False
        if quote and 0 < quote[1] <= UNIT_CAP:  # A value above the limit (or infinite) does not qualify as a quote. Use the entered price.
            price, source = quote[1], "cache"
        elif component["price"] == 0:
            price, source, unpriced = 0.0, "manual", bool(item_id)
        elif component["unit"] == "ex" and not exalted_per_divine:
            price, source, unpriced = 0.0, "manual", True
        else:
            price, source = component["price"] / (exalted_per_divine if component["unit"] == "ex" else 1.0), "manual"
        use = total_uses = None
        if component["kind"] == "tablet":
            total_uses = whole_uses(component)
            price /= total_uses
            use = (uses or {}).get(tablet_key(profile.get("id"), component))
        lines.append(CostLine(component["label"], component["quantity"], price, item_id, source,
                              use, total_uses, unpriced))
    return RunCost("profile", lines, profile["name"], profile.get("id"))


class CostCheck(StrEnum):
    """Map cost badge: what the strategy expected compared with what disappeared from inventory."""

    CONFIRMED = "confirmed"  # All expected catalog items disappeared (at least in the expected quantities).
    UNSEEN = "unseen"  # None disappeared. The baseline is stale or the strategy went unused.
    PARTIAL = "partial"  # Only some disappeared.


def check_cost(cost: RunCost | None, consumed: dict[str, float]) -> CostCheck | None:
    """Cost badge, or None without a strategy containing a catalog item (nothing to check).

    `consumed`: amount that disappeared, by item. Informational only. Does not adjust the cost."""
    if cost is None or cost.source != "profile":
        return None
    expected: dict[str, float] = {}
    for line in cost.lines:
        # Only currency catalog items. A multi-use tablet does not disappear on each map.
        if line.item_id and line.quantity > 0 and line.source in (None, "catalog"):
            expected[line.item_id] = expected.get(line.item_id, 0.0) + line.quantity
    if not expected:
        return None
    seen = {key: min(consumed.get(key, 0.0), quantity) for key, quantity in expected.items()}
    if all(seen[key] >= quantity for key, quantity in expected.items()):
        return CostCheck.CONFIRMED
    if not any(seen.values()):
        return CostCheck.UNSEEN
    return CostCheck.PARTIAL
