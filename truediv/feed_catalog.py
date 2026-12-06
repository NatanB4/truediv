"""Currency catalog with current league prices: values for sums, values for tie-breaking, and the number of
expired quotes. `quote_age.py` defines which quotes remain valid."""

from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import datetime

from . import quote_age
from .catalog import LocalCatalog
from .contracts import CatalogItem, PriceSnapshot
from .quotes import SOURCE_CATALOG, SOURCE_MANUAL, SOURCE_NINJA, SOURCE_NONE

OF_THE_CATALOG = object()  # Default `FeedCatalog` league: the cached catalog's league (tools and tests).
REJECTED_QUOTE_IDS = "rejected_quote_ids"  # Local metadata persisted with the filtered snapshot.


@dataclass(frozen=True)
class ItemQuote:
    """Provenance of the value currently used for a currency catalog item."""

    value: float | None  # None = no quote, distinct from a quote of 0.
    source: str  # quotes.SOURCE_*
    quoted_at: str | None = None
    feed_key: str | None = field(default=None, compare=False)  # Key of the snapshot row that supplied the value.
    bounds: tuple[float, float, str] | None = None


NO_QUOTE = ItemQuote(None, SOURCE_NONE)
UNIT_QUOTE = ItemQuote(1.0, SOURCE_MANUAL)  # Divine without a valid quote: the unit has a fixed price with no date.


def category_dates(payload: dict) -> list[dict]:
    """Snapshot `categories` → UI rows: newest quote for each category.
    Snapshots predating this field (old server or cache) have an empty list, so only the overall date applies."""
    found = payload.get("categories")
    rows = []
    for category, entry in found.items() if isinstance(found, dict) else ():
        fetched, quotes = (entry.get("fetched_at"), entry.get("quotes")) if isinstance(entry, dict) else (None, None)
        if quote_age.parse(fetched) is None:
            continue
        if isinstance(category, str) and isinstance(quotes, int) and not isinstance(quotes, bool):
            rows.append({"category": category, "fetched_at": fetched, "quotes": quotes})
    return sorted(rows, key=lambda row: row["category"])


def _rate_date(payload: dict, snapshot_at: datetime | None) -> datetime | None:
    if snapshot_at is None:
        return None
    if "rate_fetched_at" in payload:
        at = quote_age.parse(payload["rate_fetched_at"])
        return at if at is not None and at <= snapshot_at else None
    # Old feed: the rate came from Currency. Before categories, the oldest quote
    # bounds the date of the rate conservatively, even if another category was refreshed.
    categories = payload.get("categories")
    currency = categories.get("Currency") if isinstance(categories, dict) else None
    at = quote_age.parse(currency.get("fetched_at")) if isinstance(currency, dict) else None
    if at is None:
        at = min((at for row in payload["quotes"].values()
                  if (at := quote_age.parse(row.get("fetched_at"))) is not None), default=None)
    return min(at, snapshot_at) if at is not None else None


@dataclass(frozen=True)
class _Known:
    """A stored quote, expired or not: the value, its source, and the parsed date."""

    quote: ItemQuote
    at: datetime | None


