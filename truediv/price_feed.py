"""Collects and publishes the JSON used by the TrueDiv client."""

from datetime import datetime
from dataclasses import dataclass
from hashlib import sha256
from http.client import HTTPException
import json
import logging
from pathlib import Path
import time
from typing import Callable
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

from . import quote_age
from .atomic_file import write_atomic as _atomic_write
from .price_leagues import DEFAULT_GRACE_SECONDS, retained_rows
from .price_market import EXCHANGE_ROUTE, Category, category_plan, exchange_rates, market_rows
from .price_range import SOURCE_EXCHANGE, ExchangeRange, widen
from .run_check import sound_unit

_ROOT = "https://poe.ninja/poe2/api/economy"
_ERRORS = (OSError, HTTPException, ValueError, KeyError, TypeError, OverflowError, RecursionError)
# Leagues per collection in `auto` mode: each costs ~23 calls to the source once per cycle.
MAX_LEAGUES = 8
_LOG = logging.getLogger(__name__)


def league_key(league: str) -> str:
    return sha256(league.encode()).hexdigest()


def valid_league(league: object) -> bool:
    return (isinstance(league, str) and 0 < len(league) <= 100
            and league == league.strip() and league.isprintable() and league != "auto")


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


class _NoProbeRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class PoeNinja:
    def __init__(self, user_agent: str) -> None:
        self.user_agent = user_agent
        self.responses: dict[str, tuple[str | None, object, str]] = {}

    def fetch(self, route: str, *, retry: bool = True, **params) -> tuple[object, str]:
        url = f"{_ROOT}/{route}"
        if params:
            url += "?" + urlencode(params)
        previous = self.responses.get(url)
        headers = {"User-Agent": self.user_agent, "Accept": "application/json"}
        if previous and previous[0]:
            headers["If-None-Match"] = previous[0]
        request = Request(url, headers=headers)
        open_request = urlopen if retry else build_opener(_NoProbeRedirect()).open
        for delay in ((0.5, 1.0, None) if retry else (None,)):
            time.sleep(0.15)
            try:
                with open_request(request, timeout=10) as response:
                    data = json.load(response)
                    fetched = quote_age.now().isoformat()
                    self.responses[url] = (response.headers.get("ETag"), data, fetched)
                    return data, fetched
            except HTTPError as error:
                error.close()
                if error.code == 304 and previous:
                    return previous[1], previous[2]
                if delay is None or not 500 <= error.code < 600:
                    raise
            except (OSError, HTTPException):
                if delay is None:
                    raise
            time.sleep(delay)
        raise AssertionError("HTTP retry loop exhausted")

    def leagues(self, *, probe: bool = False) -> list[dict]:
        """Source-ordered leagues with an optional explicit market readiness hint."""
        listed, _ = self.fetch("leagues", retry=False) if probe else self.fetch("leagues")
        found: dict[str, dict] = {}
        for row in listed if isinstance(listed, list) else []:
            league = row.get("id") if isinstance(row, dict) else None
            if valid_league(league) and league not in found:
                name = row.get("name")
                found[league] = {"id": league, "name": name if isinstance(name, str) and name.strip() else league}
                if row.get("hasData") is True:
                    found[league]["has_data"] = True
        if not found:
            raise ValueError("A fonte não informou as ligas atuais")
        return list(found.values())


def targets(source: PoeNinja, selection: str, listed: list[dict] | None = None) -> list[dict]:
    """Leagues to collect: `auto` = all leagues listed by the source, otherwise the supplied comma-separated names."""
    if selection.strip() == "auto":
        if listed is None:
            listed = source.leagues()
        if not listed:
            raise ValueError("A fonte não informou as ligas atuais")
        if len(listed) > MAX_LEAGUES:
            _LOG.warning("A fonte lista %s ligas; coletando as %s primeiras", len(listed), MAX_LEAGUES)
        return listed[:MAX_LEAGUES]
    names = dict.fromkeys(name.strip() for name in selection.split(",") if name.strip())
    if not names or not all(map(valid_league, names)):
        raise ValueError("Nenhuma liga configurada")
    return [{"id": name, "name": name} for name in names]


