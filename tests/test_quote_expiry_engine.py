"""Expired quote in the engine (database, state, cost, history) and in image recognition, which must stay the same.

The test engine is from test_league.py (database, catalog on disk, and real feed client, without networking)."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from test_level_families import RECT, _flux_icon, _inventory, _other_icon
from test_quote_expiry import feed, row, write
from test_vision import _save_rgba

import test_league
from test_league import ALDUR, CHAOS, LeagueEngine, serve
from truediv import price_cycle, quote_age
from truediv.catalog import LocalCatalog
from truediv.community import CommunityDesk
from truediv.confidence import confidence
from truediv.engine_reading import ReadingMixin
from truediv.feed_catalog import FeedCatalog
from truediv.footprint import UNIQUE_MIN, Piece, UniquePrices
from truediv.money_reader import Art, MoneyPrices
from truediv.money_variants import VariantResolver
from truediv.price_cycle import PriceCycle
from truediv.pixel_cache import PixelLRU
from truediv.quotes import Stack
from truediv.segmenter import Footprint
from truediv.store import RunStore
from truediv.unique_money import MoneyCells
from truediv.vision import InventoryReader, VisionConfig

NOW = test_league.NOW
EIGHT = timedelta(days=8)


@pytest.fixture
def server(monkeypatch):
    return serve(monkeypatch)


@pytest.fixture
def clock(monkeypatch):
    found = SimpleNamespace(at=NOW)
    monkeypatch.setattr(quote_age, "now", lambda: found.at)
    monkeypatch.setattr(test_league, "write_catalog", lambda cache, league=ALDUR: write(
        cache, [row("divine", 1.0, NOW), row("chaos", 0.13, NOW), row("junk", 0.0, NOW)], league, NOW) and cache)
    return found


def test_a_map_played_eight_days_later_without_network(tmp_path, server, clock):
    engine = LeagueEngine(tmp_path)
    engine.send(cmd="league_set", league=ALDUR)
    engine.download()
    assert engine.prices.status()["quotes"]["state"] == "ok"
    engine.play(1, {"chaos": 10, "divine": 1}, {"chaos": 20, "divine": 3})
    before = engine.rows("loot_json, quotes_json, loot_divine")
    assert before[0][2] == pytest.approx(10 * CHAOS[ALDUR] + 2)

    clock.at = NOW + EIGHT  # the same engine, offline
    engine.play(2, {"chaos": 20, "divine": 3}, {"chaos": 50, "divine": 7})
    rows = engine.rows("loot_json, quotes_json, loot_divine")
    assert rows[0] == before[0]  # the saved map retains its frozen value
    assert rows[1][2] == 4.0  # only the 4 Divines: exclude the 30 Chaos
    first, second = (engine._with_quality(engine.payloads.run(run, 0.0, run is engine.tracker.current))
                     for run in engine.tracker.runs)
    assert first["loot_divine"] == pytest.approx(2.7) and first["unpriced_items"] == 0
    chaos = next(item for item in second["loot"] if item["id"] == "chaos")
    assert (chaos["unit"], chaos["total"], chaos["unpriced"], chaos["source"]) == (None, 0.0, 30, "none")
    divine = next(item for item in second["loot"] if item["id"] == "divine")
    assert (divine["unit"], divine["total"], divine["unpriced"]) == (1.0, 4.0, 0)
    assert [r["code"] for r in second["confidence"]["reasons"]] == ["unpriced"]
    assert [r["code"] for r in first["confidence"]["reasons"]] == ["range_unknown"]
    assert first["confidence"]["firm_divine"] == 2.0

    quotes = engine.prices.status()["quotes"]
    assert (quotes["state"], quotes["valid"], quotes["expired"], quotes["rate"]) == ("expired", 0, 2, "expired")
    assert quotes["expired_since"] == (NOW + timedelta(days=7)).isoformat() and quotes["newest_at"] == NOW.isoformat()
    assert engine.catalog.snapshot().exalted_per_divine == 0.0

    engine.tracker.close_session(engine.clock)
    engine._persist()
    reopened = LeagueEngine(tmp_path)  # reopen, still offline: unchanged
    assert reopened.catalog.quote("chaos").value is None and reopened.catalog.get("divine").value_divine == 1.0
    assert reopened.rows("loot_json, quotes_json, loot_divine") == rows
    reopened.download()  # the fake server responds with NOW's date: still expired
    assert reopened.prices.status()["quotes"]["state"] == "expired"


def test_expiring_with_the_engine_open_refreshes_the_screen_and_says_so_once(tmp_path, monkeypatch, clock):
    store = RunStore(tmp_path / "t.db")
    desk, logs, wall = CommunityDesk(store, None, lambda: ALDUR), [], [0.0]
    monkeypatch.setattr(price_cycle.time, "monotonic", lambda: wall[0])
    catalog = FeedCatalog(write(tmp_path / "c", [row("divine", 1.0, NOW), row("chaos", 0.13, NOW)], at=NOW))
    cycle = PriceCycle(catalog, SimpleNamespace(), desk, None, None, None, lambda text, **_: logs.append(text))

    def tick():
        wall[0] += price_cycle.AGE_SECONDS
        cycle.tick(in_map=True)  # applies even inside the map: nobody changes price, just counts what expired

    tick()
    assert (cycle.version, logs) == (0, []) and cycle.status()["quotes"]["state"] == "ok"
    clock.at = NOW + EIGHT
    tick()
    tick()
    assert cycle.version == 1 and len(logs) == 1 and "sem cotação" in logs[0]
    clock.at = NOW - EIGHT
    tick()
    assert cycle.version == 2 and "relógio" in logs[1] and cycle.status()["quotes"]["state"] == "clock"
    store.close()


def test_refresh_without_a_league_says_what_is_missing(tmp_path, clock):
    store = RunStore(tmp_path / "t.db")
    catalog = FeedCatalog(write(tmp_path / "c", [row("chaos", 0.13, NOW)], at=NOW), None)
    feed_client = SimpleNamespace(fetch=lambda: pytest.fail("sem liga não há o que baixar"), last_status=None)
    cycle = PriceCycle(catalog, SimpleNamespace(), CommunityDesk(store, None, lambda: ""), feed_client, None, None,
                       lambda *_, **__: None)
    answer = cycle.request()  # previously: "Preços sem mudança desde o último download."
    assert answer["status"] == "error" and "liga" in answer["message"]
    assert cycle.status()["quotes"]["state"] == "no_league" and cycle.status()["loaded"] is False
    store.close()


# ---- Image recognition does not change with the clock
def _flux(tmp_path, levels, when):
    """Real on-disk catalog, with a family sharing artwork (only price and level differ)."""
    icons = tmp_path / "icons"
    icons.mkdir(parents=True, exist_ok=True)
    rows = []
    for level, price in levels.items():
        _save_rgba(icons / f"flux-{level}.png", _flux_icon())
        rows.append({**row(f"flux-{level}", price, when), "name": f"Synthetic Flux (Level {level})"})
    _save_rgba(icons / "alchemy.png", _other_icon())
    return write(tmp_path, [*rows, row("alchemy", 0.005, when)], ALDUR, when)


CELLS = {(0, 1), (1, 4), (3, 9), (4, 0)}


def _picture(reader, cells=None):
    img = _inventory(_flux_icon(), {(0, 1): 2, (1, 4): 0, (3, 9): 3, (4, 0): 0})
    result = reader.read(img, RECT) if cells is None else reader.read_positions(img, RECT, cells)  # the engine path
    return [(i.row, i.col, i.item_id, i.name, i.quantity, repr(i.confidence)) for i in result.items]


def _catalog(directory, payload=None):
    catalog = FeedCatalog(LocalCatalog(directory))
    if payload is not None:
        catalog.apply(payload)
    return catalog


@pytest.mark.parametrize("with_feed", [False, True])
@pytest.mark.parametrize("price", [0.0, 0.05])
def test_missing_quote_loses_to_a_quoted_level(tmp_path, clock, with_feed, price):
    local = _flux(tmp_path, {2: None, 3: price}, NOW)
    catalog = _catalog(tmp_path) if with_feed else local
    picture = {(r, c): item for r, c, item, *_ in _picture(InventoryReader(catalog, VisionConfig()))}
    assert picture == {(0, 1): "flux-2", (1, 4): "flux-3", (3, 9): "flux-3", (4, 0): "flux-3"}


@pytest.mark.parametrize("with_feed", [False, True])
def test_reading_never_changes_with_the_clock_while_the_engine_is_open(tmp_path, clock, with_feed):
    """Level 2 is the most expensive. The value for totals expires. The reader's tie-break value is decided at startup
    (or on snapshot switch) and stays: the same image returns the same item with the same confidence."""
    local = _flux(tmp_path, {2: 2.67, 3: 0.04}, NOW)
    payload = feed([("exchange:flux-2", 5.0, NOW), ("exchange:flux-3", 0.02, NOW)], ALDUR, NOW) if with_feed else None
    catalog = _catalog(tmp_path, payload)
    opened = [InventoryReader(c, VisionConfig()) for c in (catalog, local)]
    fresh = [_picture(reader) for reader in opened]
    assert {(r, c): item for r, c, item, *_ in fresh[0]} == {
        (0, 1): "flux-2", (1, 4): "flux-3", (3, 9): "flux-3", (4, 0): "flux-3"}
    for days in (6, 8, 400, -400):  # expired, long expired, and clock moved backward
        clock.at = NOW + timedelta(days=days)
        for reader, before in zip(opened, fresh):
            reader._cell_cache.clear()  # without pixel cache, decide the cell again
            assert _picture(reader) == before and _picture(reader, CELLS) == before, days
    assert catalog.quote("flux-3").value is None  # the value for totals has expired


def test_reading_of_an_engine_opened_with_expired_quotes_is_the_one_it_always_was(tmp_path, clock):
    """When everything has expired at startup, tie-breaking has no price and uses lowest level, as before this rule
    (changing this is a separate decision in the branch for last-value tie-breaking)."""
    _flux(tmp_path, {2: 2.67, 3: 0.04}, NOW)
    clock.at = NOW + EIGHT
    expired = [("exchange:flux-2", 5.0, NOW), ("exchange:flux-3", 0.02, NOW)]
    for catalog in (LocalCatalog(tmp_path), _catalog(tmp_path), _catalog(tmp_path, feed(expired, ALDUR, NOW))):
        picture = {(r, c): item for r, c, item, *_ in _picture(InventoryReader(catalog, VisionConfig()))}
        assert picture[(1, 4)] == picture[(4, 0)] == "flux-2" and picture[(3, 9)] == "flux-3"


def test_frozen_value_follows_the_swap_and_not_the_clock(tmp_path, clock):
    """Each row: when the snapshot was applied and what the read starts using, from the feed or cached catalog."""
    local = write(tmp_path, [row("a", 1.5, NOW - timedelta(days=5)), row("b", 2.5, NOW)], ALDUR, NOW)
    catalog = FeedCatalog(local)
    value = lambda: {item.id: item.value_divine for item in catalog.items()}  # noqa: E731
    assert value() == {"a": 1.5, "b": 2.5}
    payload = feed([("exchange:a", 9.0, NOW - timedelta(days=6)), ("exchange:b", 8.0, NOW)], ALDUR, NOW)
    catalog.apply(payload)
    assert value() == {"a": 9.0, "b": 8.0}
    clock.at = NOW + timedelta(days=2, hours=1)  # both quotes for `a` expired: nothing switches on its own
    assert value() == {"a": 9.0, "b": 8.0} and catalog.quote("a").value is None
    catalog.apply(payload)  # the same snapshot is reapplied: drop the expired quote, use the cached catalog quote loaded while valid
    assert value() == {"a": 1.5, "b": 8.0}
    catalog.use_league("Forbidden Rites")
    assert value() == {"a": 0.0, "b": 0.0}
    catalog.use_league(None)  # no league: cached catalog for tie-breaking only
    assert value() == {"a": 1.5, "b": 2.5} and catalog.quote("b").value is None
    assert FeedCatalog(LocalCatalog(tmp_path), None).get("b").value_divine == 2.5


@pytest.mark.parametrize(("age", "used"), [(timedelta(days=7), 9.0), (timedelta(days=7, microseconds=1), 1.5)])
def test_frozen_value_of_the_feed_counts_up_to_exactly_seven_days(tmp_path, clock, age, used):
    """The reader's limit is unchanged: at exactly 7 days the feed quote applies; an instant later, use the cached catalog."""
    catalog = FeedCatalog(write(tmp_path, [row("a", 1.5, NOW)], ALDUR, NOW))
    catalog.apply(feed([("exchange:a", 9.0, NOW - age)], ALDUR, NOW))
    assert catalog.get("a").value_divine == used


