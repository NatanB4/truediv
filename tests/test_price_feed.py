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


def test_automatic_league_switch_waits_for_valid_prices(tmp_path):
    source = Market()
    app = application(tmp_path)
    assert request(app, "/prices.json")[0].startswith("503")
    assert refresh(source, "auto", tmp_path).league == "First League"
    status, headers, original = request(app, "/prices.json")
    assert status.startswith("200")
    quotes = json.loads(original)["quotes"].values()
    assert sorted(row["value_divine"] for row in quotes) == [0.01, 2.0, 5.0]
    assert request(app, "/prices.json", etag=headers["ETag"])[0].startswith("304")
    assert request(app, "/prices.json", method="HEAD")[2] == b""

    source.active = "New League"
    source.unavailable.add("UniqueAccessories")
    with pytest.raises(ValueError, match="únicos"):
        refresh(source, "auto", tmp_path)
    assert request(app, "/prices.json")[2] == original
    assert request(app, "/prices.json", query="league=New+League")[0].startswith("404")

    source.unavailable.clear()
    updated = refresh(source, "auto", tmp_path)
    assert updated.league == "New League" and updated.previous_league == "First League"
    assert request(app, "/prices.json", query="league=First+League")[2] == original
    current = json.loads(request(app, "/prices.json")[2])
    assert current["league"] == "New League"
    assert "unique:First League" not in {quote["item_id"] for quote in current["quotes"].values()}
    catalog = json.loads(request(app, "/catalog.json")[2])
    assert {"unique:First League", "unique:New League"} <= catalog["items"].keys()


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
    monkeypatch.setattr(price_feed, "datetime", SimpleNamespace(now=lambda _tz: clock))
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


# W7/L8: two leagues live at once. The server collects both and chooses for nobody.
class Economy(PoeNinja):
    """Source with two leagues, each with its own economy (different rates and prices)."""

    listed = ("Forbidden Rites", "Runes of Aldur")
    divine_per_exalted = {"Forbidden Rites": 0.01, "Runes of Aldur": 0.002, "Standard": 0.004}
    fetched = "2026-11-27T12:00:00+00:00"

    def __init__(self):
        self.no_data: set[str] = set()  # league listed but not yet quoted (first day)
        self.offline: set[str] = set()
        self.unavailable: set[tuple[str, str]] = set()  # (league, category) that fails
        self.calls: list[tuple[str, str]] = []

    def fetch(self, route, **params):
        if route == "leagues":
            return [{"id": name, "name": name} for name in self.listed], self.fetched
        league, category = params["league"], params["type"]
        self.calls.append((league, category))
        if league in self.offline or (league, category) in self.unavailable:
            raise OSError("source offline")
        core = {"primary": "exalted", "rates": {"divine": self.divine_per_exalted[league]}}
        if league in self.no_data:
            return {"core": core, "items": [], "lines": []}, self.fetched
        if category == "Currency":
            return {"core": core, "items": [{"id": "exalted", "name": "Exalted Orb"}],
                    "lines": [{"id": "exalted", "primaryValue": 1}]}, self.fetched
        if category == "Fragments":
            return {"core": core, "items": [{"id": "fragment", "name": "Fragment"}],
                    "lines": [{"id": "fragment", "primaryValue": 10}]}, self.fetched
        if category == "UniqueAccessories":
            return {"lines": [{"itemId": "ring", "name": "Ring", "listingCount": 4, "primaryValue": 200}]}, self.fetched
        return {"items": [], "lines": []}, self.fetched


def snapshot_of(app, league):
    status, _, body = request(app, "/prices.json", query="league=" + league.replace(" ", "+"))
    return status, json.loads(body) if body else None


def value_of(snapshot, item):
    return next(quote["value_divine"] for quote in snapshot["quotes"].values() if quote["item_id"] == item)


def test_two_leagues_in_the_feed_get_one_snapshot_each_and_an_index(tmp_path):
    source, app = Economy(), application(tmp_path)
    assert request(app, "/leagues.json")[0].startswith("503")  # before first collection
    result = refresh(source, "auto", tmp_path)
    assert result.collected == ("Forbidden Rites", "Runes of Aldur") and result.failed == ()

    rites, aldur = snapshot_of(app, "Forbidden Rites")[1], snapshot_of(app, "Runes of Aldur")[1]
    assert (rites["league"], rites["exalted_per_divine"]) == ("Forbidden Rites", pytest.approx(100.0))
    assert (aldur["league"], aldur["exalted_per_divine"]) == ("Runes of Aldur", pytest.approx(500.0))
    assert (value_of(rites, "unique:ring"), value_of(aldur, "unique:ring")) == (pytest.approx(2.0), pytest.approx(0.4))

    index = json.loads(request(app, "/leagues.json")[2])
    assert [(row["id"], row["name"], row["quotes"]) for row in index["leagues"]] == [
        ("Forbidden Rites", "Forbidden Rites", 3), ("Runes of Aldur", "Runes of Aldur", 3)]
    assert all(row["fetched_at"] == source.fetched for row in index["leagues"])
    # League-less `prices.json` remains for old clients only; the new app always requests a name.
    assert json.loads(request(app, "/prices.json")[2])["league"] == "Forbidden Rites"
    assert snapshot_of(app, "Standard")[0].startswith("404")