def _ggg_ranges(league: str, rate: float,
                exchange: Callable[[str, float], dict[str, ExchangeRange]] | None) -> dict[str, ExchangeRange]:
    if exchange is None:
        return {}
    try:
        return exchange(league, rate)
    except _ERRORS as error:
        _LOG.warning("Faixa da Currency Exchange indisponível (%s)", type(error).__name__)
        return {}


def _widen_currencies(quotes: dict, items: dict, ranges: dict[str, ExchangeRange]) -> None:
    for price in quotes.values():
        item = items.get(price["item_id"])
        found = ranges.get(item["name"]) if item and price["item_id"].startswith("exchange:") else None
        if found and "low_divine" in price:
            confidence = (price["low_divine"], price["high_divine"])
            low, high, source = widen(price["value_divine"], confidence, found)
            if source == SOURCE_EXCHANGE:
                price.update(low_divine=low, high_divine=high, range_source=source)
                price.pop("volume_divine", None)
                if sound_unit(found.volume_divine):
                    price["volume_divine"] = found.volume_divine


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
    retry_error: Exception | None = None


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


def _usable_market_quote(quote: dict, at: datetime) -> bool:
    return (quote["item_id"] not in quote_age.UNIT_IDS and quote.get("source") != "manual"
            and bool(quote_age.price(quote["value_divine"])) and quote_age.counts(quote_age.parse(quote["fetched_at"]), at))


def _network_down(error: Exception) -> bool:
    """Network or source-wide failure (rather than a league-specific one). The other leagues would hit the same error."""
    if isinstance(error, HTTPError):
        return rate_limited(error) or 500 <= error.code < 600
    return isinstance(error, (OSError, HTTPException))


def rate_limited(error: Exception | None) -> bool:
    return isinstance(error, HTTPError) and error.code == 429


class WaitingForData(ValueError):
    """The source answered, but this economy has no publishable market quotes yet."""


def refresh(source: PoeNinja, selection: str, directory: Path, extras: list[dict] = (),
            money_arts: Callable[[str], list[dict]] | None = None,
            exchange: Callable[[str, float], dict[str, ExchangeRange]] | None = None, *,
            extra_categories: str = "", listed: list[dict] | None = None,
            grace_seconds: int = DEFAULT_GRACE_SECONDS) -> RefreshResult:
    """Collects each requested league and publishes one snapshot per league and the `leagues.json` index.

    The server does not choose anyone's league. The app requests its own by name
    (`/prices.json?league=`) and shows the index list for the player to choose from.
    Leagueless `prices.json` (first in the list) remains only for older clients.
    Keep collecting other leagues unless the source is unreachable. Reraise the primary league's
    error at the end while preserving published prices.

    `selection`: `auto` (all leagues listed by the source) or comma-separated names.
    `extras`: extra catalog entries (see extra_catalog.py). They supply art and dimensions
    missing from poe.ninja and never override an entry from it.
    `money_arts(liga)`: official currency catalog (trade_static.TradeStatic), published
    under "money_arts". An empty result keeps the previous section.
    `exchange(liga, exalted_por_divine)`: GGG Currency Exchange range by name
    (currency_exchange.CurrencyExchange). Widens currency ranges without changing the mean.
    `extra_categories`: comma-separated route/category pairs, added to the built-in categories.
    """
    categories = category_plan(extra_categories)
    auto = selection.strip() == "auto"
    if auto and listed is None:
        listed = source.leagues()
    leagues = targets(source, selection, listed)
    retained = (retained_rows(_read(directory / "leagues.json", {}), listed, leagues, quote_age.now(), grace_seconds)
                if auto else [])
    snapshots: dict[str, tuple[dict, int]] = {}
    errors: dict[str, Exception] = {}
    retry_error = None
    waiting: set[str] = set()
    pending = [kind.name for kind in categories]

    def publish_index():
        _write_index(directory, leagues, waiting, pending, retained)

    for league in leagues:
        try:
            snapshot, item_count, market_error = _refresh_league(
                source, league["id"], directory, extras, exchange, categories, publish_index,
            )
            snapshots[league["id"]] = snapshot, item_count
            retry_error = retry_error or market_error
        except _ERRORS as error:
            errors[league["id"]] = error
            _LOG.warning("Liga %s sem coleta neste ciclo (%s)", league["id"], type(error).__name__)
            if rate_limited(error):
                publish_index()
                raise
            if isinstance(error, WaitingForData):
                waiting.add(league["id"])
            else:
                retry_error = retry_error or error
            if _network_down(error):
                break  # Missing leagues keep the previous snapshot.
    publish_index()
    primary = leagues[0]["id"]
    if primary in errors:
        error = errors[primary]
        if isinstance(error, WaitingForData) and retry_error is not None:
            raise retry_error
        raise error
    snapshot, item_count = snapshots[primary]
    catalog_path = directory / "catalog.json"
    arts = money_arts(primary) if money_arts else []
    if arts:
        _write(catalog_path, {**_read(catalog_path, {"schema_version": 1, "items": {}}), "money_arts": arts})
    current_path = directory / "prices.json"
    previous_league = _read(current_path, {}).get("league")
    changed = False
    if snapshot["status"] == "ok":
        # The unnamed route keeps the wire format and league of the last complete snapshot.
        legacy = {key: value for key, value in snapshot.items() if key != "status"}
        legacy["quotes"] = {key: {field: value for field, value in row.items() if field != "volume_divine"}
                            for key, row in snapshot["quotes"].items()}
        changed = _write(current_path, legacy)
    return RefreshResult(primary, previous_league, len(snapshot["quotes"]), item_count, snapshot["fetched_at"],
                         changed, tuple(snapshots), tuple(errors), retry_error)