def test_exalted_value_of_the_reading_uses_the_rate_of_the_swap(tmp_path, clock):
    catalog = FeedCatalog(write(tmp_path, [row("b", 2.0, NOW)], ALDUR, NOW, rate=500.0))
    assert catalog.get("b").value_exalted == 1000.0
    catalog.apply(feed([("exchange:b", 3.0, NOW)], ALDUR, NOW, rate=400.0))
    assert catalog.get("b").value_exalted == 1200.0
    clock.at = NOW + EIGHT
    assert catalog.get("b").value_exalted == 1200.0 and catalog.snapshot().exalted_per_divine == 0.0
    catalog.use_league("Forbidden Rites")
    assert catalog.get("b").value_exalted == 0.0


def _cells(catalog, quotes):
    arts = {n: Art(f"Uncut Skill Gem (Level {n})", True, "Gem", None, f"exchange:uncut-skill-gem-{n}") for n in (1, 20)}
    arts |= {n: Art(f"Flux (Level {n})", True, "Currency", None, f"flux-{n}") for n in (2, 3)}

    class Cells(MoneyCells):
        money = SimpleNamespace(by_name={art.name: art for art in arts.values()})
        money_prices = MoneyPrices(quotes)

        @staticmethod
        def currency_value(key):  # as in engine_reading
            item = catalog.get(key)
            return item.value_divine if item else None

    return Cells(), arts


