from datetime import UTC, datetime, timedelta
import io
import json
from pathlib import Path
from urllib.error import HTTPError, URLError

from truediv import feed_http
from truediv.community import CommunityDesk, CommunityPriceClient
from truediv.contracts import CatalogItem, PriceSnapshot
from truediv.price_client import FeedCatalog, PriceFeedClient
from truediv.price_cycle import MANUAL_GAP_SECONDS, ManualRefresh, PriceCycle
from truediv.store import RunStore

URL = "https://feed.example.com"
LEAGUE = "Runes of Aldur"
CACHED = (datetime.now(UTC) - timedelta(days=2)).isoformat()  # data do catálogo em cache


class Local:
    def __init__(self, fetched_at=CACHED):
        self.fetched_at = fetched_at

    def snapshot(self):
        return PriceSnapshot(LEAGUE, self.fetched_at, 500.0, "poe.ninja")

    def items(self):
        return [CatalogItem("chaos", "Chaos Orb", "Currency", Path("c.png"), 0.13, 70.0)]


class Response(io.BytesIO):
    def __init__(self, body: bytes, etag: str):
        super().__init__(body)
        self.headers = {"ETag": etag}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def payload():
    now = datetime.now(UTC).isoformat()
    return {"schema_version": 1, "league": LEAGUE, "source": "poe.ninja", "fetched_at": now,
            "exalted_per_divine": 400.0,
            "quotes": {"a": {"item_id": "exchange:chaos", "value_divine": 0.07, "fetched_at": now}}}


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class Feed:
    def __init__(self, status):
        self.status = status
        self.calls = 0

    def fetch(self):
        self.calls += 1
        return self.status


class Ranges:
    def __init__(self):
        self.feeds = []

    def set_feed(self, prices):
        self.feeds.append(prices)

    def set_exchange(self, *_):
        pass


def inline(target):
    target()


def community_body():
    return {"league": LEAGUE, "updated_at": datetime.now(UTC).isoformat(), "items": {}}


def cycle(tmp_path, monkeypatch, answer, *, ninja_at=CACHED):
    """PriceCycle com os dois feeds reais; `answer(url)` responde no lugar da rede."""
    monkeypatch.setattr(feed_http, "urlopen", lambda request, timeout: answer(request))
    catalog = FeedCatalog(Local(ninja_at))
    feed = PriceFeedClient(URL, LEAGUE, tmp_path)
    client = CommunityPriceClient(URL, tmp_path, lambda: LEAGUE)
    store = RunStore(tmp_path / "t.db")
    desk = CommunityDesk(store, client, lambda: LEAGUE)
    logs = []
    manual = ManualRefresh({"ninja": feed, "community": client}, Clock(), inline)
    prices = PriceCycle(catalog, Ranges(), desk, feed, client, None, lambda text, **_: logs.append(text),
                        manual=manual)
    return prices, catalog, store


def test_manual_refresh_respects_the_minimum_gap():
    clock, feed = Clock(), Feed("updated")
    manual = ManualRefresh({"ninja": feed, "community": None}, clock, inline)
    assert manual.request()["status"] == "running"
    manual.drain()
    manual.running = False
    clock.now += 10
    refused = manual.request()
    assert refused["status"] == "cooldown" and refused["wait"] == MANUAL_GAP_SECONDS - 10
    assert manual.wait() == MANUAL_GAP_SECONDS - 10 and feed.calls == 1
    clock.now += MANUAL_GAP_SECONDS - 10
    assert manual.request()["status"] == "running" and feed.calls == 2


def test_running_request_is_not_repeated_and_disabled_without_feeds():
    manual = ManualRefresh({"ninja": Feed("updated")}, Clock(), lambda target: None)  # thread ainda rodando
    manual.request()
    assert manual.request()["message"] == "As cotações já estão sendo baixadas."
    assert ManualRefresh({"ninja": None}, Clock(), inline).request()["status"] == "error"


def test_download_inside_the_map_waits_to_swap_prices(tmp_path, monkeypatch):
    def answer(request):
        body = community_body() if "/community/" in request.full_url else payload()
        return Response(json.dumps(body).encode(), '"v1"')

    prices, catalog, store = cycle(tmp_path, monkeypatch, answer)
    assert prices.request()["status"] == "running"
    [result] = prices.tick(in_map=True)
    assert result["status"] == "updated" and result["deferred"] is True
    assert "sair do mapa" in result["message"]
    assert catalog.get("chaos").value_divine == 0.13  # dentro do mapa: preço antigo
    assert prices.status()["community_at"] is None
    assert prices.status()["updates"]["ninja"] is None  # atualização de rotina com cotação em uso
    assert prices.tick(in_map=False) == []
    assert catalog.get("chaos").value_divine == 0.07  # fora do mapa: troca
    status = prices.status()
    assert status["league"] == LEAGUE and status["community_at"] and not status["ninja_cached"]
    assert status["refresh_wait"] == MANUAL_GAP_SECONDS and not status["refreshing"]
    store.close()


def test_not_modified_reports_no_change(tmp_path, monkeypatch):
    def answer(request):
        raise HTTPError(request.full_url, 304, "Not Modified", {}, io.BytesIO())

    prices, catalog, store = cycle(tmp_path, monkeypatch, answer)
    prices.request()
    [result] = prices.tick(in_map=False)
    assert result["status"] == "unchanged" and result["feeds"] == {"ninja": "unchanged", "community": "unchanged"}
    assert result["deferred"] is False and not prices.status()["ninja_cached"]
    store.close()


