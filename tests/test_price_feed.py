from datetime import timedelta
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pytest

from test_league import ALDUR, T0, LeagueEngine, Response
from truediv import feed_http, price_feed, quote_age
from truediv.cost_desk import CostDesk
from truediv.price_feed import PoeNinja, refresh
from truediv.price_server import application

pytestmark = pytest.mark.usefixtures("feed_market_clock")


def test_feed_get_and_post_use_app_user_agent(monkeypatch, package_version):
    url = "https://example.com/"
    user_agents = []

    def urlopen(request, *, timeout):
        user_agents.append(request.get_header("User-agent").split()[0])
        response = io.BytesIO(b"{}")
        response.headers = {}
        response.status = 200
        return response

    monkeypatch.setattr(feed_http, "urlopen", urlopen)
    feed_http.get_bytes(url, 128)
    feed_http.post_json(url, {})
    assert user_agents == [f"TrueDiv/{package_version}"] * 2


class Market(PoeNinja):
    active = "First League"
    unavailable: set[str]
    gems = False  # gem categories only in tests that request them
    fetched = "2026-11-24T12:00:00+00:00"

    def __init__(self):
        self.unavailable = set()

    def fetch(self, route, **params):
        if route == "leagues":
            return [{"id": self.active}, {"id": "Standard"}], self.fetched
        category = params["type"]
        if category in self.unavailable:
            raise OSError("source offline")
        if category == "Currency":
            return {
                "core": {"primary": "exalted", "rates": {"divine": 0.01}},
                "items": [{"id": "exalted", "name": "Exalted Orb"}],
                "lines": [{"id": "exalted", "primaryValue": 1}],
            }, self.fetched
        if category == "UniqueAccessories":
            item = {"itemId": self.active, "name": self.active, "listingCount": 4}
            return {"lines": [
                {**item, "primaryValue": 200},
                {**item, "primaryValue": 500, "variant": "Variant", "corrupted": True},
            ]}, self.fetched
        if category == "LineageSupportGems" and self.gems:
            return {
                "core": {"primary": "exalted", "rates": {"divine": 0.01}},
                "items": [{"id": "oisins-oath", "name": "Oisín's Oath", "image": "/gen/image/x/LineageOisin.png"}],
                "lines": [{"id": "oisins-oath", "primaryValue": 300}],
            }, self.fetched
        if category == "UncutGems" and self.gems:
            return {
                "core": {"primary": "exalted", "rates": {"divine": 0.01}},
                "items": [{"id": f"uncut-skill-gem-{n}", "name": f"Uncut Skill Gem (Level {n})",
                           "image": "/gen/image/x/UncutSkillGem.png"} for n in (1, 20)],
                "lines": [{"id": "uncut-skill-gem-1", "primaryValue": 1},
                          {"id": "uncut-skill-gem-20", "primaryValue": 800}],
            }, self.fetched
        return {"items": [], "lines": []}, self.fetched


def request(app, path, *, query="", etag=None, method="GET"):
    result = []
    environ = {"REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": query}
    if etag:
        environ["HTTP_IF_NONE_MATCH"] = etag
    body = b"".join(app(environ, lambda status, headers: result.extend((status, dict(headers)))))
    return *result, body


def test_refresh_syncs_each_complete_json_before_publication(tmp_path, monkeypatch):
    sync, replace = os.fsync, os.replace
    synced_sizes = []
    published = set()

    def record_sync(fd):
        synced_sizes.append(os.fstat(fd).st_size)
        sync(fd)

    def publish(source, target):
        source, target = Path(source), Path(target)
        assert source.parent == target.parent
        assert synced_sizes == [source.stat().st_size]
        assert isinstance(json.loads(source.read_bytes()), dict)
        synced_sizes.clear()
        replace(source, target)
        published.add(target.relative_to(tmp_path).as_posix())

    monkeypatch.setattr(os, "fsync", record_sync)
    monkeypatch.setattr(os, "replace", publish)
    refresh(Market(), "Standard", tmp_path)

    assert published == {"catalog.json", "leagues.json", f"leagues/{price_feed.league_key('Standard')}.json", "prices.json"}
    assert request(application(tmp_path), "/prices.json")[0].startswith("200")


