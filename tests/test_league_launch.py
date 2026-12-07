"""Offline acceptance tests for the league rollover and fallback prices."""

import io
import json
import socket
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

from test_league import ALDUR, NOW, RITES, URL, LeagueEngine, Response, seed_legacy_cache, serve, snapshot, write_catalog
from truediv import catalog, engine as engine_module, feed_http, quote_age
from truediv.community import CommunityQuote, MODE_COMMUNITY
from truediv.confidence import map_confidence
from truediv.cost_desk import CostDesk
from truediv.feed_catalog import FeedCatalog
from truediv.price_client import LeagueIndexClient, PriceFeedClient, save_feed
from truediv.quote_book import QuoteBook
from truediv.quote_ranges import QuoteRanges
from truediv.quotes import Stack, attach, describe, dump_pairs, dump_quotes


@pytest.fixture(autouse=True)
def offline(tmp_path, monkeypatch):
    for key in ("APPDATA", "LOCALAPPDATA", "ProgramData", "ALLUSERSPROFILE", "USERPROFILE"):
        monkeypatch.setenv(key, str(tmp_path / key))

    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected network access")

    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)


def test_removed_league_suspends_new_maps_and_keeps_closed_maps(tmp_path, monkeypatch):
    server = serve(monkeypatch)
    engine = LeagueEngine(tmp_path)

    def transport(req, timeout):
        if req.full_url.endswith("/leagues.json") or ALDUR.replace(" ", "+") not in req.full_url:
            return server(req, timeout)
        prices = snapshot(ALDUR)
        prices["quotes"]["b"] = {**prices["quotes"]["a"], "item_id": "exchange:junk", "value_divine": 0.5}
        return Response(prices)

    monkeypatch.setattr(feed_http, "urlopen", transport)
    engine.send(cmd="league_set", league=ALDUR)
    engine.prices.tick(False)
    before, after = {"chaos": 1, "junk": 2}, {"chaos": 11, "junk": 5}
    engine.play(1, before, after)
    engine.tracker.close_session(engine.clock)
    engine._persist()
    [closed] = engine.send(cmd="history", range="all", session=engine.session_id)[0]["runs"]
    assert closed["league"] == ALDUR and closed["confidence"]["level"] == "approx"
    assert {row["reason"] for row in closed["loot"]} == {"range_unknown"}
    assert closed["loot_divine"] == pytest.approx(2.2)

    def outage(req, timeout):
        if req.full_url.endswith("/leagues.json"):
            raise TimeoutError()
        return transport(req, timeout)

    monkeypatch.setattr(feed_http, "urlopen", outage)
    engine.index.fetch()
    engine._league_tick()
    assert engine.league.tag() == (ALDUR, True)
    monkeypatch.setattr(feed_http, "urlopen", transport)

    for leagues, expected in [([], "empty"), ([RITES], "ok")]:
        server.leagues = leagues
        engine.index.fetch()
        engine._league_tick()
        assert engine._league_state()["list"] == expected
    engine.feed.updates.put(snapshot(ALDUR))  # A download from before retirement reached the queue late.
    engine.prices.tick(False)
    assert engine.league.tag() == (None, False)
    assert engine.prices.status()["quotes"]["state"] == "no_league"
    engine.play(2, before, after)
    engine.tracker.close_session(engine.clock)
    engine._persist()
    pending, old = engine.send(cmd="history", range="all", session=engine.session_id)[0]["runs"]
    assert old["league"] == closed["league"] and old["loot"] == closed["loot"]
    assert old["confidence"] == closed["confidence"]
    assert pending["league"] is None and pending["confidence"]["level"] == "unknown"
    assert {item["id"]: item["unit"] for item in pending["loot"]} == {"chaos": None, "junk": None}

    server.leagues = [ALDUR, RITES]
    engine.index.fetch()
    engine._league_tick()
    assert engine.league.tag() == (None, False)
    engine.store.close()
    engine = LeagueEngine(tmp_path)
    assert engine.league.tag() == (None, False)
    engine.send(cmd="league_set", league=RITES)
    engine.prices.tick(False)
    assert engine.league.tag() == (RITES, True)
    assert engine.catalog.quote("chaos").value == 0.2
    assert engine.rows("league, league_confirmed") == [(ALDUR, 1), (None, 0)]


