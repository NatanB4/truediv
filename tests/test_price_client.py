from datetime import UTC, datetime, timedelta
import io
import json
from pathlib import Path
from urllib.error import HTTPError

import pytest

from truediv import feed_http
from truediv.contracts import CatalogItem, PriceSnapshot
from truediv.price_client import (FeedCatalog, ItemQuote, LeagueIndexClient, PriceFeedClient, category_dates,
                                  legacy_auto_snapshot)

NOW = datetime.now(UTC)
CACHED = (NOW - timedelta(days=2)).isoformat()  # cached catalog date
URL = "https://feed.example.com"


class Local:
    def __init__(self, league="Runes of Aldur"):
        self._league = league
        self._items = [
            CatalogItem("chaos", "Chaos Orb", "Currency", Path("c.png"), 0.13, 70.0),
            CatalogItem("rare-thing", "Rare Thing", "Currency", Path("r.png"), 2.0, 1000.0),
        ]

    def snapshot(self):
        return PriceSnapshot(self._league, CACHED, 500.0, "poe.ninja")

    def items(self):
        return self._items


def payload(league="Runes of Aldur", quotes=None, fetched=NOW):
    quotes = quotes or {"a": {"item_id": "exchange:chaos", "value_divine": 0.07, "fetched_at": fetched.isoformat()}}
    return {"schema_version": 1, "league": league, "source": "poe.ninja", "fetched_at": NOW.isoformat(),
            "exalted_per_divine": 400.0, "quotes": quotes}


def test_feed_replaces_quoted_prices_and_keeps_local_ones_in_the_same_league():
    catalog = FeedCatalog(Local())
    catalog.apply(payload())
    assert catalog.get("chaos").value_divine == 0.07
    assert catalog.get("chaos").value_exalted == pytest.approx(28.0)
    assert catalog.get("rare-thing").value_divine == 2.0  # no new quote: keep the local one
    assert catalog.snapshot().exalted_per_divine == 400.0


def test_stale_quotes_are_ignored():
    catalog = FeedCatalog(Local())
    old = NOW - timedelta(days=8)
    catalog.apply(payload(quotes={"a": {"item_id": "exchange:chaos", "value_divine": 9.0, "fetched_at": old.isoformat()}}))
    assert catalog.get("chaos").value_divine == 0.13


def test_other_league_never_reuses_local_prices():
    catalog = FeedCatalog(Local())
    catalog.apply(payload(league="Forbidden Rites"))
    assert catalog.get("chaos").value_divine == 0.07
    assert catalog.get("rare-thing").value_divine == 0.0  # a price from another league does not qualify


@pytest.mark.parametrize("url", ["http://feed.example.com", "https://user@example.com", "https://feed.example.com/?x=1"])
def test_client_requires_plain_https_url(url, tmp_path):
    with pytest.raises(ValueError):
        PriceFeedClient(url, "Runes of Aldur", tmp_path)


class Response(io.BytesIO):
    def __init__(self, body: bytes, etag: str):
        super().__init__(body)
        self.headers = {"ETag": etag}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def catalog_response(*ids):
    return Response(json.dumps({"schema_version": 1, "items": {key: {"id": key} for key in ids}}).encode(), '"items"')


def test_sync_caches_and_revalidates_with_etag(tmp_path, monkeypatch):
    sent = []

    def fake_urlopen(request, timeout):
        if request.full_url.endswith("/catalog.json"):
            return catalog_response("exchange:chaos")
        sent.append(dict(request.header_items()))
        if len(sent) == 1:
            return Response(json.dumps(payload()).encode(), '"v1"')
        raise HTTPError(request.full_url, 304, "Not Modified", {}, io.BytesIO())

    monkeypatch.setattr(feed_http, "urlopen", fake_urlopen)
    client = PriceFeedClient(URL, "Runes of Aldur", tmp_path)
    assert client.sync()["league"] == "Runes of Aldur"
    assert client.sync() is None  # 304: keep cache
    assert sent[1].get("If-none-match") == '"v1"'
    reopened = PriceFeedClient(URL, "Runes of Aldur", tmp_path)
    assert reopened.cached()["league"] == "Runes of Aldur" and reopened.etag == '"v1"'


