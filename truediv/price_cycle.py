"""Ciclo de preços do motor: troca das cotações fora do mapa e atualização sob demanda.

Os downloads correm em threads (o laço dos feeds ou o pedido manual); a troca dos
preços em uso acontece só no laço principal e só fora do mapa.
"""

import logging
from math import ceil
from queue import Empty, SimpleQueue
from threading import Thread
import time
from typing import Callable

from truediv.messages import MessageText, message_text
from truediv.community import MODE_COMMUNITY, CommunityDesk, CommunityPriceClient
from truediv.price_client import FAILED, UNCHANGED, UPDATED, FeedCatalog, PolledFeed, PriceFeedClient
from truediv.quote_ranges import ExchangeFeed, QuoteRanges

_LOG = logging.getLogger(__name__)

MANUAL_GAP_SECONDS = 60
COMMAND = "refresh_prices"
AGE_SECONDS = 10.0  # de quanto em quanto tempo se confere se alguma cotação venceu
_AGE_KEYS = ("state", "valid", "expired", "unverified", "rate", "community")


def _start_thread(target: Callable[[], None]) -> None:
    Thread(target=target, name="price-refresh", daemon=True).start()


class ManualRefresh:
    """Pedido manual de download dos feeds, com intervalo mínimo entre pedidos."""

    def __init__(self, feeds: dict[str, PolledFeed | None], clock: Callable[[], float] = time.monotonic,
                 spawn: Callable[[Callable[[], None]], None] = _start_thread) -> None:
        self.feeds = {name: feed for name, feed in feeds.items() if feed is not None}
        self.clock = clock
        self.spawn = spawn
        self.results: SimpleQueue[dict[str, str]] = SimpleQueue()
        self.running = False
        self._last: float | None = None

    def wait(self) -> int:
        """Segundos até o próximo pedido manual valer (0: já pode)."""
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
                statuses[name] = feed.fetch()  # payload novo vai para a fila do feed; a troca fica com o motor
        except Exception:  # noqa: BLE001 - não previsto (F8): pilha no log; o pedido termina como falha
            _LOG.exception("Atualização manual das cotações falhou por erro inesperado.")
        finally:
            self.results.put(statuses)  # sem isto o motor ficaria "baixando" para sempre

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
    """Mensagem final de um pedido manual: atualizado, sem mudança (304) ou falhou."""
    failed = [name for name, status in statuses.items() if status == FAILED]
    if UPDATED in statuses.values():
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
    """Aplica as cotações baixadas (só fora do mapa) e atende o "Atualizar preços"."""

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
        # Muda a cada troca de cotação, faixa ou preço comunitário, e quando uma cotação vence (cache do histórico).
        self.version = 0
        self._aged: dict | None = None  # última conferência da idade das cotações (`_check_age`)
        self._next_age = 0.0
        # Quem lê o snapshot em cache de uma liga: o próprio feed ou, no modo sem rede, um cliente só de disco.
        self.cache_reader = cache_reader or price_feed

    def tick(self, in_map: bool) -> list[dict]:
        """Uma volta do laço principal; devolve os resultados de pedidos manuais para o overlay."""
        if self.price_feed and not in_map:
            prices = self.price_feed.take()
            # Download de outra liga (pedido antes de o jogador trocar): nunca entra.
            if prices is not None and prices["league"] == self.price_feed.league:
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
            active_at = self.community.updated_at if self.community.mode == MODE_COMMUNITY else self.catalog.snapshot().fetched_at
            results.append(outcome(statuses, in_map, bool(active_at)))
        return results

    def use(self, prices: dict) -> None:
        """Põe um snapshot em uso: catálogo, faixas e leitores passam a olhar para as mesmas cotações."""
        self.catalog.apply(prices)
        self.ranges.set_feed(prices)
        self.on_prices(prices)
        self.version += 1

    def switch(self, league: str) -> None:
        """O jogador trocou de liga: nada da anterior fica valendo. Entra o snapshot em cache da nova,
        se houver, e o download começa já (o que chegar entra pelo `tick`, fora do mapa)."""
        if self.cache_reader:
            self.cache_reader.set_league(league)
        self.catalog.use_league(league)
        empty = {"league": league, "quotes": {}}
        self.ranges.set_feed(empty)
        self.on_prices(empty)
        cached = self.cache_reader.cached() if self.cache_reader else None
        if cached:
            self.use(cached)
        self.community.reload()
        self.version += 1
        feeds = list(self.manual.feeds.values())
        if feeds:
            self.manual.spawn(lambda: [feed.fetch() for feed in feeds])

    def _check_age(self) -> None:
        """Cotação que venceu com o motor aberto (sem rede): o que está em cache na tela é refeito, e o log diz
        quantas venceram. O valor já não entra na soma desde que venceu, antes desta conferência."""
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
        """Liga e data das cotações em uso, para o rodapé/Configurações do overlay.

        `loaded`: há cotações da liga em uso carregadas (falso logo depois de trocar de liga, até baixar).
        `categories`: a cotação mais nova de cada categoria; a data geral (`ninja_at`) é a da mais nova de
        todas e esconderia uma categoria que ficou velha.
        `quotes`: quantas cotações valem, venceram ou faltam, e desde quando (`FeedCatalog.validity`).
        `updates`: aviso por fonte para o primeiro download, falha, espera por aplicação ou atualização desligada.
        `community_expired`: as cotações comunitárias venceram e não decidem preço nenhum."""
        snapshot = self.catalog.snapshot()
        ninja_at = snapshot.fetched_at or None
        community_at = self.community.updated_at
        return {
            "quotes": self.catalog.validity(),
            "community_expired": self.community.pricing.expired,
            "league": snapshot.league,
            "loaded": bool(snapshot.fetched_at),
            "categories": self.catalog.categories,
            "ninja_at": ninja_at,
            "ninja_cached": _from_cache(self.price_feed),
            "community_at": community_at,
            "community_cached": _from_cache(self.community_client),
            "updates": {
                "ninja": _update_status(self.price_feed, snapshot.league, ninja_at),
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
    if status == FAILED:
        return FAILED
    if status is None and not at:
        return "loading"
    return None


def _from_cache(feed: PolledFeed | None) -> bool:
    """Sem download bem-sucedido nesta sessão, o que está em uso veio do cache."""
    return feed is None or feed.last_status in (None, FAILED)