def test_local_book_keeps_market_range_and_marks_unverified_prices(tmp_path, monkeypatch):
    cache = write_catalog(tmp_path)
    overview = {
        "core": {"primary": "divine", "rates": {"exalted": 100}},
        "items": [{"id": key, "name": key, "category": "Currency"} for key in ("chaos", "junk")],
        "lines": [
            {"id": "chaos", "primaryValue": 0.2, "volumePrimaryValue": 0.01, "sparkline": {"data": [100, -50]}},
            {"id": "junk", "primaryValue": 0.6},
        ],
    }
    monkeypatch.setattr(catalog, "_fetch_overview", lambda *_: overview)
    monkeypatch.setattr(catalog, "_cache_icon", lambda *_: True)
    catalog.update_catalog(ALDUR, cache, types=("Currency",))
    book = QuoteBook(FeedCatalog(catalog.LocalCatalog(cache), ALDUR), ranges=QuoteRanges().describe)
    loot = {key: book.stamp(key, 2, unit, unit, "ninja") for key, unit in
            {"chaos": 0.2, "junk": 0.6, "unique:fallback": 0.4, "exchange:divine": 1}.items()}
    restored = attach(json.loads(dump_pairs(loot)), dump_quotes(loot))
    assert map_confidence(restored)["level"] == "approx"
    prices = {key: describe(stack) for key, stack in restored.items()}
    assert (prices["chaos"]["low"], prices["chaos"]["high"]) == pytest.approx((0.05, 0.35))
    assert prices["chaos"]["reason"] == "wide_range"
    assert prices["junk"]["reason"] == prices["unique:fallback"]["reason"] == "range_unknown"
    assert prices["exchange:divine"]["unit"] == 1 and prices["exchange:divine"]["reason"] is None

    payload = snapshot(ALDUR)
    book.catalog.apply({**payload, "status": "partial", "pending_categories": ["UniqueAccessories"]})
    known = {"chaos": book.stamp("chaos", 2, 0.07, 0.07, "ninja"), "junk": book.stamp("junk", 2, 0.6, 0.6, "ninja")}
    assert {key: describe(stack)["reason"] for key, stack in known.items()} == dict.fromkeys(known, "range_unknown")

    book.catalog.apply({**payload, "status": "ok"})
    for key, unit in {"junk": 0.6, "unique:fallback": 0.4}.items():
        assert describe(book.stamp(key, 2, unit, unit, "ninja"))["reason"] == "range_unknown"


@pytest.mark.parametrize(("mode", "listed_at", "expected"), [
    ("404", None, "failed"),
    ("404", NOW.isoformat(), "failed"),
    ("500", None, "failed"),
    ("timeout", None, "failed"),
    ("empty body", None, "failed"),
    ("empty quotes", None, "failed"),
])
def test_manual_refresh_distinguishes_missing_snapshot(tmp_path, monkeypatch, mode, listed_at, expected):
    def transport(req, timeout):
        if req.full_url.endswith("/leagues.json"):
            return Response({"schema_version": 1, "leagues": [{"id": RITES, "fetched_at": listed_at}]})
        if mode == "timeout":
            raise TimeoutError("synthetic transport failure")
        if mode.isdigit():
            raise HTTPError(req.full_url, int(mode), "synthetic HTTP failure", {}, io.BytesIO())
        if mode == "empty body":
            response = io.BytesIO()
            response.headers = {}
            return response
        return Response({**snapshot(RITES), "quotes": {}})

    monkeypatch.setattr(feed_http, "urlopen", transport)
    engine = LeagueEngine(tmp_path)
    engine.send(cmd="league_set", league=RITES)
    engine.prices.request()
    [result] = engine.prices.tick(False)
    code = "awaiting_snapshot" if expected == "awaiting_snapshot" else "failed_no_cache"
    assert (result["status"], result["code"]) == (expected, f"engine.price.{code}")
    assert engine.prices.status()["updates"]["ninja"] == expected
    assert "synthetic" not in result["message"]
    assert engine.catalog.quote("chaos").value is None


