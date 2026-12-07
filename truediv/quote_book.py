"""Which quote supplied each stack's value at the time of reading (L7).

Readers return only unit value. Here it gains provenance, which is saved with the
loot (truediv/quotes.py): the feed snapshot quote that supplied it (source and date),
the cached catalog, or community pricing, along with the Exalted/Divine rate
and the range at that time. A 0 value without any quote becomes "unquoted", distinct from a quote of 0.

The book is rebuilt on every snapshot swap, in the same main loop step when readers
get new prices. Both always use the same quotes. Age is checked when stamping
(`quote_age`), and the book makes the decision. The value from the reader is
used only if its quote is still valid.
"""

from datetime import datetime
from typing import Callable

from truediv import quote_age
from truediv.carried import Official
from truediv.community import SOURCE_COMMUNITY, SOURCE_COMMUNITY_ONLY, Pricing, server_ids
from truediv.feed_catalog import NO_QUOTE, REJECTED_QUOTE_IDS, UNIT_QUOTE, FeedCatalog, ItemQuote
from truediv.money_reader import exchange_id
from truediv.quotes import SOURCE_CATALOG, SOURCE_MANUAL, SOURCE_NINJA, SOURCE_NONE, Lot, Stack, stamped, valid_price_band

_SAME = 1 + 1e-9  # Floating-point tolerance when comparing two prices.

Row = tuple[float, datetime, str, str, str]  # (value, parsed date, raw date, source, snapshot key)


def _same(first: float, second: float) -> bool:
    return first <= second * _SAME and second <= first * _SAME


