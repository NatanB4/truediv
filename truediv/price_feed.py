"""Collects and publishes the JSON used by the TrueDiv client."""

from datetime import UTC, datetime
from dataclasses import dataclass
from hashlib import sha256
from http.client import IncompleteRead
import json
import re
import logging
from pathlib import Path
import time
from typing import Callable
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .catalog import DEFAULT_TYPES, _atomic_write, _exchange_rates, _number
from .price_range import SOURCE_CONFIDENCE, ExchangeRange, confidence_range, widen

_ROOT = "https://poe.ninja/poe2/api/economy"
_UNIQUE_TYPES = (
    "UniqueWeapons", "UniqueArmours", "UniqueAccessories", "UniqueFlasks",
    "UniqueCharms", "UniqueJewels", "UniqueSanctumRelics", "UniqueTablets",
)
# Precursor tablets: price by type and rarity (rarity is not shown in the
# inventory, so consumers use the lowest price for the type).
_TABLET_TYPES = ("PrecursorTablets",)
# Valuable gems (exchange): Lineage has separate artwork for each gem. Uncut has one entry per
# level and only 3 artworks. The client reads the level in the corner (Roman numeral), and if it
# cannot, uses the lowest price in the group. Deliberately outside DEFAULT_TYPES because the app's
# 1x1 reader has no regular gems as competing matches. The extended currency
# reader (money_reader), which includes them, recognizes gems.
_GEM_TYPES = ("LineageSupportGems", "UncutGems")
_UNCUT_LEVEL = re.compile(r"^(?P<group>.+?) \(Level (?P<level>\d+)\)$")
_ITEM_ROUTE = "stash/current/item/overview"
_EXCHANGE_ROUTE = "exchange/current/overview"
_ERRORS = (OSError, IncompleteRead, ValueError, KeyError, TypeError, OverflowError)
# Leagues per collection in `auto` mode: each costs ~23 calls to the source once per cycle.
MAX_LEAGUES = 8
_LOG = logging.getLogger(__name__)


def league_key(league: str) -> str:
    return sha256(league.encode()).hexdigest()


def _write(path: Path, data: dict) -> bool:
    encoded = json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True)
    if not path.exists() or path.read_text(encoding="utf-8") != encoded:
        _atomic_write(path, encoded.encode())
        return True
    return False


def _read(path: Path, default: dict) -> dict:
    try:
        return json.loads(path.read_bytes())
    except FileNotFoundError:
        return default


class PoeNinja:
    def __init__(self, user_agent: str) -> None:
        self.user_agent = user_agent
        self.responses: dict[str, tuple[str | None, object, str]] = {}

    def fetch(self, route: str, **params) -> tuple[object, str]:
        url = f"{_ROOT}/{route}"
        if params:
            url += "?" + urlencode(params)
        previous = self.responses.get(url)
        headers = {"User-Agent": self.user_agent, "Accept": "application/json"}
        if previous and previous[0]:
            headers["If-None-Match"] = previous[0]
        request = Request(url, headers=headers)
        for retry in (0.5, 1.0, None):
            time.sleep(0.15)
            try:
                with urlopen(request, timeout=10) as response:
                    data = json.load(response)
                    fetched = datetime.now(UTC).isoformat()
                    self.responses[url] = (response.headers.get("ETag"), data, fetched)
                    return data, fetched
            except HTTPError as error:
                error.close()
                if error.code == 304 and previous:
                    return previous[1], previous[2]
                if retry is None or not 500 <= error.code < 600:
                    raise
            except (OSError, IncompleteRead):
                if retry is None:
                    raise
            time.sleep(retry)
        raise AssertionError("HTTP retry loop exhausted")

    def leagues(self) -> list[dict]:
        """Leagues currently listed by the source, in its order: `[{"id", "name"}]`."""
        listed, _ = self.fetch("leagues")
        found: dict[str, dict] = {}
        for row in listed if isinstance(listed, list) else []:
            league = row.get("id") if isinstance(row, dict) else None
            if isinstance(league, str) and league.strip() and league not in found:
                name = row.get("name")
                found[league] = {"id": league, "name": name if isinstance(name, str) and name.strip() else league}
        if not found:
            raise ValueError("A fonte não informou as ligas atuais")
        return list(found.values())


