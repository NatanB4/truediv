"""Configured market categories and their catalog and quote rows."""

import json
import logging
from math import isfinite
import re
from typing import NamedTuple

from . import quote_age
from .catalog import DEFAULT_TYPES, _exchange_rates, _number
from .price_range import SOURCE_CONFIDENCE, confidence_range
from .run_check import sound_unit

EXCHANGE_ROUTE = "exchange/current/overview"
STASH_ROUTE = "stash/current/item/overview"
_ROUTES = {"exchange": EXCHANGE_ROUTE, "stash": STASH_ROUTE}
_UNIQUE_TYPES = (
    "UniqueWeapons", "UniqueArmours", "UniqueAccessories", "UniqueFlasks",
    "UniqueCharms", "UniqueJewels", "UniqueSanctumRelics", "UniqueTablets",
)
# These gems stay outside the local 1x1 currency catalog.
_GEM_TYPES = ("LineageSupportGems", "UncutGems")
_UNCUT_LEVEL = re.compile(r"^(?P<group>.+?) \(Level (?P<level>[0-9]+)\)$")
_CATEGORY_NAME = re.compile(r"[A-Za-z][A-Za-z0-9]{0,63}")
_MAX_EXTRA_TYPES = 16
_LOG = logging.getLogger(__name__)


class Category(NamedTuple):
    name: str
    route: str
    prefix: str


def category_plan(config: str) -> tuple[Category, ...]:
    """Add validated route/category pairs to the built-in collection plan."""
    categories = {
        **{name: Category(name, EXCHANGE_ROUTE, "exchange") for name in (*DEFAULT_TYPES, *_GEM_TYPES)},
        **{name: Category(name, STASH_ROUTE, "unique") for name in _UNIQUE_TYPES},
        "PrecursorTablets": Category("PrecursorTablets", STASH_ROUTE, "tablet"),
    }
    built_in_count = len(categories)
    entries = config.strip().split(",") if config.strip() else []
    for entry in entries:
        route, _, name = entry.strip().partition(":")
        if route not in _ROUTES or not _CATEGORY_NAME.fullmatch(name):
            raise ValueError("TRUEDIV_PRICE_CATEGORIES expects exchange:Category or stash:Category")
        existing = categories.get(name)
        if existing and existing.route != _ROUTES[route]:
            raise ValueError("TRUEDIV_PRICE_CATEGORIES assigns conflicting routes to a category")
        categories.setdefault(name, Category(name, _ROUTES[route], "unique" if route == "stash" else "exchange"))
    if len(categories) - built_in_count > _MAX_EXTRA_TYPES:
        raise ValueError("TRUEDIV_PRICE_CATEGORIES accepts at most 16 additional categories")
    # Exchange overviews can supply a fallback rate before the stash categories are collected.
    return tuple(sorted(categories.values(), key=lambda kind: kind.route != EXCHANGE_ROUTE))


def exchange_rates(data: dict) -> tuple[float, float] | None:
    core = data.get("core")
    if core is None:
        return None
    factor, rate = _exchange_rates(core)
    if not quote_age.rate(rate):
        raise ValueError("Invalid Exalted/Divine rate")
    return factor, rate


def _item(row: object, category: Category, id_field: str) -> dict | None:
    if not isinstance(row, dict):
        return None
    source_id, name = row.get(id_field), row.get("name")
    if not isinstance(source_id, str) or not source_id.strip() or not isinstance(name, str) or not name.strip():
        return None
    result = {
        "id": f"{category.prefix}:{source_id}", "source_id": source_id, "name": name, "category": category.name,
        "base_type": row.get("baseType") if isinstance(row.get("baseType"), str) else None,
        "icon": next((row[field] for field in ("icon", "image") if isinstance(row.get(field), str) and row[field]), None),
    }
    level = _UNCUT_LEVEL.fullmatch(name) if category.name == "UncutGems" else None
    if level and len(level["level"]) <= 3:
        result["group"], result["level"] = level["group"], int(level["level"])
    return result


def _quote(line: dict, item: dict, unique: bool, factor: float, fetched: str) -> tuple[str, dict] | None:
    try:
        price = quote_age.price(_number(line.get("primaryValue")) * factor)
    except (ValueError, OverflowError):
        return None
    variant = line.get("variant") if unique else None
    if not price or (variant is not None and not isinstance(variant, str)):
        return None
    corrupted = bool(line.get("corrupted")) if unique else False
    listing_count = line.get("listingCount") if unique else None
    if type(listing_count) is not int or not sound_unit(listing_count):
        listing_count = None
    volume = _volume_in_divine(line.get("volumePrimaryValue"), factor) if not unique else None
    band = None
    if item["id"] != "exchange:divine":
        try:
            band = confidence_range(price, listing_count=listing_count, volume_divine=volume,
                                    sparkline=line.get("sparkLine" if unique else "sparkline"))
        except OverflowError:
            band = confidence_range(price, listing_count=listing_count, volume_divine=volume)
    key = json.dumps([item["id"], variant, corrupted], ensure_ascii=False)
    return key, {
        "item_id": item["id"], "variant": variant, "corrupted": corrupted,
        "value_divine": price, "listing_count": listing_count, "fetched_at": fetched,
        **({"volume_divine": volume} if volume is not None else {}),
        **({"low_divine": band[0], "high_divine": band[1], "range_source": SOURCE_CONFIDENCE} if band else {}),
    }


def _volume_in_divine(volume: object, factor: float) -> float | None:
    try:
        traded = _number(volume) * factor
        return traded if sound_unit(traded) else None
    except (ValueError, OverflowError):
        return None


def market_rows(data: dict, category: Category, factor: float | None, fetched: str) -> tuple[dict, dict, bool]:
    """Return catalog entries, quotes, and whether every priced row failed item validation."""
    unique = category.route == STASH_ROUTE
    id_field = "itemId" if unique else "id"
    lines = data["lines"]
    rows = lines if unique else data["items"]
    if not isinstance(lines, list) or not isinstance(rows, list) or quote_age.parse(fetched) is None:
        raise ValueError("Invalid market overview")
    items: dict[str, dict] = {}
    if not unique:
        for row in rows:
            item = _item(row, category, id_field)
            if item is not None:
                items[item["id"]] = item
    quotes: dict[str, dict] = {}
    has_priced_rows = has_valid_priced_item = False
    rejected = 0
    for line in lines:
        if not isinstance(line, dict):
            rejected += 1
            continue
        if unique:
            item = _item(line, category, id_field)
            if item is not None:
                items[item["id"]] = item
        else:
            item_id = line.get(id_field)
            item = items.get(f"{category.prefix}:{item_id}") if isinstance(item_id, str) else None
        listed_price = line.get("primaryValue")
        if listed_price is None or (isinstance(listed_price, float) and not isfinite(listed_price)):
            continue
        has_priced_rows = True
        has_valid_priced_item = has_valid_priced_item or item is not None
        if factor is None:
            continue
        quote = _quote(line, item, unique, factor, fetched) if item is not None else None
        if quote is None:
            rejected += 1
        else:
            key, value = quote
            quotes[key] = value
    if rejected and factor is not None:
        _LOG.warning("Categoria %s: %s cotações descartadas", category.name, rejected)
    return items, quotes, has_priced_rows and not has_valid_priced_item
