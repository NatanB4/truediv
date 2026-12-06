"""Wire responses shared with the app's launch-price tests."""

import json
from pathlib import Path
from urllib.parse import urlencode

import pytest

from test_price_feed import Market, request
from test_price_feed_launch import CORE, LEAGUE, overview, snapshot_of, value_of
from truediv import price_feed
from truediv.price_market import category_plan
from truediv.price_range import ExchangeRange
from truediv.price_server import application

FIXTURES = Path(__file__).with_name("fixtures") / "price_contract"
pytestmark = pytest.mark.usefixtures("feed_market_clock")


def exchange(_league, _rate):
    return {"Chaos Orb": ExchangeRange(0.015, 0.026, 100, 6),
            "Exalted Orb": ExchangeRange(0.007, 0.013, 100, 6)}


class LaunchMarket(Market):
    state = "ok"

    def fetch(self, route, **params):
        category = params["type"]
        if category == "Currency" and self.state in {"ok", "partial"}:
            currency = overview(("chaos", "Chaos Orb", 2), ("exalted", "Exalted Orb", 1))
            for line in currency["lines"]:
                line["volumePrimaryValue"] = 10000  # Tight confidence until the GGG range is applied.
            return currency, self.fetched
        if category == "UniqueAccessories" and self.state in {"partial", "unavailable"}:
            raise OSError("internal market endpoint detail")
        if category == "UniqueAccessories" and self.state == "ok":
            return {"lines": [
                {"itemId": "ring", "name": "Ring", "primaryValue": 200, "listingCount": 25},
                {"itemId": "amulet", "name": "Amulet", "primaryValue": 500, "listingCount": 25},
            ]}, self.fetched
        return {"items": [], "lines": []}, self.fetched


@pytest.fixture
def launch_categories(monkeypatch):
    names = {"Currency", "UniqueAccessories"}
    monkeypatch.setattr(price_feed, "category_plan", lambda config: tuple(
        kind for kind in category_plan(config) if kind.name in names
    ))


@pytest.mark.parametrize("case", ["ok", "partial", "waiting_for_data", "unavailable", "not_found"])
def test_named_prices_match_shared_contract(tmp_path, launch_categories, case):
    fixture = json.loads((FIXTURES / f"{case}.json").read_bytes())
    market = LaunchMarket()
    market.state = case
    if case == "not_found":
        market.state = "ok"
        price_feed.refresh(market, LEAGUE, tmp_path, exchange=exchange)
        price_feed.refresh(market, "Another League", tmp_path, exchange=exchange)
    elif case in {"waiting_for_data", "unavailable"}:
        with pytest.raises(ValueError):
            price_feed.refresh(market, LEAGUE, tmp_path, exchange=exchange)
    else:
        price_feed.refresh(market, LEAGUE, tmp_path, exchange=exchange)

    status, headers, body = request(application(tmp_path), "/prices.json", query=urlencode({"league": LEAGUE}))
    assert int(status.split()[0]) == fixture["http_status"]
    assert (json.loads(body) if body else None) == fixture["body"]
    if case in {"waiting_for_data", "unavailable", "not_found"}:
        assert headers["Cache-Control"] == "no-store"


def test_first_snapshot_applies_ggg_ranges_before_unique_collection(tmp_path, launch_categories):
    app = application(tmp_path)
    seen = []

    class RefreshingMarket(LaunchMarket):
        def fetch(self, route, **params):
            if params["type"] == "UniqueAccessories":
                seen.append(snapshot_of(app, LEAGUE))
            return super().fetch(route, **params)

    source = RefreshingMarket()
    price_feed.refresh(source, LEAGUE, tmp_path, exchange=exchange)
    [(status, early)] = seen
    assert status == "200 OK" and early["status"] == "partial"
    final = snapshot_of(app, LEAGUE)[1]
    for item_id in ("exchange:chaos", "exchange:exalted"):
        first = next(row for row in early["quotes"].values() if row["item_id"] == item_id)
        last = next(row for row in final["quotes"].values() if row["item_id"] == item_id)
        assert first["fetched_at"] == source.fetched
        assert (first["low_divine"], first["high_divine"], first["range_source"]) == (
            last["low_divine"], last["high_divine"], "ggg_exchange"
        )


def test_stash_quotes_use_verified_fallback_after_currency_failure(tmp_path):
    class FallbackMarket(LaunchMarket):
        def fetch(self, route, **params):
            assert params["league"] == LEAGUE
            if params["type"] == "Currency":
                raise TimeoutError("synthetic currency timeout")
            if params["type"] == "Fragments":
                return {**overview(("bad", "Bad fragment", 1)),
                        "core": {**CORE, "rates": {"divine": True}}}, self.fetched
            if params["type"] == "Runes":
                return {**overview(("rune-one", "Rune One", 1), ("rune-two", "Rune Two", 2)),
                        "core": {**CORE, "rates": {"divine": 0.02}}}, self.fetched
            return super().fetch(route, **params)

    price_feed.refresh(FallbackMarket(), LEAGUE, tmp_path)
    _, snapshot = snapshot_of(application(tmp_path), LEAGUE)
    assert snapshot["exalted_per_divine"] == 50
    found = {row["item_id"] for row in snapshot["quotes"].values()}
    assert {"unique:ring", "unique:amulet"} <= found
    assert value_of(snapshot, "unique:ring") == 4
    assert value_of(snapshot, "unique:amulet") == 10
    assert "UniqueAccessories" not in snapshot["pending_categories"]


def test_the_fixed_divine_unit_does_not_complete_an_unquoted_currency_category(tmp_path):
    class UnitOnlyMarket(LaunchMarket):
        def fetch(self, route, **params):
            if params["type"] == "Currency":
                return overview(("divine", "Divine Orb", 100)), self.fetched
            if params["type"] == "Runes":
                return overview(("rune-one", "Rune One", 1), ("rune-two", "Rune Two", 2)), self.fetched
            return super().fetch(route, **params)

    app = application(tmp_path)
    source = UnitOnlyMarket()
    for hour in ("12", "13"):
        source.fetched = f"2026-11-24T{hour}:00:00+00:00"
        price_feed.refresh(source, LEAGUE, tmp_path)
        _, snapshot = snapshot_of(app, LEAGUE)
        assert snapshot["status"] == "partial" and "Currency" in snapshot["pending_categories"]
        assert request(app, "/prices.json")[0] == "503 Service Unavailable"