def test_retired_economy_keeps_consumed_quantities_without_its_quotes(tmp_path, monkeypatch):
    server = serve(monkeypatch)

    def transport(req, timeout):
        if "/prices.json?league=Runes+of+Aldur" in req.full_url:
            prices = snapshot(ALDUR)
            prices["quotes"]["b"] = {**prices["quotes"]["a"], "item_id": "exchange:junk", "value_divine": 0.5}
            return Response(prices)
        return server(req, timeout)

    monkeypatch.setattr(feed_http, "urlopen", transport)
    engine = LeagueEngine(tmp_path)
    engine.send(cmd="league_set", league=ALDUR)
    engine.prices.tick(False)
    engine.play(1, {"chaos": 10, "junk": 9}, {"chaos": 12, "junk": 10})
    engine.read(chaos=9, junk=8)
    server.leagues = [RITES]
    engine.index.fetch()
    engine._league_tick()
    engine.enter(2)
    run = engine.tracker.current
    assert run.league is None
    assert {key: stack.quantity for key, stack in run.consumed.items()} == {"chaos": 3, "junk": 2}
    CostDesk(engine.store, engine.catalog).handle(
        "run_cost", {"started_at": run.started_at.isoformat(), "seed": run.seed, "source": "suggestion"}, engine.tracker,
    )
    assert {line.item_id: line.unpriced for line in run.cost.lines} == {"chaos": True, "junk": True}
    assert run.cost_divine == 0


def test_new_session_stores_no_league_until_the_player_chooses(tmp_path, monkeypatch):
    server = serve(monkeypatch)
    engine = LeagueEngine(tmp_path)
    engine.send(cmd="league_set", league=ALDUR)
    first = engine.session_id
    server.leagues = [RITES]
    engine.index.fetch()
    engine._league_tick()
    engine.send(cmd="session_new")
    assert engine.session_id != first
    assert engine.store.db.execute("SELECT league FROM sessions ORDER BY id").fetchall() == [(ALDUR,), (None,)]
    engine.send(cmd="league_set", league=RITES)
    assert engine.store.db.execute("SELECT league FROM sessions ORDER BY id").fetchall() == [(ALDUR,), (RITES,)]


@pytest.mark.parametrize("legacy", [False, True])
def test_saved_complete_snapshot_keeps_unranged_market_quotes_uncertain(tmp_path, monkeypatch, legacy):
    serve(monkeypatch)
    engine = LeagueEngine(tmp_path)
    if legacy:
        seed_legacy_cache(tmp_path / "cache", ALDUR)
        engine.store.close()
        engine = LeagueEngine(tmp_path, listed=False)
    else:
        engine.feed.set_league(ALDUR)
        prices = snapshot(ALDUR)
        prices["quotes"]["b"] = {**prices["quotes"]["a"], "item_id": "exchange:junk", "value_divine": 0.5}
        save_feed(engine.feed.path, prices, None)

    def outage(*_args, **_kwargs):
        raise TimeoutError()

    monkeypatch.setattr(feed_http, "urlopen", outage)
    engine.send(cmd="league_set", league=ALDUR)
    engine.prices.tick(False)
    keys = ("chaos", "exchange:divine") if legacy else ("chaos", "junk", "exchange:divine")
    loot = {key: engine.book.stamp(key, 2, 0.0, 0.0, "ninja") for key in keys}
    assert describe(loot["chaos"])["unit"] == 0.07 and describe(loot["exchange:divine"])["unit"] == 1.0
    if not legacy:
        assert describe(loot["junk"])["unit"] == 0.5
    assert {key: describe(stack)["reason"] for key, stack in loot.items()} == {
        key: None if key == "exchange:divine" else "range_unknown" for key in keys
    }
    assert map_confidence(loot)["level"] == "approx"


CONTRACT = Path(__file__).with_name("fixtures") / "price_contract"