def test_money_reader_family_is_decided_at_the_swap_too(tmp_path, clock, monkeypatch):
    """Uncut gem and Flux in the monetary reader: the member without a Roman numeral is decided by exchange, feed, or catalog price."""
    quotes = feed([("exchange:uncut-skill-gem-1", 0.78, NOW), ("exchange:uncut-skill-gem-20", 0.0016, NOW)], ALDUR, NOW)
    catalog = FeedCatalog(write(tmp_path, [row("flux-2", 2.67, NOW), row("flux-3", 0.04, NOW)], at=NOW))
    monkeypatch.setattr("truediv.money_variants.read_level", lambda cell: None)

    def resolver(cells, arts):
        found = VariantResolver.__new__(VariantResolver)
        found.family = {name: members for members in ({1: arts[1].name, 20: arts[20].name},
                                                      {2: arts[2].name, 3: arts[3].name}) for name in members.values()}
        found.price = cells._money_value
        return lambda: (found.resolve(arts[1].name, None), found.resolve(arts[2].name, None))

    cells, arts = _cells(catalog, quotes)
    read = resolver(cells, arts)
    for days in (0, 8, 400, -400):
        clock.at = NOW + timedelta(days=days)
        assert read() == (arts[20].name, arts[3].name), days
    assert cells.money_prices.value(arts[20]) == 0.0 and cells.money_prices.tie(arts[20]) == 0.0016
    clock.at = NOW + EIGHT  # switched after expiry: no price, so use lowest level, as before this rule
    stale, arts = _cells(FeedCatalog(LocalCatalog(tmp_path)), quotes)
    assert resolver(stale, arts)() == (arts[1].name, arts[2].name)