def _write_index(directory: Path, leagues: list[dict], waiting: set[str], pending: list[str], retained: list[dict]) -> None:
    """`leagues.json`: requested leagues in source order, with the date and size of each snapshot
    (null `fetched_at` means listed but not quoted yet)."""
    rows = []
    for league in leagues:
        league_id = league["id"]
        snapshot = _read(directory / "leagues" / f"{league_key(league_id)}.json", {})
        row = {"id": league_id, "name": league["name"], "fetched_at": snapshot.get("fetched_at"),
               "quotes": len(snapshot.get("quotes") or {})}
        if snapshot.get("status") in {"ok", "partial"}:
            row["status"] = snapshot["status"]
        elif not row["quotes"] and league_id in waiting:
            row.update(status="waiting_for_data", pending_categories=pending)
        rows.append(row)
    _write(directory / "leagues.json", {"schema_version": 1, "source": "poe.ninja", "leagues": rows + retained})


def _refresh_league(source: PoeNinja, league: str, directory: Path, extras: list[dict],
                    exchange: Callable[[str, float], dict[str, ExchangeRange]] | None,
                    categories: tuple[Category, ...],
                    publish_index: Callable[[], None]) -> tuple[dict, int, Exception | None]:
    """Collects a league and saves its snapshot and the catalog. Returns the snapshot and the catalog's item count."""
    leagues = directory / "leagues"
    leagues.mkdir(parents=True, exist_ok=True)
    league_path = leagues / f"{league_key(league)}.json"
    old = _read(league_path, {"quotes": {}, "fetched_at": None})
    catalog_path = directory / "catalog.json"
    catalog = _read(catalog_path, {"schema_version": 1, "items": {}})

    quotes = dict(old["quotes"])
    items = dict(catalog["items"])
    now = quote_age.now()
    known = _category_dates({key: row for key, row in quotes.items() if _usable_market_quote(row, now)}, items)
    pending = dict.fromkeys(kind.name for kind in categories if kind.name not in known)
    empty_categories = []
    newest = old["fetched_at"]
    rates = rate_fetched_at = ranges = None
    errors: dict[str, Exception] = {}
    collected = False
    source_answered = False
    for category in categories:
        try:
            data, fetched = source.fetch(category.route, league=league, type=category.name)
            source_answered = True
            if not isinstance(data, dict) or data.get("league", league) != league:
                raise ValueError("Invalid market overview")
            is_currency = category.name == "Currency"
            is_exchange = category.route == EXCHANGE_ROUTE
            found = exchange_rates(data) if is_exchange else None
            conversion = found if is_exchange else rates
            factor = conversion[0] if conversion else None
            new_items, new_quotes, all_priced_items_invalid = market_rows(data, category, factor, fetched)
        except _ERRORS as error:
            if rate_limited(error):
                raise  # Respect the source's cooldown before sending another request.
            _LOG.warning("Categoria %s indisponível (%s)", category.name, type(error).__name__)
            errors[category.name] = error
            continue
        if found and rates is None:
            rates, rate_fetched_at = found, fetched
        items.update(new_items)
        if all_priced_items_invalid:
            pending[category.name] = None
            continue
        quotes.update(new_quotes)
        if not any(_usable_market_quote(row, now) for row in new_quotes.values()):
            if not is_currency:
                empty_categories.append(category)
            continue
        pending.pop(category.name, None)
        newest = max(newest, fetched) if newest else fetched
        # When usable currencies are already published, expose only the finished refresh.
        if not collected and "Currency" not in known:
            ranges = _ggg_ranges(league, rates[1], exchange)
            _widen_currencies(quotes, items, ranges)
            _write(catalog_path, {**catalog, "items": items})
            _write(league_path, _snapshot(league, newest, rates[1], rate_fetched_at, quotes, items, pending))
            publish_index()
        collected = True

    if not collected:
        if items != catalog["items"]:
            _write(catalog_path, {**catalog, "items": items})
        if errors:
            first_category, error = next(iter(errors.items()))
            if not source_answered and _network_down(error):
                raise error
            if first_category == "Currency" and _network_down(error):
                raise ValueError("Taxa Exalted/Divine indisponível nesta liga") from error
            raise ValueError("A coleta não pôde confirmar as cotações desta liga") from error
        raise WaitingForData("A liga ainda não tem cotações de moedas ou itens válidas")
    # The legacy feed already accepted empty optional categories once at least one unique was priced.
    has_uniques = any(row["item_id"].startswith("unique:") and _usable_market_quote(row, now)
                      for row in quotes.values())
    for category in empty_categories:
        if category.prefix != "unique" or has_uniques:
            pending.pop(category.name, None)
    _add_extras(items, quotes, extras, newest)
    if ranges is None:
        ranges = _ggg_ranges(league, rates[1], exchange)
    _widen_currencies(quotes, items, ranges)
    snapshot = _snapshot(league, newest, rates[1], rate_fetched_at, quotes, items, pending)
    _write(catalog_path, {**catalog, "items": items})
    _write(league_path, snapshot)
    return snapshot, len(items), next((error for error in errors.values() if _network_down(error)), None)


