"""Price bands and liquidity in the app, from the server snapshot.

The server includes ``low_divine``/``high_divine``/``range_source`` with each quote. The app
uses the band and optional liquidity from the row that supplied the reference quote.
If the server omitted the GGG Currency Exchange range, ``ExchangeFeed`` downloads it once an hour
on the player's PC and widens currency ranges here using the same rule
as the server (``price_range.widen``).
"""

import logging
from queue import Empty, SimpleQueue
from threading import Event, Thread
from typing import Callable

from .currency_exchange import CurrencyExchange
from .engine_guard import keep_running
from .feed_catalog import ItemQuote
from .feed_http import ERRORS
from .price_range import SOURCE_EXCHANGE, ExchangeRange, confidence_range, widen
from .run_check import sound_unit

_CHECK_SECONDS = 900
_LOG = logging.getLogger(__name__)


def _positive(value: object) -> float | None:
    return float(value) if sound_unit(value) and value > 0 else None


def no_range(mid: float | None) -> dict:
    return {"low": None, "mid": _positive(mid), "high": None, "range_source": None}


class QuoteRanges:
    """Ranges from active snapshot rows and from the local Currency Exchange."""

    def __init__(self) -> None:
        self.league: str | None = None
        self.server_exchange = False
        self._bands: dict[str, tuple[float, float, float, str]] = {}
        self._liquidity: dict[str, dict] = {}
        self._exchange: dict[str, ExchangeRange] = {}
        self._exchange_league: str | None = None

    def set_feed(self, payload: dict) -> None:
        bands: dict[str, tuple[float, float, float, str]] = {}
        liquidity: dict[str, dict] = {}
        for feed_key, row in payload["quotes"].items():
            if row.get("corrupted"):
                continue
            listings, volume = row.get("listing_count"), row.get("volume_divine")
            stats = {}
            if type(listings) is int and sound_unit(listings):
                stats["listing_count"] = listings
            if sound_unit(volume):
                stats["volume_divine"] = volume
            if stats:
                liquidity[feed_key] = stats
            mid, low, high = (row.get(k) for k in ("value_divine", "low_divine", "high_divine"))
            source = row.get("range_source")
            if _positive(mid) is not None and sound_unit(low) and sound_unit(high) and isinstance(source, str):
                bands[feed_key] = low, high, mid, source
        self._bands, self.league = bands, payload["league"]
        self._liquidity = liquidity
        self.server_exchange = any(source == SOURCE_EXCHANGE for _, _, _, source in bands.values())

    def set_exchange(self, league: str, ranges: dict[str, ExchangeRange]) -> None:
        self._exchange, self._exchange_league = ranges, league

    def needed(self) -> bool:
        """The app downloads Currency Exchange only if the server omitted currency ranges."""
        return self.league is not None and not self.server_exchange

    def describe(self, key: str, name: str, origin: ItemQuote) -> dict:
        """Loot fields for a quote already validated by the price book."""
        value = _positive(origin.value)
        if value is None:
            return no_range(None)
        band = self._bands.get(origin.feed_key)
        stats = self._liquidity.get(origin.feed_key, {})
        found, source = None, None
        if origin.bounds is not None:
            low, high, source = origin.bounds
            found = (low, high)
        if band is not None:
            low, high, reference, source = band
            scale = value / reference
            found = (low * scale, high * scale)
        currency = ":" not in key or key.startswith("exchange:")
        exchange = self._exchange.get(name) if self._exchange_league == self.league else None
        if currency and exchange and source != SOURCE_EXCHANGE and (found is None or found[0] <= value <= found[1]):
            low, high, source = widen(value, found or confidence_range(value), exchange)
            found = (low, high)
            if source == SOURCE_EXCHANGE and sound_unit(exchange.volume_divine):
                stats = {**stats, "volume_divine": exchange.volume_divine}
        if found is None:
            return {**no_range(value), **stats}
        return {"low": found[0], "mid": value, "high": found[1], "range_source": source, **stats}


class ExchangeFeed:
    """App thread: GGG Currency Exchange when the server has no range."""

    name = "Currency Exchange"

    def __init__(self, exchange: CurrencyExchange) -> None:
        self.exchange = exchange
        self.needed: Callable[[], bool] = lambda: False
        self.league: Callable[[], str] = lambda: ""
        self.rate: Callable[[], float] = lambda: 0.0
        self.updates: SimpleQueue[tuple[str, dict[str, ExchangeRange]]] = SimpleQueue()
        self.stop = Event()
        self._sent: str | None = None

    def poll(self) -> None:
        league = self.league()
        if league in ("", "auto") or not self.needed():
            return
        changed = self.exchange.sync()
        if changed or self._sent != league:
            ranges = self.exchange.ranges(league, self.rate())
            if ranges and self.league() == league:  # Switched during calculation. The rate used may belong to the other league.
                self.updates.put((league, ranges))
                self._sent = league

    def start(self) -> None:
        Thread(target=self._run, name=self.name, daemon=True).start()

    def _run(self) -> None:
        while not self.stop.is_set():
            keep_running(self._poll_quietly, self.name)  # Unexpected error: traceback in the log, and the thread continues (F8).
            self.stop.wait(_CHECK_SECONDS)

    def _poll_quietly(self) -> None:
        try:
            self.poll()
        except ERRORS as error:  # Never crashes the thread. Continue without the GGG range.
            _LOG.warning("Currency Exchange indisponível (%s).", type(error).__name__)

    def take(self) -> tuple[str, dict[str, ExchangeRange]] | None:
        found = None
        while True:
            try:
                found = self.updates.get_nowait()
            except Empty:
                return found
