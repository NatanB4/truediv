import json
from urllib.parse import urlencode

import pytest
import waitress

from test_price_feed import Market, request
from truediv import price_feed, price_server
from truediv.price_feed import PoeNinja, refresh
from truediv.price_server import application

LEAGUE = "Conquerors of Wraeclast"
CORE = {"primary": "exalted", "rates": {"divine": 0.01}}
pytestmark = pytest.mark.usefixtures("feed_market_clock")


def overview(*items):
    return {
        "core": CORE,
        "items": [{"id": key, "name": name, "image": f"/gen/image/synthetic/{key}.png"} for key, name, _ in items],
        "lines": [{"id": key, "primaryValue": price} for key, _, price in items if price is not None],
    }


def test_legacy_switch_waits_for_the_new_leagues_complete_snapshot(tmp_path):
    source = Market()
    app = application(tmp_path)
    assert request(app, "/prices.json")[0].startswith("503")
    assert refresh(source, "auto", tmp_path).league == "First League"
    status, headers, original = request(app, "/prices.json")
    original_named = request(app, "/prices.json", query="league=First+League")[2]
    assert status.startswith("200")
    quotes = json.loads(original)["quotes"].values()
    assert sorted(row["value_divine"] for row in quotes) == [0.01, 2.0, 5.0]
    assert request(app, "/prices.json", etag=headers["ETag"])[0].startswith("304")
    assert request(app, "/prices.json", method="HEAD")[2] == b""

    source.active = "New League"
    source.unavailable.add("UniqueAccessories")
    refresh(source, "auto", tmp_path)
    status, partial = snapshot_of(app, "New League")
    assert status == "200 OK"
    assert partial["status"] == "partial" and "UniqueAccessories" in partial["pending_categories"]
    assert value_of(partial, "exchange:exalted") == 0.01
    assert request(app, "/prices.json")[2] == original

    source.unavailable.clear()
    updated = refresh(source, "auto", tmp_path)
    assert (updated.league, updated.previous_league) == ("New League", "First League")
    assert request(app, "/prices.json", query="league=First+League")[2] == original_named
    assert json.loads(original_named)["status"] == "ok"
    current = json.loads(request(app, "/prices.json")[2])
    assert current["league"] == "New League"
    assert "status" not in current and "pending_categories" not in current
    assert snapshot_of(app, "New League")[1]["status"] == "ok"
    assert "unique:First League" not in {quote["item_id"] for quote in current["quotes"].values()}
    catalog = json.loads(request(app, "/catalog.json")[2])
    assert {"unique:First League", "unique:New League"} <= catalog["items"].keys()


@pytest.mark.parametrize("category", ["UniqueArmours", "Runes"])
def test_legacy_switch_waits_when_all_priced_items_in_a_category_are_invalid(tmp_path, category):
    class InvalidItemMarket(Market):
        invalid = False

        def fetch(self, route, **params):
            if params.get("type") == category:
                if category == "Runes":
                    names = ("rune", None if self.invalid else "Rune", 5), ("preview", "Preview Rune", None)
                    return {**overview(*names), "core": None}, self.fetched
                priced = {"itemId": "armour", "primaryValue": 5}
                if not self.invalid:
                    priced["name"] = "Armour"
                return {"lines": [priced, {"itemId": "preview", "name": "Preview Armour"}]}, self.fetched
            return super().fetch(route, **params)

    source = InvalidItemMarket()
    app = application(tmp_path)
    refresh(source, "auto", tmp_path)
    original = request(app, "/prices.json")

    source.active = "New League"
    source.invalid = True
    result = refresh(source, "auto", tmp_path)

    status, partial = snapshot_of(app, "New League")
    assert status == "200 OK"
    assert partial["status"] == "partial"
    assert partial["pending_categories"] == [category]
    unique_prices = sorted(row["value_divine"] for row in partial["quotes"].values()
                           if row["item_id"] == "unique:New League")
    assert unique_prices == [2.0, 5.0]
    assert not result.changed
    assert request(app, "/prices.json") == original

    source.invalid = False
    assert refresh(source, "auto", tmp_path).changed
    assert snapshot_of(app, "New League")[1]["status"] == "ok"
    assert json.loads(request(app, "/prices.json")[2])["league"] == "New League"