def test_sync_rejects_snapshot_from_another_league(tmp_path, monkeypatch):
    body = json.dumps(payload(league="Forbidden Rites")).encode()
    monkeypatch.setattr(feed_http, "urlopen", lambda request, timeout: Response(body, '"v1"'))
    client = PriceFeedClient(URL, "Runes of Aldur", tmp_path)
    with pytest.raises(ValueError):
        client.sync()
    assert client.cached() is None


# W7/L8: always request the league by name; the app never accepts a server-selected league.
@pytest.mark.parametrize("league", ["auto", "", "   ", "x" * 101, 7])
def test_client_never_asks_for_an_automatic_league(league, tmp_path):
    with pytest.raises(ValueError, match="liga"):
        PriceFeedClient(URL, league, tmp_path)


def test_client_without_a_league_downloads_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(feed_http, "urlopen", lambda request, timeout: pytest.fail("não pode ir à rede sem liga"))
    client = PriceFeedClient(URL, None, tmp_path)
    assert client.league is None and client.sync() is None and client.cached() is None
    assert client.fetch() == "unchanged"


def test_changing_the_league_changes_url_and_cache_and_drops_the_old_download(tmp_path, monkeypatch):
    asked = []

    def fake_urlopen(request, timeout):
        asked.append(request.full_url)
        if request.full_url.endswith("/catalog.json"):
            return catalog_response("exchange:chaos")
        league = "Forbidden Rites" if "Forbidden" in request.full_url else "Runes of Aldur"
        return Response(json.dumps(payload(league=league)).encode(), f'"{league}"')

    monkeypatch.setattr(feed_http, "urlopen", fake_urlopen)
    client = PriceFeedClient(URL, "Forbidden Rites", tmp_path)
    assert client.fetch() == "updated" and client.etag == '"Forbidden Rites"'
    client.set_league("Runes of Aldur")  # the Forbidden Rites download was still queued
    assert client.take() is None and client.etag is None and client.last_status is None
    assert client.cached() is None  # the other league's cache cannot be used for this one
    assert client.fetch() == "updated" and client.take()["league"] == "Runes of Aldur"
    assert asked == [URL + "/prices.json?league=Forbidden+Rites", URL + "/catalog.json",
                     URL + "/prices.json?league=Runes+of+Aldur"]
    client.set_league("Forbidden Rites")
    assert client.cached()["league"] == "Forbidden Rites" and client.etag == '"Forbidden Rites"'


def test_download_that_finishes_after_a_league_change_is_validated_against_the_league_it_asked(tmp_path, monkeypatch):
    client = PriceFeedClient(URL, "Forbidden Rites", tmp_path)

    def slow_urlopen(request, timeout):
        client.set_league("Runes of Aldur")  # the player switches leagues during download
        return Response(json.dumps(payload(league="Forbidden Rites")).encode(), '"old"')

    monkeypatch.setattr(feed_http, "urlopen", slow_urlopen)
    assert client.sync()["league"] == "Forbidden Rites"  # saved in the cache for the requested league
    assert client.etag is None and client.cached() is None  # and does not become the new league's ETag or cache


def test_catalog_in_another_league_starts_without_any_quote():
    """Selected league differs from the cached catalog's league. Prices from another economy are never used."""
    catalog = FeedCatalog(Local("Runes of Aldur"), "Forbidden Rites")
    assert catalog.snapshot() == PriceSnapshot("Forbidden Rites", "", 0.0, "")
    assert catalog.get("chaos").value_divine == 0.0 and catalog.quote("chaos") == ItemQuote(None, "none")
    catalog.apply(payload(league="Forbidden Rites"))
    assert catalog.quote("chaos") == ItemQuote(0.07, "ninja", NOW.isoformat())
    assert catalog.quote("rare-thing").value is None  # no quote in this league: do not inherit Aldur's
    catalog.use_league("Runes of Aldur")  # switch back to the cached league: use its cache, not the other league's snapshot
    assert catalog.get("chaos").value_divine == 0.13 and catalog.quote("chaos").source == "catalog"
    assert catalog.quote("unknown-item") is None


