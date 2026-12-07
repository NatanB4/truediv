"""Normal-flow compatibility with the prices published by main at f8b01d7."""

from datetime import datetime, timedelta
import json
from pathlib import Path
from urllib.parse import urlencode

import pytest

from test_price_contract import LaunchMarket, exchange
from test_price_feed import request
from test_price_feed_launch import LEAGUE, overview, snapshot_of
from truediv import price_feed, quote_age
from truediv.price_market import EXCHANGE_ROUTE, category_plan
from truediv.price_server import application

MAIN_FLOW = Path(__file__).with_name("fixtures") / "price_feed_main_f8b01d7.json"


def named_with_liquidity(legacy):
    # The synthetic exchange reports 100 Div for each of its two bands.
    quotes = {key: {**row, "volume_divine": 100} if row.get("range_source") == "ggg_exchange" else row
              for key, row in legacy["quotes"].items()}
    return {**legacy, "status": "ok", "quotes": quotes}


class HealthyMarket(LaunchMarket):
    def __init__(self, observe, *, metadata_only):
        super().__init__()
        self.observe = observe
        self.metadata_only = metadata_only
        self.refreshing = False

    def fetch(self, route, **params):
        data, fetched = super().fetch(route, **params)
        if not self.refreshing:
            return data, fetched
        category = params["type"]
        if category == "Currency":
            for line in data["lines"]:
                line["primaryValue"] += 1
        elif category == "UniqueAccessories":
            self.observe()
            for line in data["lines"]:
                line["primaryValue"] += 100
        elif self.metadata_only == "all-null-core":
            names = [(f"{category.lower()}-{n}", f"{category} {n}") for n in (1, 2)]
            if route == EXCHANGE_ROUTE:
                return {**overview(*((key, name, None) for key, name in names)), "core": None}, fetched
            return {"lines": [{"itemId": key, "name": name} for key, name in names], "core": None}, fetched
        elif category == "Runes" and self.metadata_only in {"exchange", "exchange-null-core"}:
            metadata = overview(("first-rune", "First Rune", None), ("second-rune", "Second Rune", None))
            if self.metadata_only == "exchange-null-core":
                metadata["core"] = None
            return metadata, fetched
        elif category == "PrecursorTablets" and self.metadata_only == "stash":
            return {"lines": [{"itemId": "first-tablet", "name": "First Tablet"},
                              {"itemId": "second-tablet", "name": "Second Tablet", "primaryValue": None}]}, fetched
        return data, fetched


@pytest.mark.parametrize(
    "metadata_only", [None, "exchange", "stash", "exchange-null-core", "all-null-core"],
    ids=["known-empty-category", "exchange-metadata", "stash-metadata", "runes-null-core", "all-optional-metadata"],
)
def test_healthy_refresh_matches_main_before_and_after_collection(tmp_path, monkeypatch, metadata_only):
    expected = json.loads(MAIN_FLOW.read_bytes())
    app = application(tmp_path)
    url = "/prices.json"
    query = urlencode({"league": LEAGUE})
    during = []

    def observe():
        during.append((request(app, url), request(app, url, query=query)))

    source = HealthyMarket(observe, metadata_only=metadata_only)
    monkeypatch.setattr(quote_age, "now", lambda: datetime.fromisoformat(source.fetched))
    price_feed.refresh(source, LEAGUE, tmp_path, exchange=exchange)
    original = request(app, url)
    assert json.loads(original[2]) == expected["before"]

    source.fetched = "2026-11-24T13:00:00+00:00"
    source.refreshing = True
    price_feed.refresh(source, LEAGUE, tmp_path, exchange=exchange)
    assert json.loads(request(app, url)[2]) == expected["after"]

    [(legacy, named)] = during
    assert legacy == original
    assert json.loads(named[2]) == named_with_liquidity(expected["before"])
    assert json.loads(request(app, url, query=query)[2]) == named_with_liquidity(expected["after"])
    if metadata_only:
        catalog = json.loads(request(app, "/catalog.json")[2])["items"]
        if metadata_only == "all-null-core":
            ids = {f"{kind.prefix}:{kind.name.lower()}-{n}"
                   for kind in category_plan("") if kind.name not in {"Currency", "UniqueAccessories"}
                   for n in (1, 2)}
        elif metadata_only == "stash":
            ids = {"tablet:first-tablet", "tablet:second-tablet"}
        else:
            ids = {"exchange:first-rune", "exchange:second-rune"}
        assert ids <= catalog.keys()