def _add_extras(items: dict, quotes: dict, extras: list[dict], newest: str) -> None:
    ninja_names = {item["name"] for item in items.values() if item.get("source") not in {"repoe", "manual"}}
    for key in [k for k, item in items.items() if item.get("source") == "repoe" and item["name"] in ninja_names]:
        del items[key]  # poe.ninja now has this unique. Drop the RePoE copy.
    for entry in extras:
        if entry["id"] not in items and entry["name"] not in ninja_names:  # poe.ninja takes precedence.
            items[entry["id"]] = entry
        manual = quote_age.price(entry.get("price_divine"))
        quote_key = json.dumps([entry["id"], None, False], ensure_ascii=False)
        if manual is not None and not any(q["item_id"] == entry["id"] for q in quotes.values()):
            quotes[quote_key] = {"item_id": entry["id"], "variant": None, "corrupted": False,
                                 "value_divine": manual, "listing_count": None,
                                 "fetched_at": newest, "source": "manual"}


def _snapshot(league: str, newest: str, rate: float, rate_at: str, quotes: dict, items: dict, pending: dict) -> dict:
    return {
        "schema_version": 1, "league": league, "source": "poe.ninja",
        "fetched_at": newest, "exalted_per_divine": rate, "quotes": quotes,
        "rate_fetched_at": rate_at, "categories": _category_dates(quotes, items),
        **({"status": "partial", "pending_categories": list(pending)} if pending else {"status": "ok"}),
    }