class QuoteBook:
    """`names`: feed ID → name (uniques and extras). `name`: app key → item name.
    `ranges`: current low/high range (`QuoteRanges.describe`). `community_at`: community price timestamp.
    `category`: official feed catalog category by ID, including items without a current quote."""

    def __init__(self, catalog: FeedCatalog, names: Callable[[], dict[str, str]] = dict,
                 name: Callable[[str], str] = str,
                 ranges: Callable[[str, str, ItemQuote], dict] = lambda key, name, origin: {},
                 community_at: Callable[[], str | None] = lambda: None, *,
                 category: Callable[[str], str | None] = lambda _: None) -> None:
        self.catalog = catalog
        self.names = names
        self.name = name
        self.ranges = ranges
        self.community_at = community_at
        self.category = category
        self._rows: dict[str, list[Row]] = {}  # Feed ID → quotes, whether expired or not.
        self._rejected: set[str] = set()
        # App key → quotes. The list and history look them up thousands of times, and finding IDs by name scans
        # the catalog. Cache stays valid as long as the snapshot and name map are unchanged.
        self._by_key: dict[str, list[Row]] = {}
        self._by_key_names: dict[str, str] | None = None

    def attach(self, pricing: Pricing) -> None:
        """Connects the book to the pricing mode. Official value, stamp, quote, and current time come from here."""
        pricing.official, pricing.stamp, pricing.current = self.official, self.stamp, self.current
        pricing.moment = self._moment

    def set_feed(self, payload: dict) -> None:
        """Quotes from the active snapshot, matching those used by readers (excluding corrupted items and unreadable quotes)."""
        rows: dict[str, list[Row]] = {}
        for feed_key, row in payload.get("quotes", {}).items():
            item_id, value, at = row.get("item_id"), quote_age.price(row.get("value_divine")), row.get("fetched_at")
            date = quote_age.parse(at)
            if not isinstance(item_id, str) or row.get("corrupted") or value is None or date is None:
                continue
            source = SOURCE_MANUAL if row.get("source") == SOURCE_MANUAL else SOURCE_NINJA
            rows.setdefault(item_id, []).append((value, date, at, source, feed_key))
        self._rows, self._by_key_names = rows, None
        self._rejected = set(payload.get(REJECTED_QUOTE_IDS, ()))

    def _names(self) -> dict[str, str]:
        try:
            return self.names()
        except (RuntimeError, AttributeError):  # Catalog still loading in a thread.
            return {}

    def _ids(self, key: str, names: dict[str, str]) -> list[str]:
        if key in names:  # The key is already the feed ID (tablets and waystones from the extra catalog). The reader uses the lowest
            # price among rarities, which have different IDs with the same name.
            return [item_id for item_id, name in names.items() if name == names[key]]
        ids = server_ids(key, names)
        if ":" in key and not key.startswith("exchange:"):  # Currency item quoted by name on the exchange route.
            ids.append(exchange_id(key.split(":", 1)[1]))
        return ids

    def _known(self, key: str) -> list[Row]:
        """Snapshot quotes for an item, whether expired or not."""
        names = self._names()
        if names is not self._by_key_names:
            self._by_key, self._by_key_names = {}, names
        if key not in self._by_key:
            self._by_key[key] = [row for item_id in self._ids(key, names) for row in self._rows.get(item_id, ())]
        return self._by_key[key]

    def _moment(self) -> datetime | None:
        """Reference time for measuring age (None if the PC clock is unusable). Catalog without its own clock: now."""
        return getattr(self.catalog, "moment", quote_age.now)()

    def _valid(self, rows: list[Row]) -> list[Row]:
        moment = self._moment()
        return [row for row in rows if quote_age.counts(row[1], moment)]

    def _pending(self, key: str) -> bool:
        categories = getattr(self.catalog, "pending_categories", ())
        if not categories or key in quote_age.UNIT_IDS:
            return False
        item = self.catalog.get(key)
        if item is not None:
            return item.category in categories
        category = self.category(key)
        if category:
            return category in categories
        prefix = key.partition(":")[0] + ":"
        known = {found for item_id in server_ids(key, self._names())
                 if item_id.startswith(prefix) and (found := self.category(item_id))}
        return bool(known) and known.issubset(categories)

    def origin(self, key: str, unit: float) -> ItemQuote:
        """Quote that supplied the `unit` value the reader returned for item `key` (0 = no price found).

        `unit` may come from an earlier reading (the piece under a tooltip, truediv/covered_read.py) and hold a price
        from another time. Currency price always comes from the catalog. The price of a unique or extra valuable never exceeds its
        lowest current quote (the one the reader would use) and cannot come from an expired quote even if it was the original one
        (`Official.own`, which only a carried piece has). The reader only prices from a valid quote for the item or
        another candidate with the same art. Matching one of the item's expired quotes proves nothing."""
        if self._pending(key):
            return NO_QUOTE
        known = self.catalog.quote(key)
        if known is not None:  # App catalog currency: the catalog knows where the current value came from.
            return known
        if key in quote_age.UNIT_IDS:  # Divine read from the official catalog (absent from the app catalog) is still worth 1 div.
            return UNIT_QUOTE
        if getattr(self.catalog, "suspended", False):
            return NO_QUOTE
        rows = self._known(key)
        if not rows:
            if self._rejected and self._rejected.intersection(self._ids(key, self._names())):
                return NO_QUOTE
            return ItemQuote(float(unit), SOURCE_NINJA) if unit > 0 and self._moment() is not None else NO_QUOTE
        valid = self._valid(rows)
        if not valid:
            return NO_QUOTE  # Only an expired quote exists. The reader's value predates it.
        value, _, at, source, feed_key = min(valid, key=lambda row: abs(row[0] - unit))
        if unit <= 0 < value:
            return NO_QUOTE  # The snapshot has a quote, but the reader did not use it for this item.
        floor, _, floor_at, floor_source, floor_key = min(valid, key=lambda row: row[0])
        matches = any(_same(unit, row[0]) for row in valid)
        if not matches and self._rejected and self._rejected.intersection(self._ids(key, self._names())):
            return NO_QUOTE  # The previous value may be from the discarded variant.
        gone = not matches and any(_same(unit, row[0]) for row in rows)
        if (gone and getattr(unit, "own", False)) or unit > floor * _SAME:
            return ItemQuote(floor, floor_source, floor_at, floor_key)
        return ItemQuote(float(unit), source, at, feed_key if _same(unit, value) else None)

    def official(self, key: str, unit: float) -> Official:
        """Official value still valid for sums, based on what the reader returned. 0 = unquoted."""
        value = self.origin(key, unit).value or 0.0
        own = getattr(unit, "own", False) or any(_same(value, row[0]) for row in self._valid(self._known(key)))
        return Official(value, own)

    def current(self, key: str) -> float | None:
        """Current quote for an item (the lowest, as in readers). None if it has no quote."""
        if self._pending(key):
            return None
        known = self.catalog.quote(key)
        if known is not None:
            return known.value
        if key in quote_age.UNIT_IDS:
            return 1.0
        return min((row[0] for row in self._valid(self._known(key))), default=None)

    def _market_details(self, key: str, origin: ItemQuote) -> dict:
        found = self.ranges(key, self.name(key), origin) if origin.value else {}
        details = {field: found[field] for field in ("listing_count", "volume_divine") if found.get(field) is not None}
        if valid_price_band(found.get("low"), found.get("high")):
            details.update(low=found["low"], high=found["high"], range_source=found.get("range_source"))
        return details

    def effective_quote(self, key: str, pricing: Pricing) -> Lot | None:
        """Use the same source, Divine price and certainty as a fresh reading under the current pricing mode."""
        official = self.current(key)
        value, source = pricing.choose(key, official or 0.0)
        if official is None and source != SOURCE_COMMUNITY_ONLY:
            return None
        lot = self.stamp(key, 1, official or 0.0, value, source).lots[0]
        return lot if lot.unit is not None else None

    def stamp(self, key: str, quantity: int, ninja: float, value: float, source: str) -> Stack:
        """Stack with provenance for the value used. `ninja`: what the reader returned. `value` and `source`: what
        the pricing mode selected (`community.Pricing.choose`)."""
        origin = self.origin(key, ninja)
        rate = self.catalog.snapshot().exalted_per_divine or None
        if key in quote_age.UNIT_IDS:
            return stamped(quantity, 1.0, origin.source, origin.quoted_at, rate)
        if origin.value is None and self._pending(key):
            return stamped(quantity, None, SOURCE_NONE, None, rate)
        details = self._market_details(key, origin)
        market_quote = origin.source in (SOURCE_CATALOG, SOURCE_NINJA) or source in (SOURCE_COMMUNITY, SOURCE_COMMUNITY_ONLY)
        range_unknown = True if market_quote and "low" not in details else None
        if source in (SOURCE_COMMUNITY, SOURCE_COMMUNITY_ONLY):
            return stamped(quantity, value, source, self.community_at(), rate, ninja=origin.value,
                           range_unknown=range_unknown, **details)
        if origin.value is None:
            return stamped(quantity, None, SOURCE_NONE, None, rate)
        return stamped(quantity, origin.value, origin.source, origin.quoted_at, rate,
                       range_unknown=range_unknown, **details)