def test_quote_says_where_each_value_came_from_and_zero_is_a_price():
    catalog = FeedCatalog(Local())
    old = NOW - timedelta(days=8)
    catalog.apply(payload(quotes={
        "a": {"item_id": "exchange:chaos", "value_divine": 0.0, "fetched_at": NOW.isoformat()},
        "b": {"item_id": "exchange:rare-thing", "value_divine": 9.0, "fetched_at": old.isoformat()},
    }))
    assert catalog.quote("chaos") == ItemQuote(0.0, "ninja", NOW.isoformat())  # quoted at 0: a price, not missing
    # expired feed quote: keep the cached catalog quote and its date
    assert catalog.quote("rare-thing") == ItemQuote(2.0, "catalog", CACHED)


def test_local_catalog_dates_only_the_quotes_that_still_count(tmp_path):
    from truediv.catalog import LocalCatalog

    fresh, stale = NOW.isoformat(), (NOW - timedelta(days=9)).isoformat()
    (tmp_path / "catalog.json").write_text(json.dumps({
        "snapshot": {"league": "Runes of Aldur", "fetched_at": fresh, "exalted_per_divine": 500.0, "source": "poe.ninja"},
        "items": [
            {"id": "chaos", "name": "Chaos Orb", "category": "Currency", "icon_path": "icons/c.png",
             "value_divine": 0.13, "price_updated_at": fresh},
            {"id": "old", "name": "Old", "category": "Currency", "icon_path": "icons/o.png",
             "value_divine": 5.0, "price_updated_at": stale},
        ]}), encoding="utf-8")
    local = LocalCatalog(tmp_path)
    assert local.price_at("chaos") == fresh and local.price_at("old") is None and local.price_at("nope") is None
    catalog = FeedCatalog(local)
    assert catalog.quote("chaos") == ItemQuote(0.13, "catalog", fresh)
    assert catalog.quote("old") == ItemQuote(None, "none") and catalog.get("old").value_divine == 0.0


def test_category_dates_come_from_the_snapshot_and_are_empty_for_an_old_one():
    dated = payload()
    dated["categories"] = {
        "Fragments": {"fetched_at": "2026-11-26T10:00:00+00:00", "quotes": 40},
        "Currency": {"fetched_at": NOW.isoformat(), "quotes": 120},
        "Nova": {"fetched_at": NOW.isoformat(), "quotes": 1},
        "UniqueCharms": {"fetched_at": NOW.isoformat(), "quotes": 5},
        "sem data": {"quotes": 3}, "sem fuso": {"fetched_at": "2026-11-26T10:00:00", "quotes": 1},
        "texto": "x", "contagem": {"fetched_at": NOW.isoformat(), "quotes": "muitas"},
    }
    assert category_dates(dated) == [
        {"category": "Currency", "fetched_at": NOW.isoformat(), "quotes": 120},
        {"category": "Fragments", "fetched_at": "2026-11-26T10:00:00+00:00", "quotes": 40},
        {"category": "Nova", "fetched_at": NOW.isoformat(), "quotes": 1},
        {"category": "UniqueCharms", "fetched_at": NOW.isoformat(), "quotes": 5},
    ]
    catalog = FeedCatalog(Local())
    assert catalog.categories == []
    catalog.apply(dated)
    assert [row["category"] for row in catalog.categories] == ["Currency", "Fragments", "Nova", "UniqueCharms"]
    catalog.apply(payload())  # snapshot from an old server without the field
    assert catalog.categories == [] and category_dates({"categories": []}) == []


