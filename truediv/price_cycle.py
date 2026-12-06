"""Engine price cycle: quote swaps outside maps and refresh on demand.

Downloads run in threads (the feed loop or manual requests). Switching quotes in
use happens only in the main loop and outside maps.
"""

import logging
from math import ceil
from queue import Empty, SimpleQueue
from threading import Thread
import time
from typing import Callable

from truediv.messages import MessageText, message_text
from truediv.community import MODE_COMMUNITY, CommunityDesk, CommunityPriceClient
from truediv.price_client import AWAITING_SNAPSHOT, FAILED, UNCHANGED, UPDATED, FeedCatalog, PolledFeed, PriceFeedClient
from truediv.quote_ranges import ExchangeFeed, QuoteRanges

_LOG = logging.getLogger(__name__)

MANUAL_GAP_SECONDS = 60
COMMAND = "refresh_prices"
AGE_SECONDS = 10.0  # How often to check whether any quote expired.
_AGE_KEYS = ("state", "valid", "expired", "unverified", "rate", "community")


def _start_thread(target: Callable[[], None]) -> None:
    Thread(target=target, name="price-refresh", daemon=True).start()


class ManualRefresh:
    """Manual feed download request, with a minimum interval between requests."""

    def __init__(self, feeds: dict[str, PolledFeed | None], clock: Callable[[], float] = time.monotonic,
                 spawn: Callable[[Callable[[], None]], None] = _start_thread) -> None:
        self.feeds = {name: feed for name, feed in feeds.items() if feed is not None}
        self.clock = clock
        self.spawn = spawn
        self.results: SimpleQueue[dict[str, str]] = SimpleQueue()
        self.running = False
        self._last: float | None = None

    def wait(self) -> int:
        """Seconds until the next manual request is allowed (0: allowed now)."""
        if self._last is None:
            return 0
        return max(0, ceil(MANUAL_GAP_SECONDS - (self.clock() - self._last)))

    def request(self) -> dict:
        if not self.feeds:
            return _message("error", message_text("engine.price.disabled"))
        if self.running:
            return _message("running", message_text("engine.price.already_downloading"))
        wait = self.wait()
        if wait:
            return {**_message("cooldown", message_text("engine.price.cooldown", wait=wait)), "wait": wait}
        self._last, self.running = self.clock(), True
        self.spawn(self._download)
        return _message("running", message_text("engine.price.downloading"))

    def _download(self) -> None:
        statuses = {name: FAILED for name in self.feeds}
        try:
            for name, feed in self.feeds.items():
                statuses[name] = feed.fetch()  # New payload goes into the feed queue. The engine performs the swap.
        except Exception:  # noqa: BLE001 - Log the unexpected error with its stack trace (F8) and mark the request as failed.
            _LOG.exception("Atualização manual das cotações falhou por erro inesperado.")
        finally:
            self.results.put(statuses)  # Without this the engine would stay "downloading" forever.

    def drain(self) -> list[dict[str, str]]:
        found = []
        while True:
            try:
                found.append(self.results.get_nowait())
            except Empty:
                return found


def _message(status: str, text: MessageText) -> dict:
    return {"type": "price_refresh", "status": status, **text.fields}


def outcome(statuses: dict[str, str], deferred: bool, has_quotes: bool) -> dict:
    """Final message for a manual request: updated, unchanged (304), or failed."""
    failed = [name for name, status in statuses.items() if status == FAILED]
    if statuses.get("ninja") == AWAITING_SNAPSHOT:
        text, status = message_text("engine.price.awaiting_snapshot"), AWAITING_SNAPSHOT
    elif UPDATED in statuses.values():
        if failed:
            feeds = ",".join(failed)
            text = (message_text("engine.price.updated_deferred_partial", feeds=feeds) if deferred
                    else message_text("engine.price.updated_partial", feeds=feeds))
        else:
            text = (message_text("engine.price.updated_deferred") if deferred
                    else message_text("engine.price.updated"))
        status = UPDATED
    elif failed:
        text = (message_text("engine.price.failed_cached") if has_quotes
                else message_text("engine.price.failed_no_cache"))
        status = FAILED
    else:
        text, status = message_text("engine.price.unchanged"), UNCHANGED
    return {**_message(status, text), "feeds": statuses, "deferred": deferred and status == UPDATED}