def test_a_league_without_data_does_not_block_the_others(tmp_path):
    """First day of a new league: appears in the index without quotes, while the other league stays up to date."""
    source = Economy()
    source.no_data.add("Runes of Aldur")
    result = refresh(source, "auto", tmp_path)
    assert result.collected == ("Forbidden Rites",) and result.failed == ("Runes of Aldur",)
    index = json.loads((tmp_path / "leagues.json").read_bytes())["leagues"]
    assert [(row["id"], row["fetched_at"], row["quotes"]) for row in index] == [
        ("Forbidden Rites", source.fetched, 3), ("Runes of Aldur", None, 0)]
    # Failure in the first league neither deletes nor replaces published data; its error is raised again.
    source.no_data = {"Forbidden Rites"}
    with pytest.raises(ValueError, match="moedas"):
        refresh(source, "auto", tmp_path)
    assert json.loads((tmp_path / "prices.json").read_bytes())["league"] == "Forbidden Rites"
    assert [row["quotes"] for row in json.loads((tmp_path / "leagues.json").read_bytes())["leagues"]] == [3, 3]


def test_network_failure_stops_the_cycle_instead_of_failing_league_by_league(tmp_path):
    source = Economy()
    refresh(source, "auto", tmp_path)
    source.calls.clear()
    source.offline = set(source.listed)
    with pytest.raises(OSError):
        refresh(source, "auto", tmp_path)
    assert source.calls == [("Forbidden Rites", "Currency")]  # the second league is never attempted
    assert [row["quotes"] for row in json.loads((tmp_path / "leagues.json").read_bytes())["leagues"]] == [3, 3]


def test_configured_leagues_and_the_cap_of_the_automatic_list(tmp_path, monkeypatch):
    source = Economy()
    result = refresh(source, " Runes of Aldur , Standard,Runes of Aldur ", tmp_path)
    assert result.league == "Runes of Aldur" and result.collected == ("Runes of Aldur", "Standard")
    assert [row["id"] for row in json.loads((tmp_path / "leagues.json").read_bytes())["leagues"]] == [
        "Runes of Aldur", "Standard"]
    with pytest.raises(ValueError, match="Nenhuma liga"):
        refresh(source, " , ", tmp_path)
    monkeypatch.setattr(price_feed, "MAX_LEAGUES", 1)
    assert refresh(source, "auto", tmp_path / "capped").collected == ("Forbidden Rites",)


def test_snapshot_dates_each_category_so_a_stale_one_shows(tmp_path):
    """L8: the snapshot's overall date comes from the newest category and would hide the failed one."""
    source = Economy()
    refresh(source, "Runes of Aldur", tmp_path)
    first = source.fetched
    source.fetched = "2026-11-27T13:00:00+00:00"
    source.unavailable.add(("Runes of Aldur", "Fragments"))
    refresh(source, "Runes of Aldur", tmp_path)
    snapshot = json.loads((tmp_path / "prices.json").read_bytes())
    assert snapshot["fetched_at"] == source.fetched
    assert snapshot["categories"] == {
        "Currency": {"fetched_at": source.fetched, "quotes": 1},
        "Fragments": {"fetched_at": first, "quotes": 1},  # collection failed: keep the date of the last success
        "UniqueAccessories": {"fetched_at": source.fetched, "quotes": 1},
    }


def test_source_league_list_is_validated():
    class Source(PoeNinja):
        def __init__(self, listed):
            self.listed = listed

        def fetch(self, route, **params):
            return self.listed, "2026-11-27T12:00:00+00:00"

    assert Source([{"id": "A", "name": "Liga A"}, {"id": "A"}, {"id": " "}, "x", {"id": "B"}]).leagues() == [
        {"id": "A", "name": "Liga A"}, {"id": "B", "name": "B"}]
    for broken in ([], {"id": "A"}, [{"name": "sem id"}]):
        with pytest.raises(ValueError, match="ligas"):
            Source(broken).leagues()
