"""Clientes de rede e catálogos que o motor monta na partida (inclui o modo sem rede, L9)."""

from pathlib import Path

from truediv import community as community_prices
from truediv.currency_exchange import CurrencyExchange
from truediv.extra_arts import ExtraArtCatalog
from truediv.price_client import DEFAULT_URL, LeagueIndexClient, PriceFeedClient
from truediv.quote_ranges import ExchangeFeed
from truediv.unique_catalog import UniqueCatalog


class Feeds:
    """Clientes de rede e catálogos do motor. Com `off`, nada sai para a rede, mas o leitor continua
    inteiro com o que já está em cache: catálogo de únicos e extras e as últimas cotações (L9)."""

    def __init__(self, feed_url: str, cache: Path):
        self.offline = feed_url == "off"
        base = DEFAULT_URL if self.offline else feed_url  # no modo sem rede, só para achar o cache em disco
        self.uniques = UniqueCatalog(base, cache)  # carrega o cache já no construtor; rede só no start()
        self.extras = ExtraArtCatalog(base, cache)
        # Ainda sem liga: o motor aponta este cliente para a que o jogador escolheu depois de abrir o banco
        # (truediv/league.py). No modo sem rede ele nunca é iniciado: só lê do disco o snapshot dessa liga.
        self.price_cache = PriceFeedClient(base, None, cache)
        self.price_feed = None if self.offline else self.price_cache
        self.leagues = LeagueIndexClient(base, cache)  # ligas para escolher; sem rede, a lista em cache
        self.community = None if self.offline else community_prices.CommunityPriceClient(feed_url, cache)
        self.exchange = None if self.offline else ExchangeFeed(CurrencyExchange(cache))