class PriceCycle:
    """Applies downloaded quotes (outside maps only) and handles "Refresh prices"."""

    def __init__(self, catalog: FeedCatalog, ranges: QuoteRanges, community: CommunityDesk,
                 price_feed: PriceFeedClient | None, community_client: CommunityPriceClient | None,
                 exchange: ExchangeFeed | None, log: Callable[..., None],
                 on_prices: Callable[[dict], None] = lambda prices: None, manual: ManualRefresh | None = None,
                 cache_reader: PriceFeedClient | None = None) -> None:
        self.catalog = catalog
        self.ranges = ranges
        self.community = community
        self.price_feed = price_feed
        self.community_client = community_client
        self.exchange = exchange
        self.log = log
        self.on_prices = on_prices
        self.manual = manual or ManualRefresh({"ninja": price_feed, "community": community_client})
        # Changes on each quote, range, or community price swap, and when a quote expires (history cache).
        self.version = 0
        self._aged: dict | None = None  # Last check of quote ages (`_check_age`).
        self._next_age = 0.0
        # Reads the cached snapshot for a league: the feed itself or, offline, a disk-only client.
        self.cache_reader = cache_reader or price_feed

    def tick(self, in_map: bool) -> list[dict]:
        """One main loop iteration. Returns manual request results for the overlay."""
        if self.price_feed and not in_map:
            prices = self.price_feed.take()
            # A download for another league, requested before the player switched leagues, is never applied.
            if prices is not None and prices["league"] == self.catalog.snapshot().league:
                self.use(prices)
                self.log(message_text("engine.price.railway_updated", league=prices['league']))
        if not in_map and self.community.refresh():
            self.version += 1
            self.log("Preço comunitário atualizado.", show=False)
        found = self.exchange.take() if self.exchange else None
        if found:
            self.ranges.set_exchange(*found)
            self.version += 1
        self._check_age()
        results = []
        for statuses in self.manual.drain():
            self.manual.running = False
            if not self.catalog.snapshot().league:
                results.append(_message("error", message_text("engine.price.league_required")))
                continue
            active_at = self.community.updated_at if self.community.mode == MODE_COMMUNITY else self.catalog.snapshot().fetched_at
            results.append(outcome(statuses, in_map, bool(active_at)))
        return results

    def use(self, prices: dict) -> None:
        """Activates a snapshot so the catalog, ranges, and readers use the same quotes."""
        self.catalog.apply(prices)
        self.ranges.set_feed(prices)
        self.on_prices(prices)
        self.version += 1

    def switch(self, league: str | None) -> None:
        """The player switched leagues, so nothing from the previous league remains valid. Use a cached snapshot for the new league
        if present, and start downloading immediately. Apply what arrives via `tick` outside maps."""
        if self.cache_reader:
            self.cache_reader.set_league(league)
        self.catalog.use_league(league, suspended=league is None)
        empty = {"league": league, "quotes": {}}
        self.ranges.set_feed(empty)
        self.on_prices(empty)
        cached = self.cache_reader.cached() if self.cache_reader else None
        if cached:
            self.use(cached)
        self.community.reload()
        self.version += 1
        feeds = list(self.manual.feeds.values()) if league is not None else []
        if feeds:
            self.manual.spawn(lambda: [feed.fetch() for feed in feeds])

    def _check_age(self) -> None:
        """A quote expired while the engine was open (offline). Rebuild the UI cache and log how many quotes
        expired. The value has been excluded from the sum since it expired, even before this check."""
        if time.monotonic() < self._next_age:
            return
        self._next_age = time.monotonic() + AGE_SECONDS
        found = {**self.catalog.validity(), "community": self.community.pricing.expired}
        previous, self._aged = self._aged, found
        if previous is None or any(previous[key] != found[key] for key in _AGE_KEYS):
            if previous is not None:
                self.version += 1
            if found["state"] in ("expired", "clock") and (previous is None or previous["state"] != found["state"]):
                text = (message_text("engine.price.clock_ahead") if found["state"] == "clock"
                        else message_text("engine.price.expired"))
                self.log(text)

    def request(self) -> dict:
        if not self.catalog.snapshot().league:
            return _message("error", message_text("engine.price.league_required"))
        return self.manual.request()

    def status(self) -> dict:
        """League and date of active quotes for the overlay footer and Settings.

        `loaded`: quotes for the current league are loaded (false right after a league switch, until download).
        `categories`: most recent quote per category. The overall date (`ninja_at`) is the latest of
        all of them, which could hide a stale category.
        `quotes`: counts of valid, expired, and missing quotes and when they reached that state (`FeedCatalog.validity`).
        `updates`: notice per source for first download, failure, waiting to apply, or disabled updates.
        `community_expired`: community quotes have expired and determine no prices."""
        snapshot = self.catalog.snapshot()
        ninja_at = snapshot.fetched_at or None
        community_at = self.community.updated_at
        ninja_status = _update_status(self.price_feed, snapshot.league, ninja_at)
        if (ninja_status == AWAITING_SNAPSHOT
                and self.price_feed.first_snapshot_published(snapshot.league, self.price_feed.waiting_order)):
            ninja_status = None if ninja_at else "loading"
        return {
            "quotes": self.catalog.validity(),
            "community_expired": self.community.pricing.expired,
            "league": snapshot.league,
            "loaded": bool(snapshot.fetched_at),
            "categories": self.catalog.categories,
            **({"pending_categories": list(self.catalog.pending_categories)} if self.catalog.pending_categories else {}),
            "ninja_at": ninja_at,
            "ninja_cached": _from_cache(self.price_feed),
            "community_at": community_at,
            "community_cached": _from_cache(self.community_client),
            "updates": {
                "ninja": ninja_status,
                "community": _update_status(self.community_client, snapshot.league, community_at),
            },
            "enabled": bool(self.manual.feeds),
            "refreshing": self.manual.running,
            "refresh_wait": self.manual.wait(),
        }


def _update_status(feed: PolledFeed | None, league: str, at: str | None) -> str | None:
    if feed is None:
        return "disabled"
    if not league:
        return None
    status = feed.last_status
    show_pending = not at or status == FAILED or feed.recovery_pending
    if show_pending and not feed.updates.empty():
        return "pending"
    if status in (FAILED, AWAITING_SNAPSHOT):
        return status
    if status is None and not at:
        return "loading"
    return None


def _from_cache(feed: PolledFeed | None) -> bool:
    """Without a successful download this session, the active data came from the cache."""
    return feed is None or feed.last_status in (None, FAILED, AWAITING_SNAPSHOT)