def test_fixed_league_preserves_prices_and_dates_when_category_fails(tmp_path):
    source = Market()
    assert refresh(source, "Fixed League", tmp_path).league == "Fixed League"
    assert not refresh(source, "Fixed League", tmp_path).changed
    source.unavailable.add("UniqueAccessories")
    original_time = source.fetched
    source.fetched = "2026-11-24T13:00:00+00:00"
    refresh(source, "Fixed League", tmp_path)
    current = json.loads((tmp_path / "prices.json").read_bytes())
    assert current["league"] == "Fixed League"
    assert current["fetched_at"] == source.fetched
    assert {quote["fetched_at"] for quote in current["quotes"].values() if quote["variant"]} == {original_time}


def test_refresh_publishes_finite_prices_with_nonfinite_listing_count(tmp_path, monkeypatch):
    market = Market()
    source = PoeNinja("Teste")
    app = application(tmp_path)
    query = "league=Standard"
    invalid_count = False

    def upstream(req, timeout):
        category = parse_qs(urlsplit(req.full_url).query)["type"][0]
        data, _ = market.fetch("market", type=category)
        if category == "UniqueAccessories" and invalid_count:
            data["lines"][0]["primaryValue"] = 300
            response = io.BytesIO(json.dumps(data).replace('"listingCount": 4', '"listingCount": 1e309', 1).encode())
            response.headers = {}
            return response
        return Response(data)

    monkeypatch.setattr(price_feed, "urlopen", upstream)
    monkeypatch.setattr(price_feed, "time", SimpleNamespace(sleep=lambda _seconds: None))
    refresh(source, "Standard", tmp_path)
    previous = request(app, "/prices.json", query=query)[2]

    invalid_count = True
    result = refresh(source, "Standard", tmp_path)
    status, _, published = request(app, "/prices.json", query=query)
    assert result.collected == ("Standard",) and status.startswith("200") and published != previous
    snapshot = json.loads(published)
    json.dumps(snapshot, allow_nan=False)
    uniques = [q for q in snapshot["quotes"].values() if q["item_id"].startswith("unique:")]
    assert sorted((q["value_divine"], q["listing_count"]) for q in uniques) == [(3.0, None), (5.0, 4)]


@pytest.mark.parametrize("snapshot_format", ["dated", "legacy-categories", "legacy-flat", "invalid-date"])
def test_new_unique_quotes_do_not_renew_the_exchange_rate_used_for_costs(tmp_path, monkeypatch, snapshot_format):
    clock = T0
    market = Market()
    source = PoeNinja("Teste")
    server = tmp_path / "feed"
    app = application(server)

    def upstream(req, timeout):
        category = parse_qs(urlsplit(req.full_url).query)["type"][0]
        if category == "Currency" and clock == T0 + timedelta(days=8):
            assert req.get_header("If-none-match") == '"v1"'
            raise HTTPError(req.full_url, 304, "Not Modified", {}, io.BytesIO())
        return Response(market.fetch("market", type=category)[0])

    def downstream(req, timeout):
        url = urlsplit(req.full_url)
        status, headers, body = request(app, url.path, query=url.query, etag=req.get_header("If-none-match"))
        code = int(status.split()[0])
        if code != 200:
            raise HTTPError(req.full_url, code, status, headers, io.BytesIO(body))
        if url.path == "/prices.json" and snapshot_format != "dated":
            payload = json.loads(body)
            if snapshot_format == "invalid-date" and clock == T0 + timedelta(days=8):
                payload["rate_fetched_at"] = "2026-11-27"  # no time zone
            else:
                payload.pop("rate_fetched_at", None)
            if snapshot_format == "legacy-flat":
                payload.pop("categories")
            body = json.dumps(payload).encode()
        response = io.BytesIO(body)
        response.headers = headers
        return response

    monkeypatch.setattr(price_feed, "urlopen", upstream)
    monkeypatch.setattr(price_feed, "time", SimpleNamespace(sleep=lambda _seconds: None))
    monkeypatch.setattr(feed_http, "urlopen", downstream)
    monkeypatch.setattr(quote_age, "now", lambda: clock)
    monkeypatch.setattr("test_league.NOW", T0)
    refresh(source, ALDUR, server)
    engine = LeagueEngine(tmp_path, env_league=ALDUR, listed=False)
    try:
        engine.download()
        desk = CostDesk(engine.store, engine.catalog)
        profile = {"name": "Mapa sintético", "components": [
            {"kind": "manual", "label": "Entrada", "price": 100, "unit": "ex", "quantity": 1},
            {"kind": "manual", "label": "Outro custo", "price": 0.5, "unit": "div", "quantity": 1},
        ]}
        engine.store.set_setting("active_profile", str(engine.store.save_profile(profile)))
        cost = desk.entry_cost()
        assert (cost.total, cost.unpriced) == (1.5, 0)
        clock = T0 + timedelta(days=1)
        assert desk.entry_cost().total == 1.5

        clock = T0 + timedelta(days=8)
        refresh(source, ALDUR, server)
        engine.download()
        assert engine.catalog.snapshot().fetched_at == clock.isoformat()
        cost = desk.entry_cost()
        assert (cost.total, cost.unpriced) == (0.5, 1)
        assert cost.lines[0].unpriced and cost.lines[0].label == "Entrada"
        if snapshot_format == "dated":
            assert engine.feed.cached().get("rate_fetched_at") == T0.isoformat()
        if snapshot_format != "invalid-date":
            assert engine.catalog.validity()["rate_at"] == T0.isoformat()
        for days in (30, 400):
            clock = T0 + timedelta(days=days)
            assert desk.entry_cost().unpriced == 1

        refresh(source, ALDUR, server)
        engine.download()
        assert desk.entry_cost().total == 1.5
    finally:
        engine.store.close()