class FeedCatalog:
    """Currency catalog with prices for the current league.

    The league is always the player's choice (or the league in use pending confirmation, with None meaning none yet).
    Prices from another league are never reused.

    Two kinds of values:
    - `quote()` returns the **value for sums**, checked at time of use. Offline, a quote can expire while the engine is open.
      The provenance book, costs, and UI use this value.
    - `get()` and `items()` return the value **frozen** at catalog open, league switch, or snapshot arrival, used
      by image reading for tie-breaking. It does not change with the clock and is never added to sums."""

    def __init__(self, local: LocalCatalog, league: object = OF_THE_CATALOG, *, suspended: bool = False) -> None:
        self._local: PriceSnapshot = getattr(local, "stored_snapshot", local.snapshot)()  # As stored on disk.
        self._local_at = quote_age.parse(self._local.fetched_at)
        self._base = {item.id: item for item in local.items()}  # With the value frozen at opening.
        tie = getattr(local, "tie_price", None)
        self._base_tie = {item.id: tie(item.id) if tie else item.value_divine for item in self._base.values()}
        last = getattr(local, "last_quote", None)
        bounds = getattr(local, "quote_range", lambda _: None)
        self._cached: dict[str, _Known] = {}  # The cached catalog's most recent quote.
        for item in self._base.values():
            at = self._local.fetched_at if item.value_divine else None
            value, at = last(item.id) if last else (item.value_divine, at)
            self._cached[item.id] = _Known(ItemQuote(value, SOURCE_CATALOG, at, bounds=bounds(item.id)), quote_age.parse(at))
        self._complete_leagues = {self._local.league} if league is OF_THE_CATALOG else set()
        self.use_league(self._local.league if league is OF_THE_CATALOG else league, suspended=suspended)

    def use_league(self, league: str | None, *, suspended: bool = False) -> None:
        """Activates `league` without its feed snapshot yet. Use only the cached catalog if it belongs to that
        league. Without a league (None), no quote exists except for the Divine, the unit of account."""
        self.suspended = suspended  # Reject reader values without provenance after a league was retired.
        self._same_league = bool(league) and league == self._local.league
        self._snapshot = self._local if self._same_league else PriceSnapshot(league or "", "", 0.0, "")
        self._feed_at: datetime | None = None  # Timestamp of the active feed snapshot. None if absent.
        self._feed_rate_at: datetime | None = None
        self._feed: dict[str, _Known] = {}
        self._rejected: set[str] = set()
        self._others: dict[str, datetime] = {}  # Outside the currency catalog (uniques, tablets), use the latest date.
        self.categories: list[dict] = []  # Quote dates by category in the active snapshot.
        self.pending_categories: tuple[str, ...] = ()
        self._freeze({}, self._same_league or not league, self._local.exalted_per_divine)

    def _freeze(self, fresh: dict[str, float], from_cache: bool, rate: float) -> None:
        """Value the reader uses until the next switch, from the snapshot or, if unavailable, the cached catalog. With
        no league selected, cached values apply only to tie-breaking. None of their prices go into sums (`quote`)."""
        self._items: dict[str, CatalogItem] = {}
        self._tie_prices: dict[str, float] = {}
        for item in self._base.values():
            cached = self._base_tie[item.id] if from_cache and self._can_use_local(item.id) else None
            value = fresh.get(item.id, cached)
            if item.id in quote_age.UNIT_IDS:
                value = 1.0
            if value is not None:
                self._tie_prices[item.id] = value
            unit = 0.0 if value is None else value
            self._items[item.id] = replace(item, value_divine=unit, value_exalted=unit * rate)

    @property
    def launch_pricing(self) -> bool:
        league = self._snapshot.league
        return bool(league and (self.pending_categories or league not in self._complete_leagues))

    def apply(self, payload: dict) -> None:
        feed: dict[str, _Known] = {}
        others: dict[str, datetime] = {}
        self.pending_categories = tuple(payload.get("pending_categories", ()))
        for feed_key, row in payload["quotes"].items():
            key, value, at = row["item_id"], quote_age.price(row["value_divine"]), quote_age.parse(row["fetched_at"])
            if value is None or at is None or row.get("corrupted"):
                continue
            item_id = key.removeprefix("exchange:")
            item = self._base.get(item_id) if item_id != key else None
            if item is None:
                others[key] = max(at, others.get(key, at))
            elif item.category not in self.pending_categories and (item_id not in feed or at >= feed[item_id].at):
                source = SOURCE_MANUAL if row.get("source") == SOURCE_MANUAL else SOURCE_NINJA
                feed[item_id] = _Known(ItemQuote(value, source, row["fetched_at"], feed_key), at)
        self._same_league = payload["league"] == self._local.league
        if payload.get("status", "ok") == "ok":
            self._complete_leagues.add(payload["league"])
        self._feed, self._others, self._feed_at = feed, others, quote_age.parse(payload["fetched_at"])
        self._feed_rate_at = _rate_date(payload, self._feed_at)
        self._rejected = {key.removeprefix("exchange:") for key in payload.get(REJECTED_QUOTE_IDS, ())
                          if key.startswith("exchange:")}
        self._snapshot = PriceSnapshot(payload["league"], payload["fetched_at"],
                                       quote_age.rate(payload["exalted_per_divine"]), payload["source"])
        self.categories = category_dates(payload)
        cutoff = quote_age.now() - quote_age.MAX_QUOTE_AGE
        fresh = {item_id: known.quote.value for item_id, known in feed.items() if known.at >= cutoff}
        self._freeze(fresh, self._same_league, self._snapshot.exalted_per_divine)

    # Age.
    def moment(self) -> datetime | None:
        """Time to use for measuring quote age: now, or the snapshot timestamp if it is ahead of the clock by
        at most `FUTURE_SLACK`. Beyond that, the PC clock is behind and cannot measure anything: None."""
        current = quote_age.now()
        if self._feed_at is None:
            return current
        return None if quote_age.ahead(self._feed_at, current) else max(current, self._feed_at)

    def _cache_moment(self, moment: datetime | None) -> datetime | None:
        """Like `moment`, for the cached catalog. If its date is ahead of the clock, its item dates
        are inconclusive as well (None)."""
        return None if quote_age.ahead(self._local_at, moment) else moment

    def _sources(self, item_id: str, moment: datetime | None) -> list[tuple[_Known, datetime | None]]:
        """Stored quotes for an item in order of priority (feed, cached catalog), with the time
        used to measure each quote's age."""
        found = [(self._feed[item_id], moment)] if item_id in self._feed else []
        if self._same_league and self._can_use_local(item_id):
            found.append((self._cached[item_id], self._cache_moment(moment)))
        return found

    def _can_use_local(self, item_id: str) -> bool:
        return item_id not in self._rejected and self._base[item_id].category not in self.pending_categories

    def _quote(self, item_id: str, moment: datetime | None) -> ItemQuote:
        found = next((known.quote for known, at in self._sources(item_id, moment)
                      if quote_age.counts(known.at, at)), NO_QUOTE)
        if item_id in quote_age.UNIT_IDS:  # 1 Divine = 1 div, with or without a quote.
            return UNIT_QUOTE if found.value is None else replace(found, value=1.0)
        return found

    def quote(self, item_id: str) -> ItemQuote | None:
        """Provenance of the value in use now. None if the item is outside the currency catalog."""
        return self._quote(item_id, self.moment()) if item_id in self._base else None

    def _rated(self) -> tuple[float, str | None]:
        """(valid exalted per Divine rate or 0.0, its date). An expired rate cannot be used for conversion."""
        moment = self.moment()
        rated_at = self._feed_rate_at.isoformat() if self._feed_rate_at is not None else None
        if quote_age.counts(self._feed_rate_at, moment):
            return self._snapshot.exalted_per_divine, rated_at
        if self._same_league and quote_age.counts(self._local_at, self._cache_moment(moment)):
            return quote_age.rate(self._local.exalted_per_divine), self._local.fetched_at
        return 0.0, rated_at if self._feed_at is not None else self._snapshot.fetched_at or None

    # Values used by the engine and readers.
    def snapshot(self) -> PriceSnapshot:
        """League and date of active quotes. `exalted_per_divine` 0.0 means there is no valid rate."""
        return replace(self._snapshot, exalted_per_divine=self._rated()[0])

    def items(self) -> list[CatalogItem]:
        return list(self._items.values())

    def get(self, item_id: str) -> CatalogItem | None:
        return self._items.get(item_id)

    def tie_price(self, item_id: str) -> float | None:
        return self._tie_prices.get(item_id)

    # Values included in the state.
    def _age(self, dates: list[tuple[datetime, datetime | None]]) -> str:
        """Item status from quote timestamps, each with its own reference time."""
        if any(quote_age.counts(at, moment) for at, moment in dates):
            return "valid"
        if not dates:
            return "missing"
        return "unverified" if all(quote_age.ahead(at, moment) for at, moment in dates) else "expired"

    def validity(self) -> dict:
        """`state.prices.quotes`: counts of valid, expired, and missing quotes and when they reached that state.

        Counts currencies in the catalog (except the Divine, the unit of account) and the rest of the snapshot (uniques, tablets,
        gems). `state`: `ok`, `partial` (only some are valid), `expired` (none are still valid), `missing` (there have
        never been any), `clock` (PC clock is behind the quotes), or `no_league`. `unverified`: quotes ahead
        of the clock. `expired_since`: when the first currently expired quote expired."""
        moment = self.moment()
        rows = [[(known.at, at) for known, at in self._sources(item_id, moment) if known.at is not None]
                for item_id in self._base if item_id not in quote_age.UNIT_IDS]
        rows += [[(at, moment)] for at in self._others.values()]
        counts, newest, since = Counter(), None, None
        for dates in rows:
            kind = self._age(dates)
            counts[kind] += 1
            latest = max((at for at, _ in dates), default=None)
            if latest is not None:
                newest = latest if newest is None else max(newest, latest)
            if kind == "expired":
                since = latest if since is None else min(since, latest)
        rate, rated_at = self._rated()
        return {
            "state": self._state(counts, rate), "total": len(rows), "valid": counts["valid"],
            "expired": counts["expired"], "missing": counts["missing"], "unverified": counts["unverified"],
            "expired_since": (since + quote_age.MAX_QUOTE_AGE).isoformat() if since else None,
            "newest_at": newest.isoformat() if newest else None,
            "max_age_days": quote_age.MAX_QUOTE_AGE.days,
            "rate": "ok" if rate else "expired" if quote_age.rate(self._snapshot.exalted_per_divine) else "missing",
            "rate_at": rated_at,
        }

    def _state(self, counts: Counter, rate: float) -> str:
        if not self._snapshot.league:
            return "no_league"
        if self.moment() is None or (counts["unverified"] and not counts["valid"]):
            return "clock"
        if counts["valid"]:
            return "ok" if rate and counts["valid"] == counts.total() else "partial"
        return "expired" if counts["expired"] else "missing"