def test_waiting_response_overrides_older_index_publication(tmp_path, monkeypatch):
    waiting = json.loads((CONTRACT / "waiting_for_data.json").read_bytes())["body"]
    league = waiting["league"]
    listed_at = NOW.isoformat()
    # Reproduce simultaneous readings from a coarse host clock without relying on machine speed.
    monkeypatch.setattr("truediv.price_client.monotonic_ns", lambda: 1, raising=False)

    def transport(req, timeout):
        if req.full_url.endswith("/leagues.json"):
            return Response({"schema_version": 1, "leagues": [{"id": league, "fetched_at": listed_at}]})
        return Response(waiting)

    monkeypatch.setattr(feed_http, "urlopen", transport)
    cache = write_catalog(tmp_path / "cache")
    LeagueIndexClient(URL, cache).fetch()
    engine = LeagueEngine(tmp_path, env_league=league, listed=False)
    assert engine._league_state()["list"] == "cached"
    engine.index.fetch()  # An older network response waits in the main loop's queue.
    assert engine.feed.fetch() == "awaiting_snapshot"
    assert engine.prices.status()["updates"]["ninja"] == "awaiting_snapshot"
    engine._league_tick()
    assert engine.prices.status()["updates"]["ninja"] == "awaiting_snapshot"

    def slow_index_save(path, payload, etag):
        assert path == engine.index.path
        assert engine.feed.fetch() == "awaiting_snapshot"
        save_feed(path, payload, etag)

    with monkeypatch.context() as patch:
        patch.setattr("truediv.price_client.save_feed", slow_index_save)
        engine.index.fetch()
    engine._league_tick()
    assert engine.prices.status()["updates"]["ninja"] == "awaiting_snapshot"
    listed_at = None
    engine.index.fetch()
    engine._league_tick()
    assert engine.prices.status()["updates"]["ninja"] == "awaiting_snapshot"
    listed_at = NOW.isoformat()
    engine.index.fetch()
    engine._league_tick()
    assert engine.prices.status()["updates"]["ninja"] == "loading"
    engine.feed.fetch()  # A subsequent waiting response starts a new wait.
    assert engine.prices.status()["updates"]["ninja"] == "awaiting_snapshot"


def _launch_engine(tmp_path, monkeypatch, league, metadata):
    cache = write_catalog(tmp_path / "cache")
    log_path = tmp_path / "Client.txt"
    log_path.touch()
    unique_items = {key: SimpleNamespace(id=key, name=name, category=category)
                    for key, (name, category) in metadata.items()}
    feed = PriceFeedClient(URL, None, cache)
    monkeypatch.setattr(engine_module, "route_logging", lambda put: None)
    engine = engine_module.Engine(log_path, cache, tmp_path / "out", tmp_path / "history.db", lambda _: None,
                                  feed, uniques=SimpleNamespace(items=unique_items), env_league=league)
    engine.prices.manual.spawn = lambda target: target()
    return engine


def _read_community_items(engine, at, *named_items):
    pricing = engine.community.pricing
    pricing.mode = MODE_COMMUNITY
    pricing.set_quotes({item_id: CommunityQuote(8.0, 25, None, None, None, False, True, 25)
                        for item_id, _ in named_items}, at)
    return pricing.reprice({app_key: Stack(2, 0.0) for _, app_key in named_items})


def test_armour_pending_does_not_remove_a_rings_community_quote(tmp_path, monkeypatch):
    partial = json.loads((CONTRACT / "partial.json").read_bytes())["body"]
    partial["pending_categories"] = ["UniqueArmours"]
    at = quote_age.parse(partial["fetched_at"])
    monkeypatch.setattr(quote_age, "now", lambda: at)
    metadata = {"unique:ring": ("Contract Ring", "UniqueAccessories"),
                "unique:armour": ("Contract Armour", "UniqueArmours")}
    engine = _launch_engine(tmp_path, monkeypatch, partial["league"], metadata)
    engine.prices.use(partial)
    ring, armour = "unique:Contract Ring", "unique:Contract Armour"
    read = _read_community_items(engine, at, ("unique:ring", ring), ("unique:armour", armour))
    assert (describe(read[ring])["unit"], read[ring].unpriced) == (8.0, 0)
    assert (describe(read[armour])["unit"], read[armour].unpriced) == (None, 2)
    engine.store.close()