def test_valuable_gems_are_priced_and_uncut_levels_are_grouped(tmp_path):
    market = Market()
    market.gems = True
    refresh(market, "auto", tmp_path)
    prices = json.loads((tmp_path / "prices.json").read_text(encoding="utf-8"))["quotes"]
    items = json.loads((tmp_path / "catalog.json").read_text(encoding="utf-8"))["items"]
    by_id = {q["item_id"]: q["value_divine"] for q in prices.values()}
    assert by_id["exchange:oisins-oath"] == pytest.approx(3.0)
    assert items["exchange:oisins-oath"]["name"] == "Oisín's Oath"  # client matches by name (accents)
    uncut = items["exchange:uncut-skill-gem-20"]
    assert (uncut["group"], uncut["level"]) == ("Uncut Skill Gem", 20)
    assert by_id["exchange:uncut-skill-gem-1"] < by_id["exchange:uncut-skill-gem-20"]
    assert "group" not in items["exchange:oisins-oath"]


def test_gem_quotes_reach_the_client_money_prices_but_not_the_cell_reader(tmp_path):
    from datetime import datetime, timedelta
    from pathlib import Path

    from truediv.catalog import DEFAULT_TYPES
    from truediv.money_reader import Art, MoneyPrices
    from truediv.price_client import PriceFeedClient

    market = Market()
    market.gems = True
    refresh(market, "auto", tmp_path)
    client = PriceFeedClient("https://feed.example.com", "First League", tmp_path / "app")  # validation only, no network
    payload = client._validate(json.loads((tmp_path / "prices.json").read_text(encoding="utf-8")))
    collected = datetime.fromisoformat(market.fetched)  # fixed clock: compared with its "today", the quote expires 7 days later
    prices = MoneyPrices(payload, now=collected + timedelta(hours=1))
    icon = Path("x.png")
    # official artwork (trade2 static) uses the poe.ninja ID with the "exchange:" prefix
    assert prices.value(Art("Oisín's Oath", True, "LineageSupportGems", icon, "exchange:oisins-oath")) == pytest.approx(3.0)
    assert prices.value(Art("Uncut Skill Gem (Level 20)", True, "UncutGems", icon, "exchange:uncut-skill-gem-20")) \
        == pytest.approx(8.0)
    late = MoneyPrices(payload, now=collected + timedelta(days=8))  # and expiration still applies
    assert late.value(Art("Oisín's Oath", True, "LineageSupportGems", icon, "exchange:oisins-oath")) == 0.0
    # the app's cell reader (poe.ninja 1x1 catalog) does not start recognizing gems
    assert not {"LineageSupportGems", "UncutGems"} & set(DEFAULT_TYPES)