def test_currency_is_served_while_the_first_unique_request_is_still_pending(tmp_path):
    app = application(tmp_path)

    class LaunchMarket(Market):
        active = LEAGUE
        empty = True

        def fetch(self, route, **params):
            if self.empty:
                return {"items": [], "lines": []}, self.fetched
            if params.get("type") == "Currency":
                return overview(("chaos", "Chaos Orb", 2), ("exalted", "Exalted Orb", 1)), self.fetched
            if params.get("type") == "UniqueAccessories" and params["league"] == LEAGUE:
                status, partial = snapshot_of(app, LEAGUE)
                assert status == "200 OK"
                assert partial["status"] == "partial" and "UniqueAccessories" in partial["pending_categories"]
                assert {row["item_id"]: row["value_divine"] for row in partial["quotes"].values()} == {
                    "exchange:chaos": 0.02, "exchange:exalted": 0.01,
                }
                index = json.loads(request(app, "/leagues.json")[2])
                assert (index["leagues"][0]["id"], index["leagues"][0]["quotes"]) == (LEAGUE, 2)
            return super().fetch(route, **params)

    query = urlencode({"league": LEAGUE})
    source = LaunchMarket()
    result = refresh(source, LEAGUE, tmp_path)
    assert result.failed == (LEAGUE,) and not result.league_errors
    assert snapshot_of(app, LEAGUE)[1]["status"] == "waiting_for_data"
    assert request(app, "/prices.json", query=query)[1]["Cache-Control"] == "no-store"
    assert request(app, "/prices.json", query=query, method="HEAD")[2] == b""
    for invalid in ("league=", "league=auto", f"{query}&league=Standard", query + "%00"):
        assert request(app, "/prices.json", query=invalid)[0] == "404 Not Found"

    source.empty = False
    refresh(source, LEAGUE, tmp_path)
    status, headers, _ = request(app, "/prices.json", query=query)
    assert status == "200 OK"
    assert request(app, "/prices.json", query=query, etag=headers["ETag"])[0] == "304 Not Modified"


def test_invalid_prices_do_not_discard_valid_items_in_the_same_category(tmp_path):
    class LaunchMarket(Market):
        def fetch(self, route, **params):
            if params["type"] == "Currency":
                return overview(("chaos", "Chaos Orb", 2), ("exalted", "Exalted Orb", 1),
                                ("boolean", "Boolean Price", True), ("nan", "NaN Price", float("nan")),
                                ("large", "Large Price", 10**20), ("negative", "Negative Price", -1),
                                ("zero", "Zero Price", 0)), self.fetched
            return {"lines": [], "items": []}, self.fetched

    refresh(LaunchMarket(), LEAGUE, tmp_path)
    status, snapshot = snapshot_of(application(tmp_path), LEAGUE)
    assert status == "200 OK"
    assert {q["item_id"] for q in snapshot["quotes"].values()} == {"exchange:chaos", "exchange:exalted"}


def test_currency_failure_does_not_block_independent_exchange_categories(tmp_path):
    class LaunchMarket(Market):
        def fetch(self, route, **params):
            if params["type"] == "Currency":
                raise OSError("synthetic category failure")
            if params["type"] == "Runes":
                return overview(("new-rune", "New Rune", 3), ("other-rune", "Other Rune", 8)), self.fetched
            return {"lines": [], "items": []}, self.fetched

    refresh(LaunchMarket(), LEAGUE, tmp_path)
    status, snapshot = snapshot_of(application(tmp_path), LEAGUE)
    assert status == "200 OK"
    assert "Currency" in snapshot["pending_categories"]
    assert {q["item_id"] for q in snapshot["quotes"].values()} == {"exchange:new-rune", "exchange:other-rune"}
    assert snapshot["exalted_per_divine"] == 100


