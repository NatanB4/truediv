"""The real `Engine` wired to price and league rules (no network, window, or capture): what goes out in `state` and
what the readers and costs receive."""

from datetime import timedelta
import json
from types import SimpleNamespace

import pytest
from test_level_families import _flux_icon, _inventory, _other_icon
from test_quote_expiry import LEAGUE, T0, fake_clock, feed, iso, row, write
from test_vision import _save_rgba
from truediv import engine as engine_module
from truediv import engine_reading, feed_http
from truediv.contracts import SnapshotResult
from truediv.price_client import LeagueIndexClient, PriceFeedClient
from truediv.quote_ranges import ExchangeFeed
from truediv.read_quality import Assessment, Quality
from truediv.runs import Stack

URL = "https://feed.example.com"


@pytest.fixture
def clock(monkeypatch):
    return fake_clock(monkeypatch)


@pytest.fixture
def build(tmp_path, monkeypatch, clock):
    """Build the `Engine` with catalog and snapshot on disk. Network use raises if anything attempts it."""
    def no_network(*_args, **_kwargs):
        raise AssertionError("o teste não pode abrir conexão")

    monkeypatch.setattr(feed_http, "urlopen", no_network)
    monkeypatch.setattr(engine_module, "route_logging", lambda put: None)
    cache = tmp_path / "cache"
    (cache / "icons").mkdir(parents=True)
    _save_rgba(cache / "icons" / "divine.png", _flux_icon())
    _save_rgba(cache / "icons" / "chaos.png", _other_icon())
    write(cache, [row("divine", 1.0), row("chaos", 0.13)])
    (tmp_path / "Client.txt").write_text("", encoding="utf-8")
    emitted, engines = [], []

    def make(league=LEAGUE, snapshot=None, **options):
        client = PriceFeedClient(URL, LEAGUE, cache)
        if snapshot is not None:
            client.path.parent.mkdir(parents=True, exist_ok=True)
            client.path.write_text(json.dumps({"etag": None, "payload": snapshot}), encoding="utf-8")
        found = engine_module.Engine(tmp_path / "Client.txt", cache, tmp_path / "out", tmp_path / "t.db", emitted.append,
                                     PriceFeedClient(URL, None, cache), leagues=LeagueIndexClient(URL, cache),
                                     env_league=league or "", **options)
        found.emitted = emitted
        engines.append(found)
        return found

    def state(engine):
        emitted.clear()
        engine.publish(force=True)
        return next(message for message in emitted if message["type"] == "state")

    yield make, state
    for found in engines:
        found.store.close()


def test_state_tells_how_many_quotes_expired_and_since_when(build, clock):
    make, state = build
    engine = make(snapshot=feed([("exchange:chaos", 0.07, T0), ("unique:a", 2.0, T0)]))
    found = state(engine)
    assert found["prices"]["quotes"] | {"rate_at": None} == {
        "state": "ok", "total": 2, "valid": 2, "expired": 0, "missing": 0, "unverified": 0, "expired_since": None,
        "newest_at": iso(T0), "max_age_days": 7, "rate": "ok", "rate_at": None}
    assert found["exalted_per_divine"] == 400.0 and found["prices"]["community_expired"] is False
    clock.forward(days=8)
    late = state(engine)
    assert late["prices"]["quotes"] == {
        "state": "expired", "total": 2, "valid": 0, "expired": 2, "missing": 0, "unverified": 0,
        "expired_since": iso(T0 + timedelta(days=7)), "newest_at": iso(T0), "max_age_days": 7, "rate": "expired",
        "rate_at": iso(T0)}
    assert late["exalted_per_divine"] == 0.0 and late["prices"]["loaded"] is True
    json.dumps(late, allow_nan=False)  # send the entire state to Electron as strict JSON
    bag = engine.community.pricing.reprice({"chaos": Stack(5, 0.07), "divine": Stack(2, 1.0)})
    assert (bag["chaos"].unpriced, bag["divine"].value) == (5, 2.0)


def test_state_marks_exchange_rate_with_unreadable_date_as_expired(build, clock):
    make, state = build
    clock.forward(days=8)
    snapshot = feed([("exchange:chaos", 0.07, clock.at)], at=clock.at)
    engine = make(snapshot={**snapshot, "rate_fetched_at": "2026-11-27"})
    found = state(engine)
    quotes = found["prices"]["quotes"]
    assert found["exalted_per_divine"] == 0.0 and quotes["valid"] == 1
    assert (quotes["rate"], quotes["rate_at"]) == ("expired", None)


def test_new_pc_starts_without_a_league_and_without_prices(build):
    make, state = build
    engine = make(league=None)
    found = state(engine)
    assert found["league"]["id"] is None and found["league"]["list"] == "waiting"
    assert (found["league"]["can_confirm"], found["league"]["confirmed"], found["league"]["available"]) == (False, False, [])
    assert found["prices"]["quotes"]["state"] == "no_league" and found["exalted_per_divine"] == 0.0
    assert found["prices"]["quotes"]["rate"] == "missing"
    bag = engine.community.pricing.reprice({"chaos": Stack(5, 0.13), "divine": Stack(2, 1.0)})
    assert (bag["chaos"].unpriced, bag["divine"].value) == (5, 2.0)  # the bundled catalog price belongs to no league
    assert engine.prices.request()["status"] == "error"
    assert state(make(league=None, offline=True))["league"]["id"] is None