def targets(source: PoeNinja, selection: str) -> list[dict]:
    """Leagues to collect: `auto` = all leagues listed by the source, otherwise the supplied comma-separated names."""
    if selection.strip() == "auto":
        listed = source.leagues()
        if len(listed) > MAX_LEAGUES:
            _LOG.warning("A fonte lista %s ligas; coletando as %s primeiras", len(listed), MAX_LEAGUES)
        return listed[:MAX_LEAGUES]
    names = dict.fromkeys(name.strip() for name in selection.split(",") if name.strip())
    if not names:
        raise ValueError("Nenhuma liga configurada")
    return [{"id": name, "name": name} for name in names]


def _market_rows(data: dict, category: str, unique: bool, factor: float, fetched: str, prefix: str | None = None):
    """Quote rows. `unique` = items route (stash), with variant and corruption."""
    exchange_items = {} if unique else {item["id"]: item for item in data["items"]}
    prefix = prefix or ("unique" if unique else "exchange")
    for line in data["lines"]:
        item_id = line["itemId"] if unique else line["id"]
        meta = line if unique else exchange_items.get(item_id)
        if meta is None:
            continue
        key = f"{prefix}:{item_id}"
        variant = line.get("variant") if unique else None
        corrupted = bool(line.get("corrupted")) if unique else False
        quote_key = json.dumps([key, variant, corrupted], ensure_ascii=False)
        price = _number(_number(line["primaryValue"]) * factor)
        volume = line.get("volumePrimaryValue")
        listing_count = line.get("listingCount") if unique else None
        if type(listing_count) is not int or listing_count < 0:
            listing_count = None
        band = confidence_range(
            price, listing_count=listing_count,
            volume_divine=volume * factor if not unique and isinstance(volume, (int, float)) else None,
            sparkline=line.get("sparkLine" if unique else "sparkline")) if key != "exchange:divine" else None
        item = {
            "id": key, "source_id": item_id, "name": meta["name"], "category": category,
            "base_type": meta.get("baseType"), "icon": meta.get("icon") or meta.get("image"),
        }
        level = _UNCUT_LEVEL.match(meta["name"]) if category == "UncutGems" else None
        if level:  # Same art at every level. The client groups by "group".
            item["group"], item["level"] = level["group"], int(level["level"])
        yield quote_key, {
            "item_id": key, "variant": variant, "corrupted": corrupted,
            "value_divine": price, "listing_count": listing_count,
            "fetched_at": fetched,
            **({"low_divine": band[0], "high_divine": band[1], "range_source": SOURCE_CONFIDENCE} if band else {}),
        }, key, item


def _widen_currencies(quotes: dict, items: dict, league: str, exalted_per_divine: float,
                      exchange: Callable[[str, float], dict[str, ExchangeRange]] | None) -> None:
    """Currencies with a confidence range also use the GGG range. On error, continue without it."""
    if exchange is None:
        return
    try:
        ranges = exchange(league, exalted_per_divine)
    except _ERRORS as error:
        _LOG.warning("Faixa da Currency Exchange indisponível (%s)", type(error).__name__)
        return
    for price in quotes.values():
        item = items.get(price["item_id"])
        found = ranges.get(item["name"]) if item and price["item_id"].startswith("exchange:") else None
        if found and "low_divine" in price:
            confidence = (price["low_divine"], price["high_divine"])
            low, high, source = widen(price["value_divine"], confidence, found)
            price.update(low_divine=low, high_divine=high, range_source=source)


@dataclass(frozen=True)
class RefreshResult:
    league: str  # First in the list, used for leagueless `prices.json`, which only older clients request.
    previous_league: str | None
    quote_count: int
    item_count: int
    fetched_at: str
    changed: bool
    collected: tuple[str, ...] = ()  # Leagues with new snapshots in this cycle.
    failed: tuple[str, ...] = ()