@pytest.mark.parametrize("initial", ["waiting_for_data", "partial"])
def test_price_contract_accepts_waiting_partial_and_complete_responses(tmp_path, monkeypatch, initial):
    fixtures = {path.stem: json.loads(path.read_bytes()) for path in CONTRACT.glob("*.json")}
    full = fixtures["ok"]["body"]
    league = full["league"]
    at = quote_age.parse(full["fetched_at"])
    monkeypatch.setattr(quote_age, "now", lambda: at)
    response = initial
    metadata = {"unique:ring": ("Contract Ring", "UniqueAccessories"),
                "unique:amulet": ("Contract Amulet", "UniqueAccessories"),
                "unique:armour": ("Contract Armour", "UniqueArmours")}
    item_index = {row["item_id"]: {
        "id": row["item_id"], "category": metadata.get(row["item_id"], ("", "Currency"))[1],
    } for row in full["quotes"].values()}

    def transport(req, timeout):
        if req.full_url.endswith("/leagues.json"):
            return Response({"schema_version": 1, "leagues": [{"id": league, "fetched_at": None}]})
        if req.full_url.endswith("/catalog.json"):
            return Response({"schema_version": 1, "items": item_index})
        fixture = fixtures[response]
        assert req.full_url.endswith("/prices.json?league=" + league.replace(" ", "+"))
        if fixture["http_status"] != 200:
            raise HTTPError(req.full_url, fixture["http_status"], "synthetic HTTP failure", {}, io.BytesIO())
        return Response(fixture["body"])

    monkeypatch.setattr(feed_http, "urlopen", transport)
    engine = _launch_engine(tmp_path, monkeypatch, league, metadata)

    def download():
        engine.price_feed.fetch()
        engine.prices.tick(False)

    if initial == "waiting_for_data":
        engine.prices.request()
        [result] = engine.prices.tick(False)
        assert (result["status"], result["code"]) == ("awaiting_snapshot", "engine.price.awaiting_snapshot")
        assert engine.prices.status()["updates"]["ninja"] == "awaiting_snapshot"
        assert engine.price_feed.cached() is None
        response = "partial"
        download()
    else:
        download()
    assert engine.prices.status()["pending_categories"] == ["UniqueAccessories"]
    currency = {"chaos": 0.02, "exalted": 0.01}
    partial = {key: engine.book.stamp(key, 2, unit, unit, "ninja") for key, unit in currency.items()}
    assert {key: describe(stack)["reason"] for key, stack in partial.items()} == {"chaos": None, "exalted": None}
    read = _read_community_items(engine, at, *((item_id, f"unique:{name}") for item_id, (name, _) in metadata.items()))
    amounts = {key: (describe(stack)["unit"], stack.unpriced) for key, stack in read.items()}
    assert amounts == {"unique:Contract Ring": (None, 2), "unique:Contract Amulet": (None, 2),
                       "unique:Contract Armour": (8.0, 0)}

    engine.community.pricing.mode = "ninja"
    response = "ok"
    download()
    assert "pending_categories" not in engine.prices.status()
    for key, stack in partial.items():
        assert describe(engine.book.stamp(key, 2, currency[key], currency[key], "ninja")) == describe(stack)
    assert engine.book.current("unique:Contract Ring") == 2 and engine.book.current("unique:Contract Amulet") == 5
    engine.community.pricing.mode = MODE_COMMUNITY
    ring = engine.community.pricing.reprice({"unique:Contract Ring": Stack(2, 2.0)})
    assert describe(ring["unique:Contract Ring"])["unit"] == pytest.approx(3.0)
    for response in ("unavailable", "not_found"):
        download()
        assert engine.prices.status()["updates"]["ninja"] == "failed"
        assert engine.catalog.quote("chaos").value == 0.02
    engine.store.close()