def test_league_index_is_cached_validated_and_quiet_when_the_server_is_old(tmp_path, monkeypatch):
    listed = {"schema_version": 1, "source": "poe.ninja", "leagues": [
        {"id": "Forbidden Rites", "name": "Forbidden Rites", "fetched_at": NOW.isoformat(), "quotes": 900},
        {"id": "Runes of Aldur", "name": " ", "fetched_at": None, "quotes": 0, "extra": "ignorado"},
    ]}
    monkeypatch.setattr(feed_http, "urlopen", lambda request, timeout: Response(json.dumps(listed).encode(), '"v1"'))
    client = LeagueIndexClient(URL, tmp_path)
    assert client.url == URL + "/leagues.json" and client.fetch() == "updated"
    expected = {"schema_version": 1, "leagues": [
        {"id": "Forbidden Rites", "name": "Forbidden Rites", "fetched_at": NOW.isoformat()},
        {"id": "Runes of Aldur", "name": "Runes of Aldur", "fetched_at": None}]}
    assert client.take() == expected and LeagueIndexClient(URL, tmp_path).cached() == expected

    def missing(request, timeout):
        raise HTTPError(request.full_url, 404, "Not Found", {}, io.BytesIO())

    monkeypatch.setattr(feed_http, "urlopen", missing)
    assert LeagueIndexClient(URL, tmp_path / "old").fetch() == "unchanged"  # server predating W7
    for broken in ({"schema_version": 2, "leagues": []}, {"schema_version": 1, "leagues": [{"id": "auto"}]},
                   {"schema_version": 1, "leagues": [{"id": "A", "fetched_at": "ontem"}]}):
        monkeypatch.setattr(feed_http, "urlopen", lambda request, timeout, b=broken: Response(json.dumps(b).encode(), '"x"'))
        assert LeagueIndexClient(URL, tmp_path / "bad").fetch() == "failed"


def test_legacy_automatic_cache_tells_which_league_the_app_was_using(tmp_path, monkeypatch):
    """Before W7, the app requested `/prices.json` without a league and used whatever arrived without saying which league."""
    assert legacy_auto_snapshot(URL, tmp_path) is None
    from hashlib import sha256

    key = sha256((URL + "/prices.json").encode()).hexdigest()
    path = tmp_path / ".cache" / f"feed-{key}.json"
    path.parent.mkdir(parents=True)
    old = payload(league="Forbidden Rites")
    path.write_text(json.dumps({"etag": '"v"', "payload": old}), encoding="utf-8")
    assert legacy_auto_snapshot(URL, tmp_path)["league"] == "Forbidden Rites"
    # It only serves as a quote for the same league and goes through download validation.
    assert PriceFeedClient(URL, "Forbidden Rites", tmp_path).accept(old) == old
    assert PriceFeedClient(URL, "Runes of Aldur", tmp_path).accept(old) is None
    assert PriceFeedClient(URL, None, tmp_path).accept(old) is None
    assert PriceFeedClient(URL, "Forbidden Rites", tmp_path).accept({**old, "quotes": {}}) is None
    path.write_text("{quebrado", encoding="utf-8")
    assert legacy_auto_snapshot(URL, tmp_path) is None
    path.write_text(json.dumps({"payload": {"league": "auto"}}), encoding="utf-8")
    assert legacy_auto_snapshot(URL, tmp_path) is None


@pytest.mark.parametrize("rate", [0, -1, True, "400", None, float("nan"), float("inf"), 1e-9, 1e9])
def test_snapshot_with_an_unusable_rate_is_refused_whole(tmp_path, rate):
    client = PriceFeedClient(URL, "Runes of Aldur", tmp_path)
    assert client.accept({**payload(), "exalted_per_divine": rate}) is None and client.accept(payload())