def _category_dates(quotes: dict, items: dict) -> dict:
    """Per category, latest quote and quote count. This exposes stale categories
    whose updates failed (the overall snapshot date would hide them)."""
    found: dict[str, dict] = {}
    for row in quotes.values():
        category = (items.get(row["item_id"]) or {}).get("category") or "Other"
        entry = found.setdefault(category, {"fetched_at": row["fetched_at"], "quotes": 0})
        entry["fetched_at"] = max(entry["fetched_at"], row["fetched_at"])
        entry["quotes"] += 1
    return found


def _network_down(error: Exception) -> bool:
    """Network or source-wide failure (rather than a league-specific one). The other leagues would hit the same error."""
    if isinstance(error, HTTPError):
        return error.code == 429 or error.code >= 500
    return isinstance(error, (OSError, IncompleteRead))


def refresh(source: PoeNinja, selection: str, directory: Path, extras: list[dict] = (),
            money_arts: Callable[[str], list[dict]] | None = None,
            exchange: Callable[[str, float], dict[str, ExchangeRange]] | None = None) -> RefreshResult:
    """Collects each requested league and publishes one snapshot per league and the `leagues.json` index.

    The server does not choose anyone's league. The app requests its own by name
    (`/prices.json?league=`) and shows the index list for the player to choose from.
    Leagueless `prices.json` (first in the list) remains only for older clients.
    Failure in one league does not stop the rest. Reraise the first error at the end while leaving what
    was already published in place.

    `selection`: `auto` (all leagues listed by the source) or comma-separated names.
    `extras`: extra catalog entries (see extra_catalog.py). They supply art and dimensions
    missing from poe.ninja and never override an entry from it.
    `money_arts(liga)`: official currency catalog (trade_static.TradeStatic), published
    under "money_arts". An empty result keeps the previous section.
    `exchange(liga, exalted_por_divine)`: GGG Currency Exchange range by name
    (currency_exchange.CurrencyExchange). Widens currency ranges without changing the mean.
    """
    leagues = targets(source, selection)
    snapshots: dict[str, tuple[dict, int]] = {}
    errors: dict[str, Exception] = {}
    for league in leagues:
        try:
            snapshots[league["id"]] = _refresh_league(source, league["id"], directory, extras, exchange)
        except _ERRORS as error:
            errors[league["id"]] = error
            _LOG.warning("Liga %s sem coleta neste ciclo (%s)", league["id"], type(error).__name__)
            if _network_down(error):
                break  # Missing leagues keep the previous snapshot.
    _write_index(directory, leagues, snapshots)
    primary = leagues[0]["id"]
    if primary in errors:
        raise errors[primary]
    snapshot, item_count = snapshots[primary]
    catalog_path = directory / "catalog.json"
    arts = money_arts(primary) if money_arts else []
    if arts:
        _write(catalog_path, {**_read(catalog_path, {"schema_version": 1, "items": {}}), "money_arts": arts})
    current_path = directory / "prices.json"
    previous_league = _read(current_path, {}).get("league")
    changed = _write(current_path, snapshot)
    return RefreshResult(primary, previous_league, len(snapshot["quotes"]), item_count, snapshot["fetched_at"],
                         changed, tuple(snapshots), tuple(errors))


def _write_index(directory: Path, leagues: list[dict], snapshots: dict[str, tuple[dict, int]]) -> None:
    """`leagues.json`: requested leagues in source order, with the date and size of each snapshot
    (null `fetched_at` means listed but not quoted yet)."""
    rows = []
    for league in leagues:
        found = snapshots.get(league["id"])
        key = league_key(league["id"])
        snapshot = found[0] if found else _read(directory / "leagues" / f"{key}.json", {})
        rows.append({"id": league["id"], "name": league["name"], "fetched_at": snapshot.get("fetched_at"),
                     "quotes": len(snapshot.get("quotes") or {})})
    _write(directory / "leagues.json", {"schema_version": 1, "source": "poe.ninja", "leagues": rows})