def test_configured_and_known_categories_collect_new_ids_independently(tmp_path, monkeypatch):
    app = application(tmp_path)
    calls = []

    class LaunchMarket(Market):
        active = LEAGUE

        def fetch(self, route, **params):
            assert params["league"] == LEAGUE
            category = params["type"]
            calls.append((route, category))
            if category in {"BrokenCategory", "Ritual"}:
                raise OSError("synthetic category failure")
            if category == "Runes":
                return overview(("new-rune", "New Rune", 3), ("other-rune", "Other Rune", 8)), self.fetched
            if category == "ConquerorRelics":
                return overview(("new-relic", "New Relic", 12), ("unpriced-relic", "Unpriced Relic", None)), self.fetched
            if category == "ConquerorUniques":
                return {"lines": [{"itemId": "new-unique", "name": "New Unique", "primaryValue": 20}]}, self.fetched
            return super().fetch(route, **params)

    class Server:
        def run(self):
            pass

        def close(self):
            pass

    class SingleCycle:
        def __init__(self, *, target, daemon):
            self.target = target

        def start(self):
            self.target()

        def join(self, timeout):
            pass

    stop = price_server.Event()
    monkeypatch.setattr(stop, "wait", lambda _: stop.set() or True)
    monkeypatch.setattr(price_server, "Event", lambda: stop)
    monkeypatch.setattr(price_server, "Thread", SingleCycle)
    monkeypatch.setattr(price_server, "PoeNinja", lambda _user_agent, *, observe_body_size: LaunchMarket())
    monkeypatch.setattr(price_server, "Extras", lambda _: lambda: [])
    monkeypatch.setattr(price_server, "TradeStatic", lambda _: _NoMarketData())
    monkeypatch.setattr(price_server, "CurrencyExchange", lambda _: _NoMarketData())
    monkeypatch.setattr(price_server.signal, "signal", lambda *_: None)
    monkeypatch.setattr(waitress, "create_server", lambda *args, **kwargs: Server())
    monkeypatch.setenv("TRUEDIV_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TRUEDIV_LEAGUE", LEAGUE)
    monkeypatch.delenv("TRUEDIV_COMMUNITY_SALT", raising=False)
    monkeypatch.setenv("TRUEDIV_PRICE_CATEGORIES", "exchange:BrokenCategory,exchange:ConquerorRelics,stash:ConquerorUniques")
    price_server.main()

    assert ("exchange/current/overview", "ConquerorRelics") in calls
    assert ("stash/current/item/overview", "ConquerorUniques") in calls
    _, snapshot = snapshot_of(app, LEAGUE)
    assert {"BrokenCategory", "Ritual"} <= set(snapshot["pending_categories"])
    quotes = {row["item_id"]: row["value_divine"] for row in snapshot["quotes"].values()}
    assert {"exchange:new-rune": 0.03, "exchange:other-rune": 0.08,
            "exchange:new-relic": 0.12, "unique:new-unique": 0.2}.items() <= quotes.items()
    assert "exchange:unpriced-relic" not in quotes
    catalog = json.loads(request(app, "/catalog.json")[2])["items"]
    assert catalog["exchange:unpriced-relic"]["category"] == "ConquerorRelics"
    assert catalog["exchange:new-relic"]["icon"] == "/gen/image/synthetic/new-relic.png"


class _NoMarketData:
    def __call__(self, *args):
        return {}

    def status(self):
        return {}