def test_price_book_of_the_engine_is_the_one_that_decides(build, clock):
    make, _ = build
    engine = make(snapshot=feed([("exchange:chaos", 0.07, T0)]))
    pricing = engine.community.pricing
    assert pricing.official("chaos", 99.0) == 0.07 and pricing.current("chaos") == 0.07
    assert pricing.stamp("chaos", 2, 0.07, 0.07, "ninja").lots[0].quoted_at == iso(T0)
    assert engine.payloads.quote("chaos", 55.0)["ninja_divine"] == 0.07  # "now", not the saved value


@pytest.mark.parametrize("other", ["expired", "corrupted", "other_variant", "selected"])
def test_saved_read_uses_the_range_of_its_own_quote(build, clock, other):
    make, _ = build
    item_id, key = "unique:synthetic-ring", "unique:Synthetic Ring"
    at = T0 + timedelta(days=8)
    clock.at = at
    payload = feed([(item_id, 2.0, at), (item_id, 2.0, T0 if other == "expired" else at)], at=at)
    rows = payload["quotes"]
    rows["0"]["variant"] = "selected"
    rows["1"].update(variant="other", corrupted=other == "corrupted")
    rows["0" if other == "selected" else "1"].update(low_divine=1.0, high_divine=3.0, range_source="ninja_confidence")
    engine = make(snapshot=payload)
    engine.book.names = lambda: {item_id: "Synthetic Ring"}

    # The unique reader sends the identified piece through the same path that saves automatic reads.
    engine._snapshot(SnapshotResult(), "passiva", {key: Stack(1, 2.0)}, 0.0, frame=_inventory(_other_icon(), {}),
                     quality=Assessment(Quality.COMPLETE))
    [(read_id,)] = engine.store.db.execute("SELECT id FROM inventory_reads").fetchall()
    _, inventory = engine.quality.read_inventory(read_id)
    [item] = engine.payloads.items(inventory)
    assert (item["unit"], item["quantity"], item["quotes"][0]["quoted_at"]) == (2.0, 1, iso(at))
    expected = (1.0, 3.0, "ninja_confidence") if other == "selected" else (None, None, None)
    assert (item["low"], item["high"], item["range_source"]) == expected


def test_tablet_cost_never_uses_an_expired_cache_quote(build, clock, monkeypatch):
    """Tablet cost came from the reader without an age check. With the engine open for days, the quote never expired."""
    make, _ = build
    engine = make(snapshot=feed([("tablet:breach", 2.0, T0)]))
    engine.book.names = lambda: {"tablet:breach": "Breach Tablet"}
    engine.unique_reader = SimpleNamespace(label_item=lambda key: ("Breach Tablet", 2.0, False))
    key = "tablet:Breach Tablet"
    assert engine._extra_price(key) == ("Breach Tablet", 2.0)
    clock.forward(days=8)
    assert engine._extra_price(key) == ("Breach Tablet", 0.0)  # 0: the strategy falls back to the entered price
    engine.unique_reader = None
    assert engine._extra_price(key) is None


def test_readers_keep_the_value_of_the_swap_and_the_clock_of_the_quotes(build, clock, monkeypatch, tmp_path):
    make, _ = build
    engine = make(snapshot=feed([("exchange:chaos", 0.07, T0)]))
    built = []

    class Reader:
        def __init__(self, models, uniques, cache, money, currency_value, extra_names):
            self.currency_value = currency_value
            built.append(self)

        describe = label_items = staticmethod(lambda *_: None)

        def update_prices(self, payload):
            pass

    monkeypatch.setattr(engine_reading, "UniqueReader", Reader)
    monkeypatch.setattr(engine_reading, "MoneyReader", lambda arts: None)
    monkeypatch.setattr(engine_reading, "money_arts", lambda *_, official: [])
    monkeypatch.setattr(engine_reading, "BaseCatalog", lambda cache: None)
    engine._unique_reader(SimpleNamespace(), tmp_path, None, tmp_path)
    [reader] = built
    assert reader.currency_value("chaos") == 0.07 and reader.price_moment() == T0
    clock.forward(days=8)
    assert reader.currency_value("chaos") == 0.07  # the read tie-break does not change with the clock
    assert engine.catalog.quote("chaos").value is None  # what enters the sum does
    clock.at = T0 - timedelta(days=30)
    assert reader.price_moment() is None and reader.currency_value("fora-do-catalogo") is None


def test_range_worked_out_during_a_league_change_is_thrown_away():
    """The requested league's range would use the other league's Ex/Div rate."""
    league = ["A"]

    class Exchange:
        def sync(self):
            return True

        def ranges(self, name, rate):
            league[0] = "B"  # the player switches while the calculation runs
            return {"Exalted Orb": object()}

    feed_thread = ExchangeFeed(Exchange())
    feed_thread.needed, feed_thread.league, feed_thread.rate = lambda: True, lambda: league[0], lambda: 100.0
    feed_thread.poll()
    assert feed_thread.take() is None


def test_demo_state_has_the_same_fields_the_engine_sends(build, tmp_path):
    """The UI is built using the demo. Designers would never see a field sent only by the engine."""
    from truediv.catalog import LocalCatalog
    from truediv.demo_league import DemoLeague

    make, state = build
    real = state(make(snapshot=feed([("exchange:chaos", 0.07, T0)])))
    demo = DemoLeague(LocalCatalog(tmp_path / "cache"), T0)
    assert demo.prices().keys() == real["prices"].keys()
    assert demo.prices()["updates"] == {"ninja": None, "community": None}
    assert demo.prices()["quotes"].keys() == real["prices"]["quotes"].keys()
    assert demo.state([]).keys() == real["league"].keys()