def _refresh_league(source: PoeNinja, league: str, directory: Path, extras: list[dict],
                    exchange: Callable[[str, float], dict[str, ExchangeRange]] | None) -> tuple[dict, int]:
    """Collects a league and saves its snapshot and the catalog. Returns the snapshot and the catalog's item count."""
    leagues = directory / "leagues"
    leagues.mkdir(parents=True, exist_ok=True)
    league_path = leagues / f"{league_key(league)}.json"
    old = _read(league_path, {"quotes": {}, "fetched_at": None})
    catalog_path = directory / "catalog.json"
    catalog = _read(catalog_path, {"schema_version": 1, "items": {}})

    currency, rate_fetched_at = source.fetch(_EXCHANGE_ROUTE, league=league, type="Currency")
    divine_per_primary, exalted_per_divine = _exchange_rates(currency["core"])
    currencies = list(_market_rows(currency, "Currency", False, divine_per_primary, rate_fetched_at))
    if not currencies:
        raise ValueError("A liga ainda não tem cotações de moedas válidas")

    quotes = dict(old["quotes"])
    items = dict(catalog["items"])
    newest = old["fetched_at"] or rate_fetched_at
    for quote_key, price, key, item in currencies:
        quotes[quote_key], items[key] = price, item
        newest = max(newest, price["fetched_at"])

    unique_available = False
    categories = [(kind, False, None) for kind in DEFAULT_TYPES if kind != "Currency"]
    categories += [(kind, False, None) for kind in _GEM_TYPES]
    categories += [(kind, True, None) for kind in _UNIQUE_TYPES]
    categories += [(kind, True, "tablet") for kind in _TABLET_TYPES]
    for category, unique, prefix in categories:
        try:
            route = _ITEM_ROUTE if unique else _EXCHANGE_ROUTE
            data, fetched = source.fetch(route, league=league, type=category)
            factor = divine_per_primary if unique else (
                _exchange_rates(data["core"])[0] if data["lines"] else 1
            )
            rows = list(_market_rows(data, category, unique, factor, fetched, prefix))
        except _ERRORS as error:
            _LOG.warning("Categoria %s indisponível (%s)", category, type(error).__name__)
            continue
        unique_available = unique_available or (unique and prefix is None and bool(rows))
        for quote_key, price, key, item in rows:
            quotes[quote_key], items[key] = price, item
            newest = max(newest, price["fetched_at"])

    if not old["quotes"] and not unique_available:
        raise ValueError("A liga ainda não tem cotações de únicos válidas")
    ninja_names = {item["name"] for item in items.values() if item.get("source") not in {"repoe", "manual"}}
    for key in [k for k, item in items.items() if item.get("source") == "repoe" and item["name"] in ninja_names]:
        del items[key]  # poe.ninja now has this unique. Drop the RePoE copy.
    for entry in extras:
        if entry["id"] not in items and entry["name"] not in ninja_names:  # poe.ninja takes precedence.
            items[entry["id"]] = entry
        manual = entry.get("price_divine")
        quote_key = json.dumps([entry["id"], None, False], ensure_ascii=False)
        if isinstance(manual, (int, float)) and not any(q["item_id"] == entry["id"] for q in quotes.values()):
            quotes[quote_key] = {"item_id": entry["id"], "variant": None, "corrupted": False,
                                 "value_divine": float(manual), "listing_count": None,
                                 "fetched_at": newest, "source": "manual"}
    _widen_currencies(quotes, items, league, exalted_per_divine, exchange)
    snapshot = {
        "schema_version": 1, "league": league, "source": "poe.ninja",
        "fetched_at": newest, "exalted_per_divine": exalted_per_divine, "quotes": quotes,
        "rate_fetched_at": rate_fetched_at, "categories": _category_dates(quotes, items),
    }
    _write(catalog_path, {**catalog, "items": items})
    _write(league_path, snapshot)
    return snapshot, len(items)