@pytest.mark.parametrize("category", ["exchange:../Leagues", "stash:Currency", "unknown:ValidName", "exchange:Bad Type"])
def test_invalid_category_configuration_is_rejected_at_startup(tmp_path, monkeypatch, category):
    monkeypatch.setenv("TRUEDIV_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TRUEDIV_PRICE_CATEGORIES", category)

    def unexpected_server(*args, **kwargs):
        pytest.fail("Server started with invalid category configuration")

    monkeypatch.setattr(waitress, "create_server", unexpected_server)
    with pytest.raises(SystemExit, match="TRUEDIV_PRICE_CATEGORIES"):
        price_server.main()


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
    app = application(tmp_path)
    status, waiting = snapshot_of(app, "Runes of Aldur")
    assert status == "200 OK"
    assert (waiting["league"], waiting["status"], waiting["quotes"]) == ("Runes of Aldur", "waiting_for_data", {})
    assert {"Currency", "UniqueAccessories"} <= set(waiting["pending_categories"])
    assert snapshot_of(app, "Unknown League")[0] == "404 Not Found"
    source.offline.add("Runes of Aldur")
    refresh(source, "auto", tmp_path)
    assert snapshot_of(app, "Runes of Aldur")[0] == "503 Service Unavailable"
    source.offline.clear()
    # A wait in the first league preserves its published snapshot.
    source.no_data = {"Forbidden Rites"}
    assert refresh(source, "auto", tmp_path).failed == ("Forbidden Rites",)
    assert json.loads((tmp_path / "prices.json").read_bytes())["league"] == "Forbidden Rites"
    assert [row["quotes"] for row in json.loads((tmp_path / "leagues.json").read_bytes())["leagues"]] == [3, 3]


def test_transport_failure_is_source_wide_when_every_league_is_unreachable(tmp_path):
    source = Economy()
    refresh(source, "auto", tmp_path)
    source.calls.clear()
    source.offline = set(source.listed)
    result = refresh(source, "auto", tmp_path)
    assert isinstance(result.retry_error, OSError)
    assert source.calls[0] == ("Forbidden Rites", "Currency")
    assert ("Forbidden Rites", "Runes") in source.calls
    assert {league for league, _ in source.calls} == set(source.listed)
    assert [row["quotes"] for row in json.loads((tmp_path / "leagues.json").read_bytes())["leagues"]] == [3, 3]


def test_a_currency_endpoint_failure_does_not_stop_other_leagues(tmp_path):
    source = Economy()
    first, second = source.listed
    source.no_data.add(first)
    source.unavailable.add((first, "Currency"))
    result = refresh(source, "auto", tmp_path)
    assert result.retry_error is None
    assert result.league_errors[first]["categories"] == {"Currency": "OSError"}
    app = application(tmp_path)
    assert snapshot_of(app, first)[0] == "503 Service Unavailable"
    assert value_of(snapshot_of(app, second)[1], "unique:ring") == pytest.approx(0.4)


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


def test_league_index_advertises_deployed_app_version_and_updates_etag(tmp_path, monkeypatch):
    refresh(Market(), "auto", tmp_path)
    index = json.loads((tmp_path / "leagues.json").read_bytes())

    monkeypatch.setattr(price_server.app_version, "APP_VERSION", "1.1.15-dev")
    status, headers, original = request(application(tmp_path), "/leagues.json")
    assert status == "200 OK" and json.loads(original) == index

    monkeypatch.setattr(price_server.app_version, "APP_VERSION", "1.1.16")
    server = application(tmp_path)
    status, change, advertised = request(server, "/leagues.json", etag=headers["ETag"])
    assert status == "200 OK" and change["ETag"] != headers["ETag"]
    assert json.loads(advertised) == {**index, "schema_version": 1, "latest_app": "1.1.16"}
    assert request(server, "/leagues.json", etag=change["ETag"])[0].startswith("304")


def test_league_index_serves_schema_one_while_a_malformed_index_waits_for_rebuild(tmp_path, monkeypatch):
    monkeypatch.setattr(price_server.app_version, "APP_VERSION", "1.1.16")
    path = tmp_path / "leagues.json"
    path.write_bytes(b'{"leagues":')
    server = application(tmp_path)
    status, _, body = request(server, "/leagues.json")
    assert status == "200 OK"
    assert json.loads(body) == {"schema_version": 1, "leagues": [], "latest_app": "1.1.16"}
    refresh(Market(), "auto", tmp_path)
    status, _, body = request(server, "/leagues.json")
    assert status == "200 OK"
    assert json.loads(body)["leagues"]