def test_money_reader_keeps_missing_and_zero_distinct_at_the_tie(clock, monkeypatch):
    low, high = "Uncut Skill Gem (Level 1)", "Uncut Skill Gem (Level 20)"
    arts = {name: Art(name, True, "Gem", None, key) for name, key in
            ((low, "exchange:uncut-skill-gem-1"), (high, "exchange:uncut-skill-gem-20"))}
    reader = MoneyCells()
    reader.money = SimpleNamespace(by_name=arts)
    reader.currency_value = lambda key: None
    reader.money_prices = MoneyPrices(feed([("exchange:uncut-skill-gem-20", 0.0, NOW)], ALDUR, NOW))
    monkeypatch.setattr("truediv.money_variants.read_level", lambda cell: None)
    resolver = VariantResolver.__new__(VariantResolver)
    resolver.family = {name: {1: low, 20: high} for name in arts}
    resolver.price = reader._money_value
    assert reader._money_value(low) is None and reader._money_value(high) == 0.0
    assert resolver.resolve(low, None) == high


def test_choosing_a_league_forgets_what_was_read_without_it(tmp_path, clock):
    """A cell without Roman numeral read before selection was returned from pixel cache with a member chosen without
    any price (or with another league's price), and the value came from that member."""
    _flux(tmp_path, {2: 2.67, 3: 0.04}, NOW - timedelta(days=30))  # expired bundled catalog, like on a new PC
    catalog = FeedCatalog(LocalCatalog(tmp_path), None)
    motor = ReadingMixin()
    motor.reader, motor.unique_reader = InventoryReader(catalog, VisionConfig()), None
    assert {(r, c): i for r, c, i, *_ in _picture(motor.reader, CELLS)}[(1, 4)] == "flux-2"
    catalog.use_league(ALDUR)
    catalog.apply(feed([("exchange:flux-2", 5.0, NOW), ("exchange:flux-3", 0.02, NOW)], ALDUR, NOW))
    assert {(r, c): i for r, c, i, *_ in _picture(motor.reader, CELLS)}[(1, 4)] == "flux-2"  # from cache: the old decision
    motor.unique_reader = SimpleNamespace(_money_cache=PixelLRU(4))
    motor.unique_reader._money_cache.put(b"x", "leitura sem liga")
    motor._forget_readings()
    assert {(r, c): i for r, c, i, *_ in _picture(motor.reader, CELLS)}[(1, 4)] == "flux-3"
    assert len(motor.unique_reader._money_cache) == 0