def test_healthy_refresh_with_one_invalid_item_matches_the_clean_refresh(tmp_path, monkeypatch):
    class MixedMarket(HealthyMarket):
        include_invalid = False

        def fetch(self, route, **params):
            data, fetched = super().fetch(route, **params)
            if self.refreshing and params["type"] == "UniqueArmours":
                data["lines"] = [
                    {"itemId": f"armour-{n}", "name": f"Armour {n}", "primaryValue": n}
                    for n in range(1, 9)
                ]
                if self.include_invalid:
                    data["lines"].insert(2, {"itemId": "nameless-armour", "primaryValue": 9})
            return data, fetched

    def published(include_invalid):
        directory = tmp_path / str(include_invalid)
        source = MixedMarket(lambda: None, metadata_only=None)
        monkeypatch.setattr(quote_age, "now", lambda: datetime.fromisoformat(source.fetched))
        price_feed.refresh(source, LEAGUE, directory, exchange=exchange)
        source.fetched = "2026-11-24T13:00:00+00:00"
        source.refreshing = True
        source.include_invalid = include_invalid
        price_feed.refresh(source, LEAGUE, directory, exchange=exchange)
        app = application(directory)
        status, named = snapshot_of(app, LEAGUE)
        assert status == "200 OK" and named["status"] == "ok"
        assert named["categories"]["UniqueArmours"] == {"fetched_at": source.fetched, "quotes": 8}
        return request(app, "/prices.json"), named

    assert published(include_invalid=True) == published(include_invalid=False)


def test_priced_optional_rows_with_a_null_core_stay_unpriced(tmp_path, monkeypatch):
    class MissingRateMarket(LaunchMarket):
        def fetch(self, route, **params):
            if params["type"] == "Runes":
                return {**overview(("first-rune", "First Rune", 2), ("second-rune", "Second Rune", 3)),
                        "core": None}, self.fetched
            return super().fetch(route, **params)

    source = MissingRateMarket()
    monkeypatch.setattr(quote_age, "now", lambda: datetime.fromisoformat(source.fetched))
    price_feed.refresh(source, LEAGUE, tmp_path)
    status, snapshot = snapshot_of(application(tmp_path), LEAGUE)
    assert status == "200 OK"
    assert snapshot["status"] == "ok"
    assert "pending_categories" not in snapshot
    ids = {quote["item_id"] for quote in snapshot["quotes"].values()}
    assert ids.isdisjoint({"exchange:first-rune", "exchange:second-rune"})


_MISSING = object()


class OptionalMarket(HealthyMarket):
    def __init__(self, scope, core, values):
        super().__init__(lambda: None, metadata_only=None)
        self.core = core
        self.values = values
        self.optional = {
            kind.name: kind for kind in category_plan("")
            if kind.name not in {"Currency", "UniqueAccessories"} and (scope == "all" or kind.name == "Runes")
        }

    def fetch(self, route, **params):
        kind = self.optional.get(params["type"])
        if not self.refreshing or kind is None:
            return super().fetch(route, **params)
        id_field = "id" if route == EXCHANGE_ROUTE else "itemId"
        items = [{id_field: f"matrix-{kind.name.lower()}-{n}", "name": f"{kind.name} {n}"}
                 for n in range(max(2, len(self.values)))]
        lines = [item if price is _MISSING else {**item, "primaryValue": price}
                 for item, price in zip(items, self.values)]
        return {"core": self.core, "items": items, "lines": lines}, self.fetched