def test_newest_row_of_an_item_wins_and_the_count_ignores_corrupted_uniques():
    old, older = NOW - timedelta(days=8), NOW - timedelta(days=9)
    rows = [("exchange:chaos", 0.07, NOW), ("exchange:chaos", 9.0, NOW - timedelta(days=2)),
            ("unique:a", 2.0, old), ("unique:b", 3.0, older), ("unique:c", 1.0, NOW)]
    quotes = {str(n): {"item_id": key, "value_divine": value, "fetched_at": at.isoformat(), "corrupted": key == "unique:c"}
              for n, (key, value, at) in enumerate(rows)}
    catalog = FeedCatalog(Local())
    catalog.apply(payload(quotes=quotes))
    assert catalog.get("chaos").value_divine == 0.07
    state = catalog.validity()
    assert (state["state"], state["total"], state["valid"], state["expired"]) == ("partial", 4, 2, 2)
    assert state["expired_since"] == (older + timedelta(days=7)).isoformat()  # first one to expire


def test_changing_league_drops_everything_of_the_previous_snapshot(monkeypatch):
    ahead = NOW + timedelta(hours=20)  # the server is 20 h ahead of the PC: measure age by server time
    quotes = {str(n): {"item_id": key, "value_divine": 1.0, "fetched_at": NOW.isoformat(), "source": source}
              for n, (key, source) in enumerate([("exchange:chaos", "manual"), ("unique:a", "ninja")])}
    snapshot = {**payload(quotes=quotes), "fetched_at": ahead.isoformat(),
                "categories": {"Currency": {"fetched_at": NOW.isoformat(), "quotes": 1}}}
    catalog = FeedCatalog(Local())
    catalog.apply(snapshot)
    assert catalog.moment() == ahead and catalog.validity()["total"] == 3 and len(catalog.categories) == 1
    assert catalog.quote("chaos").source == "manual"  # fixed price from the server catalog
    catalog.use_league("Forbidden Rites")
    assert catalog.moment() < ahead - timedelta(hours=19) and catalog.categories == []
    state = catalog.validity()
    assert (state["total"], state["missing"], state["newest_at"]) == (2, 2, None)  # even the unique from the other league does not count


def test_state_is_not_ok_when_the_rate_expired_even_with_every_quote_in_date():
    catalog = FeedCatalog(Local("Forbidden Rites"), "Runes of Aldur")
    quotes = {item: {"item_id": f"exchange:{item}", "value_divine": 1.0, "fetched_at": NOW.isoformat()}
              for item in ("chaos", "rare-thing")}
    catalog.apply({**payload(quotes=quotes), "fetched_at": (NOW - timedelta(days=8)).isoformat()})
    state = catalog.validity()
    assert (state["valid"], state["total"], state["rate"], state["state"]) == (2, 2, "expired", "partial")


def test_the_loop_of_a_feed_waits_what_the_feed_asks(tmp_path, monkeypatch):
    def offline(request, timeout):
        raise OSError("sem rede")

    monkeypatch.setattr(feed_http, "urlopen", offline)
    waited = []
    for client in (PriceFeedClient(URL, "Runes of Aldur", tmp_path), LeagueIndexClient(URL, tmp_path)):
        def wait(seconds, client=client):
            waited.append(seconds)
            return True

        client.stop = type("Stop", (), {"is_set": lambda self: len(waited) % 2 == 1 and waited[-1:] != [None],
                                        "wait": lambda self, seconds, wait=wait: wait(seconds)})()
        client._run()
        waited.append(None)
    assert [seconds for seconds in waited if seconds is not None] == [900, 60]


@pytest.mark.parametrize("latest", ["1.1.16", "2.0.0-rc.1", "1.1", 123, "01.2.3"])
def test_league_index_retains_only_a_stable_app_version(tmp_path, monkeypatch, latest):
    listed = {"schema_version": 1, "leagues": [], "latest_app": latest}
    monkeypatch.setattr(feed_http, "urlopen", lambda request, timeout: Response(json.dumps(listed).encode(), '"v1"'))
    client = LeagueIndexClient(URL, tmp_path)
    assert client.fetch() == "updated"
    expected = {"schema_version": 1, "leagues": []}
    if latest == "1.1.16":
        expected["latest_app"] = latest
    assert client.take() == expected and LeagueIndexClient(URL, tmp_path).cached() == expected