def test_reader_prices_expire_at_the_moment_of_use(clock):
    payload = feed([("unique:a", 2.0, NOW), ("unique:b", 1.0, NOW - timedelta(days=5)), ("tablet:x", 0.5, NOW)], at=NOW)
    uniques = UniquePrices(payload, {"unique:a": "Ring", "unique:b": "Amulet"})
    money = MoneyPrices(payload, {"tablet:x": "Breach Tablet"})
    tablet = Art("Breach Tablet", True, "Tablet", None, "tablet:x")
    piece = Piece(Footprint(0, 0, 1, 1), ("Ring", "Amulet"), UNIQUE_MIN + 0.3)
    assert uniques.value(piece) == 1.0 and money.value(tablet) == 0.5 and uniques.by_name == {"Ring": 2.0, "Amulet": 1.0}
    clock.at = NOW + timedelta(days=3)
    # When two names are uncertain, choose the cheaper one. Its quote expired, and the more expensive one does not replace it.
    assert uniques.value(piece) is None and uniques.by_name == {"Ring": 2.0}
    assert uniques.value(Piece(Footprint(0, 0, 1, 1), ("Ring",), UNIQUE_MIN + 0.3)) == 2.0
    clock.at = NOW + EIGHT
    assert uniques.by_name == {} and money.value(tablet) == 0.0 and money.tie(tablet) == 0.5


def test_confidence_marks_what_expired_instead_of_calling_it_firm(tmp_path, clock):
    catalog = FeedCatalog(write(tmp_path, [row("divine", 1.0, NOW), row("chaos", 0.13, NOW)], at=NOW))
    from truediv.payloads import Payloads
    from truediv.quote_book import QuoteBook

    book = QuoteBook(catalog)
    clock.at = NOW + EIGHT
    loot = {"divine": book.stamp("divine", 2, 1.0, 1.0, "ninja"), "chaos": book.stamp("chaos", 9, 0.0, 0.0, "ninja")}
    seal = confidence(Payloads(catalog).items(loot))
    assert seal["level"] == "approx" and seal["loot_divine"] == 2.0
    assert seal["reasons"] == [{
        "code": "unpriced", "count": 1,
        "items": [{"id": "chaos", "name": "Chaos", "quantity": 9}],
    }]