@pytest.mark.parametrize("scope", ["runes", "all"])
@pytest.mark.parametrize("core", [None, {"primary": "exalted", "rates": {"divine": 0.01}}], ids=["null-core", "rated"])
@pytest.mark.parametrize(
    "values", [(), (None, None), (None, _MISSING, float("nan"), float("inf"), 2, 3)],
    ids=["empty-lines", "null-lines", "mixed-lines"],
)
def test_optional_markets_preserve_main_currency_and_unique_prices(tmp_path, monkeypatch, scope, core, values):
    expected = json.loads(MAIN_FLOW.read_bytes())["after"]
    source = OptionalMarket(scope, core, values)
    monkeypatch.setattr(quote_age, "now", lambda: datetime.fromisoformat(source.fetched))
    price_feed.refresh(source, LEAGUE, tmp_path, exchange=exchange)
    source.fetched = expected["fetched_at"]
    source.refreshing = True
    price_feed.refresh(source, LEAGUE, tmp_path, exchange=exchange)

    app = application(tmp_path)
    status, _, raw = request(app, "/prices.json")
    assert status == "200 OK"
    legacy = json.loads(raw)
    # Main rejects an entire category on its first unpriced row. Compare the
    # core market it still publishes, then check the surviving optional quotes.
    core_market = {**legacy, "quotes": {key: row for key, row in legacy["quotes"].items() if key in expected["quotes"]},
                   "categories": {key: row for key, row in legacy["categories"].items() if key in expected["categories"]}}
    assert core_market == expected
    assert snapshot_of(app, LEAGUE)[1] == named_with_liquidity(legacy)

    by_id = {quote["item_id"]: quote["value_divine"] for quote in legacy["quotes"].values()}
    optional = {key: value for key, value in by_id.items() if ":matrix-" in key}
    assert optional == {
        f"{kind.prefix}:matrix-{kind.name.lower()}-{n}": price * 0.01
        for kind in source.optional.values() if core is not None or kind.route != EXCHANGE_ROUTE
        for n, price in enumerate(values) if type(price) is int
    }
    catalog = json.loads(request(app, "/catalog.json")[2])["items"]
    assert {
        f"{kind.prefix}:matrix-{kind.name.lower()}-{n}"
        for kind in source.optional.values()
        for n in range(max(2, len(values)) if kind.route == EXCHANGE_ROUTE else len(values))
    } <= catalog.keys()


def test_optional_market_with_only_missing_or_non_finite_values_is_complete(tmp_path, monkeypatch):
    core = {"primary": "exalted", "rates": {"divine": 0.01}}
    source = OptionalMarket("runes", core, (_MISSING, float("nan"), float("inf"), -float("inf")))
    source.refreshing = True
    monkeypatch.setattr(quote_age, "now", lambda: datetime.fromisoformat(source.fetched))
    price_feed.refresh(source, LEAGUE, tmp_path)
    _, snapshot = snapshot_of(application(tmp_path), LEAGUE)
    assert snapshot["status"] == "ok"
    assert snapshot["quotes"] and not any(":matrix-" in row["item_id"] for row in snapshot["quotes"].values())


@pytest.mark.parametrize("days", [1, 8, 30, 400])
def test_returning_default_needs_usable_unique_prices(tmp_path, monkeypatch, days):
    app = application(tmp_path)
    source = LaunchMarket()
    at = datetime.fromisoformat(source.fetched)
    original_time = at
    monkeypatch.setattr(quote_age, "now", lambda: at)
    price_feed.refresh(source, LEAGUE, tmp_path)
    at = original_time + timedelta(days=days)
    source.fetched = at.isoformat()
    price_feed.refresh(source, "Current League", tmp_path)
    current = request(app, "/prices.json")

    source.state = "partial"
    price_feed.refresh(source, LEAGUE, tmp_path)
    _, named = snapshot_of(app, LEAGUE)
    if days == 1:
        assert named["status"] == "ok"
        assert json.loads(request(app, "/prices.json")[2])["league"] == LEAGUE
    else:
        assert request(app, "/prices.json") == current
        assert named["status"] == "partial" and "UniqueAccessories" in named["pending_categories"]
        assert named["fetched_at"] == source.fetched
        assert named["categories"]["UniqueAccessories"]["fetched_at"] == original_time.isoformat()

        source.state = "ok"
        price_feed.refresh(source, LEAGUE, tmp_path)
        assert snapshot_of(app, LEAGUE)[1]["status"] == "ok"
        assert json.loads(request(app, "/prices.json")[2])["league"] == LEAGUE
