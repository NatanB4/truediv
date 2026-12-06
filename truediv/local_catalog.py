"""Reads the catalog cached on disk (`catalog.json`), with no network access. `catalog.py` updates it."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
import json
import logging
from pathlib import Path

from . import quote_age
from .contracts import Catalog, CatalogItem, PriceSnapshot

CATALOG_FILE = "catalog.json"
# Date for entries without any quote in this league. This is a real, non-null date so an engine from before this
# rule can still open the file. Both engines treat a quote with this date as invalid.
NO_QUOTE_DATE = "1970-01-01T00:00:00+00:00"
_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class _CachedQuote:
    """Most recent cached quote for an item, expired or not. `at` None = no date to check."""

    value: float | None  # None: entry has no usable price.
    exalted: float
    at: datetime | None
    updated_at: str | None  # Date as it appears in the file.
    bounds: tuple[float, float, str] | None = None


class LocalCatalog(Catalog):
    """On-disk catalog cache, without network access.

    `get` and `items` return the value **frozen at opening**, which image recognition uses for tie-breaking.
    A quote older than `stale_after_days` days at that point (7 by the app's rule) or without a readable date counts as zero in
    Divine and Exalted for legacy sums. `tie_price` preserves the absence for tie-breaking.
    The item and its icon remain available for recognition. To check if the quote remains valid **now**,
    use `price_at`, `last_quote`, and, in the engine, `FeedCatalog.quote`. Divine is always worth 1. Older records
    use the snapshot date.

    An entry missing identity fields is skipped. An entry with only a bad price remains without a quote."""

    def __init__(self, cache_dir: str | Path, stale_after_days: float | None = None) -> None:
        directory = Path(cache_dir)
        cache = json.loads((directory / CATALOG_FILE).read_bytes())
        if not isinstance(cache, dict) or not isinstance(cache.get("items"), list):
            raise ValueError("Catálogo em cache em formato desconhecido")
        self._max_age = quote_age.MAX_QUOTE_AGE if stale_after_days is None else timedelta(days=stale_after_days)
        self._stored = _stored_snapshot(cache.get("snapshot"))
        self._at = quote_age.parse(self._stored.fetched_at)
        self._items: dict[str, CatalogItem] = {}
        self._quotes: dict[str, _CachedQuote] = {}
        self._tie_prices: dict[str, float | None] = {}
        opened = quote_age.now()
        for row in cache["items"]:
            item = _cached_identity(directory, row)
            if item is not None:
                self._quotes[item.id] = quote = _cached_quote(row, self._stored)
                value = quote.value if quote.at is not None and quote.at >= opened - self._max_age else None
                self._tie_prices[item.id] = 1.0 if item.id in quote_age.UNIT_IDS else value
                self._items[item.id] = self._frozen(item, quote, value)
        if len(self._items) < len(cache["items"]):
            _LOGGER.warning("Catálogo em cache: %s registros ilegíveis ou repetidos ficaram de fora.",
                            len(cache["items"]) - len(self._items))

    def items(self) -> list[CatalogItem]:
        return list(self._items.values())

    def get(self, item_id: str) -> CatalogItem | None:
        return self._items.get(item_id)

    def tie_price(self, item_id: str) -> float | None:
        return self._tie_prices.get(item_id)

    def snapshot(self) -> PriceSnapshot:
        """Cached quote data. `exalted_per_divine` 0.0 means the rate is expired or unreadable."""
        valid = quote_age.counts(self._at, self._moment(), self._max_age)
        return self._stored if valid else replace(self._stored, exalted_per_divine=0.0)

    def stored_snapshot(self) -> PriceSnapshot:
        """Same data as on disk, without checking its age."""
        return self._stored

    def price_at(self, item_id: str) -> str | None:
        """Cached date for the item's quote. None if it has no valid quote (unquoted)."""
        quote = self._quotes.get(item_id)
        return quote.updated_at if quote is not None and self._counts(quote) else None

    def last_quote(self, item_id: str) -> tuple[float | None, str | None]:
        """Item's (latest value, date), expired or not. Date None means no date to check."""
        quote = self._quotes.get(item_id)
        return (quote.value, quote.updated_at) if quote is not None else (None, None)

    def quote_range(self, item_id: str) -> tuple[float, float, str] | None:
        quote = self._quotes.get(item_id)
        return quote.bounds if quote is not None else None

    def _moment(self) -> datetime | None:
        """Current time. None if the cache date itself is ahead of the clock, so no age can be checked."""
        current = quote_age.now()
        return None if quote_age.ahead(self._at, current) else current

    def _counts(self, quote: _CachedQuote) -> bool:
        return quote_age.counts(quote.at, self._moment(), self._max_age)

    def _frozen(self, item: CatalogItem, quote: _CachedQuote, value: float | None) -> CatalogItem:
        exalted = quote.exalted if value is not None else 0.0
        if item.id in quote_age.UNIT_IDS:
            value, exalted = 1.0, exalted or self._stored.exalted_per_divine
        return replace(item, value_divine=0.0 if value is None else value, value_exalted=exalted)


def _stored_snapshot(data: object) -> PriceSnapshot:
    """Cache `snapshot`. A missing or unreadable field stays empty (no league, date, or rate)."""
    found = data if isinstance(data, dict) else {}
    league, fetched, source = (value if isinstance(value, str) else ""
                               for value in (found.get("league"), found.get("fetched_at"), found.get("source")))
    return PriceSnapshot(league, fetched, quote_age.rate(found.get("exalted_per_divine")), source)


def _cached_identity(directory: Path, row: object) -> CatalogItem | None:
    """Item from an entry, still without its price. None if identifying information is missing."""
    if not isinstance(row, dict):
        return None
    item_id, name, category, icon = (row.get(key) for key in ("id", "name", "category", "icon_path"))
    if not all(isinstance(value, str) and value for value in (item_id, name, category, icon)):
        return None
    return CatalogItem(item_id, name, category, directory / icon, 0.0, 0.0)


def _cached_quote(row: dict, snapshot: PriceSnapshot) -> _CachedQuote:
    value = quote_age.price(row.get("value_divine"))
    if value is None:
        return _CachedQuote(None, 0.0, None, None)
    updated_at = row.get("price_updated_at", snapshot.fetched_at)
    at = quote_age.parse(updated_at) if updated_at != NO_QUOTE_DATE else None
    exalted = row.get("value_exalted", value * snapshot.exalted_per_divine)
    usable = (isinstance(exalted, (int, float)) and not isinstance(exalted, bool)
              and 0 <= exalted <= quote_age.MAX_UNIT_DIVINE * quote_age.MAX_RATE)
    low, high = (quote_age.price(row.get(key)) for key in ("low_divine", "high_divine"))
    source = row.get("range_source")
    bounds = (low, high, source) if low is not None and high is not None and low <= value <= high and isinstance(source, str) else None
    return _CachedQuote(value, float(exalted) if usable else 0.0, at, updated_at if at is not None else None, bounds)