def test_reading_time_has_no_hidden_zero_price(tmp_path, clock):
    """A stack quoted at 0 has a price; an expired one does not. Both come from the reader with value 0."""
    catalog = FeedCatalog(write(tmp_path, [row("scrap", 0.0, NOW), row("chaos", 0.13, NOW - EIGHT)], at=NOW))
    from truediv.quote_book import QuoteBook

    book = QuoteBook(catalog)
    scrap, chaos = (book.stamp(key, 5, catalog.get(key).value_divine, 0.0, "ninja") for key in ("scrap", "chaos"))
    assert isinstance(scrap, Stack) and (scrap.unpriced, scrap.lots[0].unit) == (0, 0.0)
    assert (chaos.unpriced, chaos.lots[0].unit) == (5, None)
    assert datetime.fromisoformat(scrap.lots[0].quoted_at).astimezone(UTC) == NOW


def test_each_kind_of_expiry_refreshes_the_screen_once_and_the_log_speaks_once(tmp_path, monkeypatch, clock):
    store = RunStore(tmp_path / "t.db")
    desk, logs, wall = CommunityDesk(store, None, lambda: ALDUR), [], [0.0]
    monkeypatch.setattr(price_cycle.time, "monotonic", lambda: wall[0])
    rows = [row("a", 1.0, NOW), row("b", 1.0, NOW - timedelta(days=2))]
    catalog = FeedCatalog(write(tmp_path / "c", rows, at=NOW - timedelta(days=1)))
    desk.pricing.moment = catalog.moment
    desk.pricing.set_quotes({}, NOW - timedelta(days=1))
    cycle = PriceCycle(catalog, SimpleNamespace(), desk, None, None, None, lambda text, **_: logs.append(text))

    def after(wait=price_cycle.AGE_SECONDS, **delta):
        clock.at = NOW + timedelta(**delta)
        wall[0] += wait
        cycle.tick(in_map=False)
        return cycle.version, catalog.validity()["state"], cycle.status()["community_expired"]

    assert after() == (0, "ok", False)
    assert after(days=5, hours=1) == (1, "partial", False)  # `b` expired
    assert after(days=5, hours=2) == (1, "partial", False)  # nothing changed
    assert after(days=6, hours=1) == (2, "partial", False)  # only the rate expired
    assert after(wait=1.0, days=7, hours=1) == (2, "expired", False)  # `a` expired, but the next check is not due yet
    assert after(days=7, hours=1) == (3, "expired", False) and len(logs) == 1
    assert after(days=13, hours=1) == (4, "expired", True) and len(logs) == 1  # community only: 14 days, and silent
    store.close()


def test_only_the_count_of_expired_quotes_changing_is_enough(tmp_path, monkeypatch, clock):
    store = RunStore(tmp_path / "t.db")
    wall = [0.0]
    monkeypatch.setattr(price_cycle.time, "monotonic", lambda: wall[0])
    rows = [row(f"i{n}", 1.0, NOW - timedelta(days=n)) for n in range(4)]
    catalog = FeedCatalog(write(tmp_path / "c", rows, at=NOW))
    cycle = PriceCycle(catalog, SimpleNamespace(), CommunityDesk(store, None, lambda: ALDUR), None, None, None,
                       lambda *_, **__: None)
    versions = []
    for days in (0, 4, 5, 6):  # ok → partial → partial → partial, with one more expired each time
        clock.at = NOW + timedelta(days=days, hours=1)
        wall[0] += price_cycle.AGE_SECONDS
        cycle.tick(in_map=False)
        versions.append((cycle.version, catalog.validity()["expired"]))
    assert versions == [(0, 0), (1, 1), (2, 2), (3, 3)]
    store.close()