def test_failure_keeps_the_cache_and_says_so(tmp_path, monkeypatch):
    def answer(request):
        raise URLError("sem rede")

    prices, catalog, store = cycle(tmp_path, monkeypatch, answer)
    prices.request()
    [result] = prices.tick(in_map=False)
    assert result["status"] == "failed" and "cache" in result["message"]
    assert catalog.get("chaos").value_divine == 0.13
    status = prices.status()
    assert status["ninja_cached"] and status["community_cached"]
    store.close()


def test_manual_failure_without_saved_prices_reports_that_the_cache_is_empty(tmp_path, monkeypatch):
    def answer(_request):
        raise URLError("sem rede")

    prices, _catalog, store = cycle(tmp_path, monkeypatch, answer)
    try:
        prices.switch("Liga de teste")
        assert prices.status()["ninja_at"] is None
        prices.request()
        [result] = prices.tick(in_map=False)
        assert result["status"] == "failed"
        assert result["message"] == "Não foi possível atualizar. Sem cotações salvas."
    finally:
        store.close()


def test_first_automatic_download_reports_loading_until_a_result_arrives(tmp_path, monkeypatch):
    def answer(_request):
        raise URLError("sem rede")

    prices, _, store = cycle(tmp_path, monkeypatch, answer, ninja_at="")
    try:
        assert prices.status()["updates"]["ninja"] == "loading"
        prices.price_feed.fetch()
        assert prices.status()["updates"]["ninja"] == "failed"
    finally:
        store.close()


def test_manual_failure_uses_only_the_selected_source_for_the_cache_message(tmp_path, monkeypatch):
    online = True
    community = {**community_body(), "items": {"exchange:chaos": {"community_divine": 0.1, "votes": 5}}}

    def answer(_request):
        if not online:
            raise URLError("sem rede")
        return Response(json.dumps(community).encode(), '"v1"')

    prices, _, store = cycle(tmp_path, monkeypatch, answer, ninja_at="")
    try:
        prices.community_client.fetch()
        prices.tick(in_map=False)
        assert prices.status()["community_at"] == community["updated_at"]
        assert prices.status()["ninja_at"] is None

        online = False
        prices.request()
        [result] = prices.tick(in_map=False)
        assert result["message"] == "Não foi possível atualizar. Sem cotações salvas."

        prices.community.handle("price_source", {"value": "community"})
        prices.manual.clock.now += MANUAL_GAP_SECONDS
        prices.request()
        [result] = prices.tick(in_map=False)
        assert result["message"] == "Não foi possível atualizar. Seguindo com os preços do cache."
    finally:
        store.close()


def test_automatic_retry_keeps_prices_until_the_new_snapshot_is_applied(tmp_path, monkeypatch):
    def answer(request):
        if not online:
            raise URLError("sem rede")
        if request.get_header("If-none-match") == '"v2"':
            raise HTTPError(request.full_url, 304, "Not Modified", {}, io.BytesIO())
        return Response(json.dumps(new_prices).encode(), '"v2"')

    online, new_prices = False, payload()
    prices, catalog, store = cycle(tmp_path, monkeypatch, answer)
    try:
        assert prices.status()["updates"]["ninja"] is None
        prices.price_feed.fetch()
        prices.tick(in_map=False)
        failed = prices.status()
        assert failed["updates"]["ninja"] == "failed"
        assert failed["ninja_at"] == CACHED and catalog.get("chaos").value_divine == 0.13

        online = True
        prices.price_feed.fetch()
        prices.tick(in_map=True)
        pending = prices.status()
        assert pending["updates"]["ninja"] == "pending"
        assert pending["ninja_at"] == CACHED and catalog.get("chaos").value_divine == 0.13

        prices.price_feed.fetch()
        prices.tick(in_map=True)
        assert prices.status()["updates"]["ninja"] == "pending"  # 304 durante o mapa; o download ainda está na fila

        online = False
        prices.price_feed.fetch()
        prices.tick(in_map=True)
        assert prices.status()["updates"]["ninja"] == "pending"  # a falha seguinte não apaga a fila

        prices.tick(in_map=False)
        updated = prices.status()
        assert updated["updates"]["ninja"] == "failed"  # só resta a falha de atualização mais recente
        assert updated["ninja_at"] == new_prices["fetched_at"] and catalog.get("chaos").value_divine == 0.07

        online = True
        prices.price_feed.fetch()
        assert prices.status()["updates"]["ninja"] is None  # 304 confirma a cotação que já entrou
    finally:
        store.close()


def test_partial_failure_still_updates_and_names_the_failed_feed(tmp_path, monkeypatch):
    def answer(request):
        if "/community/" in request.full_url:
            raise HTTPError(request.full_url, 500, "x", {}, io.BytesIO())
        return Response(json.dumps(payload()).encode(), '"v1"')

    prices, catalog, store = cycle(tmp_path, monkeypatch, answer)
    prices.request()
    [result] = prices.tick(in_map=False)
    assert result["status"] == "updated" and "comunitário" in result["message"]
    assert catalog.get("chaos").value_divine == 0.07
    store.close()
