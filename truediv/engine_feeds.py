"""Network clients and catalogs initialized by the engine at startup (including offline mode, L9)."""

from pathlib import Path

from truediv import community as community_prices
from truediv.currency_exchange import CurrencyExchange
from truediv.extra_arts import ExtraArtCatalog
from truediv.price_client import DEFAULT_URL, LeagueIndexClient, PriceFeedClient
from truediv.quote_ranges import ExchangeFeed
from truediv.unique_catalog import UniqueCatalog


class Feeds:
    """Engine network clients and catalogs. With `off`, nothing goes out to the network, but the reader still works
    fully with what is already cached: the unique and extra-item catalog and the most recent quotes (L9)."""

    def __init__(self, feed_url: str, cache: Path):
        self.offline = feed_url == "off"
        base = DEFAULT_URL if self.offline else feed_url  # Offline, use this only to locate the disk cache.
        self.uniques = UniqueCatalog(base, cache)  # Loads the cache in the constructor. Network access starts only in start().
        self.extras = ExtraArtCatalog(base, cache)
        # No league yet. The engine points this client at the player's chosen league after opening the database
        # (truediv/league.py). Offline, the client never starts and only reads that league's snapshot from disk.
        self.price_cache = PriceFeedClient(base, None, cache)
        self.price_feed = None if self.offline else self.price_cache
        self.leagues = LeagueIndexClient(base, cache)  # Leagues to choose from, using the cached list offline.
        self.community = None if self.offline else community_prices.CommunityPriceClient(feed_url, cache)
        self.exchange = None if self.offline else ExchangeFeed(CurrencyExchange(cache))
