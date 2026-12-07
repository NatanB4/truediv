"""Low/mid/high range: formula, GGG Currency Exchange (cache and failure), and both downloads."""

from datetime import UTC, datetime
import json
import subprocess
import sys
from urllib.error import HTTPError, URLError

import pytest

from truediv.currency_exchange import EXCHANGE_URL, HOUR, NAMES_URL, CurrencyExchange
from truediv.feed_catalog import ItemQuote
from truediv.price_feed import refresh
from truediv.price_range import (
    DIVINE_ID, EXALTED_ID, SOURCE_CONFIDENCE, SOURCE_EXCHANGE, ExchangeRange, confidence_range,
    exchange_ranges, volatility, widen,
)
from truediv.price_server import application
from truediv.quote_ranges import ExchangeFeed, QuoteRanges
from tests.test_price_feed import Market, request

ALCH = "Metadata/Items/Currency/CurrencyUpgradeToRare"
CHAOS = "Metadata/Items/Currency/CurrencyRerollRare"
NAMES = {DIVINE_ID: {"name": "Divine Orb"}, EXALTED_ID: {"name": "Exalted Orb"},
         ALCH: {"name": "Orb of Alchemy"}, CHAOS: {"name": "Chaos Orb"}}
NOW = 1_795_600_000 + 1800  # middle of an hour


def market(item, reference, low, high, volume, league="First League"):
    """`low`/`high`: item price in reference currency. `volume`: reference currency traded."""
    return {"league": league, "market_id": f"{item}|{reference}", "market_pair": [item, reference],
            "volume_traded": {item: 1, reference: volume},
            "lowest_ratio": {item: 1, reference: low}, "highest_ratio": {item: 1, reference: high},
            "lowest_stock": {}, "highest_stock": {}}


# --- formula -----------------------------------------------------------------------------------

@pytest.mark.parametrize("listings, width", [(25, 0.10), (20, 0.10), (19, 0.25), (5, 0.25), (4, 0.40), (0, 0.40)])
def test_confidence_width_by_listings(listings, width):
    assert confidence_range(10.0, listing_count=listings) == pytest.approx((10 * (1 - width), 10 * (1 + width)))


@pytest.mark.parametrize("volume, width", [(80, 0.05), (10, 0.10), (1, 0.20), (0.1, 0.35), (0, 0.35), (None, 0.25)])
def test_confidence_width_by_volume(volume, width):
    assert confidence_range(2.0, volume_divine=volume) == pytest.approx((2 * (1 - width), 2 * (1 + width)))


def test_volatility_widens_and_is_capped():
    assert volatility(None) == 0 and volatility({"data": []}) == 0
    # r = [1, 1.2, 0.9, 1.0]: (1.2 - 0.9) / (2 * 1.0) = 0.15
    assert volatility({"data": [20, None, -10, 0]}) == pytest.approx(0.15)
    low, high = confidence_range(1.0, listing_count=30, sparkline={"data": [20, -10, 0]})
    assert (low, high) == pytest.approx((0.75, 1.25))  # 10% + 15%
    assert volatility({"data": [900, 0]}) == 0.5
    assert confidence_range(1.0, listing_count=1, sparkline={"data": [900, 0]}) == pytest.approx((0.25, 1.75))
    assert confidence_range(0, listing_count=30) is None


def test_exchange_ranges_are_weighted_by_traded_value():
    rate = 500.0  # exalted per divine
    hours = [
        [market(ALCH, DIVINE_ID, 0.004, 0.006, 3), market(CHAOS, EXALTED_ID, 50, 60, 1000)],
        [market(ALCH, EXALTED_ID, 1.0, 1.5, 500), market(ALCH, DIVINE_ID, 0.01, 0.01, 0)],  # exclude volume 0
    ]
    found = exchange_ranges(hours, rate)
    alch = found[ALCH]
    # weights in divine: 3 (hour 1) and 500/500 = 1 (hour 2, against exalted)
    assert alch.low == pytest.approx((0.004 * 3 + 0.002 * 1) / 4)
    assert alch.high == pytest.approx((0.006 * 3 + 0.003 * 1) / 4)
    assert (alch.volume_divine, alch.hours) == (pytest.approx(4.0), 2)
    assert found[CHAOS].low == pytest.approx(0.1) and found[CHAOS].high == pytest.approx(0.12)
    assert exchange_ranges(hours, 0) == {}
    assert DIVINE_ID not in exchange_ranges([[market(DIVINE_ID, EXALTED_ID, 500, 520, 100)]], rate)


def test_widen_only_widens_and_rejects_far_markets():
    confidence = (0.95, 1.05)
    assert widen(1.0, confidence, None) == (0.95, 1.05, SOURCE_CONFIDENCE)
    assert widen(1.0, confidence, ExchangeRange(0.8, 1.3, 5, 3)) == (0.8, 1.3, SOURCE_EXCHANGE)
    assert widen(1.0, confidence, ExchangeRange(0.99, 1.01, 5, 3)) == (0.95, 1.05, SOURCE_EXCHANGE)
    assert widen(1.0, confidence, ExchangeRange(0.3, 3.5, 5, 3)) == (0.5, 2.0, SOURCE_EXCHANGE)  # capped at 2x
    assert widen(1.0, confidence, ExchangeRange(4.0, 6.0, 5, 3))[2] == SOURCE_CONFIDENCE  # discarded


# --- download and cache ------------------------------------------------------------------------

class FakeGet:
    """Responses by URL, no network. Hour without a response = 404 (not published yet)."""

    def __init__(self, hours: dict[int, list[dict]], fail: Exception | None = None):
        self.hours, self.fail, self.calls, self.etags = hours, fail, [], []

    def __call__(self, url, max_bytes, *, etag=None):
        self.calls.append(url)
        if self.fail:
            raise self.fail
        if url == NAMES_URL:
            self.etags.append(etag)
            return (None, etag) if etag else (NAMES, '"names-1"')
        hour = int(url.rsplit("/", 1)[1])
        if hour not in self.hours:
            raise HTTPError(url, 404, "Not Found", {}, None)
        return {"next_change_id": hour + HOUR, "markets": self.hours[hour]}, None


def hour_ids(now=NOW, count=6):
    current = now // HOUR * HOUR
    return [current - HOUR * back for back in range(count, 0, -1)]


def test_cache_downloads_each_hour_once_and_names_daily(tmp_path):
    clock = [NOW]
    hours = {h: [market(ALCH, DIVINE_ID, 0.004, 0.006, 3), market(ALCH, DIVINE_ID, 0.004, 0.006, 3, "Other")]
             for h in hour_ids()[1:]}  # oldest hour does not exist (404)
    get = FakeGet(hours)
    exchange = CurrencyExchange(tmp_path, get, lambda: clock[0])
    assert exchange.sync()
    assert len(get.calls) == 7 and get.calls[-1] == NAMES_URL  # 6 hours + names
    assert EXCHANGE_URL.format(hour=hour_ids()[0]) in get.calls
    found = exchange.ranges("First League", 500)
    assert found["Orb of Alchemy"].low == pytest.approx(0.004) and found["Orb of Alchemy"].hours == 5
    assert exchange.status()["hours_cached"] == 5 and exchange.status()["last_error"] is None

    get.calls.clear()
    assert not exchange.sync() and get.calls == []  # same hour: no requests

    clock[0] += HOUR  # next hour: try only the missing and just-closed hours, with names from cache
    hours[hour_ids(clock[0])[-1]] = [market(ALCH, DIVINE_ID, 0.004, 0.006, 3)]
    fresh = CurrencyExchange(tmp_path, get, lambda: clock[0])  # disk cache works across runs
    assert fresh.sync()
    assert NAMES_URL not in get.calls
    assert get.calls == [EXCHANGE_URL.format(hour=hour_ids(clock[0])[-1])]

    clock[0] += 25 * HOUR  # expired names: revalidate with ETag; old hours come from disk
    fresh.sync()
    assert get.etags[-1] == '"names-1"'
    cached = {p.name for p in (tmp_path / "currency_exchange").glob("*.json")}
    assert cached == {"names.json"}


def test_network_failure_keeps_going_without_range(tmp_path):
    exchange = CurrencyExchange(tmp_path, FakeGet({}, URLError("offline")), lambda: NOW)
    assert not exchange.sync()
    assert exchange.status()["last_error"] == "URLError"
    assert exchange("First League", 500) == {}
    blocked = CurrencyExchange(tmp_path / "b", FakeGet({}, HTTPError("u", 403, "Forbidden", {}, None)), lambda: NOW)
    assert blocked("First League", 500) == {} and blocked.status()["last_error"] == "HTTP 403"


# --- server -----------------------------------------------------------------------------------

def published(directory):
    return {q["item_id"]: q for q in json.loads((directory / "prices.json").read_bytes())["quotes"].values()}


@pytest.mark.usefixtures("feed_market_clock")
def test_server_publishes_confidence_and_exchange_ranges(tmp_path):
    hours = {h: [market(EXALTED_ID, DIVINE_ID, 0.008, 0.013, 10)] for h in hour_ids()}
    exchange = CurrencyExchange(tmp_path, FakeGet(hours), lambda: NOW)
    refresh(Market(), "auto", tmp_path, exchange=exchange)  # Exalted = 0.01 div, unique with 4 listings
    quotes = published(tmp_path)
    exalted = quotes["exchange:exalted"]
    assert exalted["value_divine"] == pytest.approx(0.01)  # the average does not change
    assert (exalted["low_divine"], exalted["high_divine"]) == pytest.approx((0.0075, 0.013))  # ±25% vs GGG
    assert exalted["range_source"] == SOURCE_EXCHANGE
    assert "volume_divine" not in exalted  # Keep the unnamed price response compatible with 1.1.11.
    named = json.loads(request(application(tmp_path), "/prices.json", query="league=First+League")[2])
    assert next(row for row in named["quotes"].values() if row["item_id"] == "exchange:exalted")["volume_divine"] == 60
    unique = next(q for q in quotes.values() if q["item_id"].startswith("unique:"))
    assert unique["range_source"] == SOURCE_CONFIDENCE
    assert unique["listing_count"] == 4
    assert unique["low_divine"] == pytest.approx(unique["value_divine"] * 0.6)  # < 5 listings: ±40%
    status = json.loads(request(application(tmp_path, dict, exchange=exchange.status), "/status.json")[2])
    assert status["currency_exchange"]["hours_cached"] == 6


@pytest.mark.usefixtures("feed_market_clock")
def test_server_without_exchange_still_publishes(tmp_path):
    exchange = CurrencyExchange(tmp_path, FakeGet({}, URLError("blocked")), lambda: NOW)
    refresh(Market(), "auto", tmp_path, exchange=exchange)
    exalted = published(tmp_path)["exchange:exalted"]
    assert exalted["range_source"] == SOURCE_CONFIDENCE  # no volume in the fixture: ±25%
    assert (exalted["low_divine"], exalted["high_divine"]) == pytest.approx((0.0075, 0.0125))

    def broken(league, rate):
        raise OSError("disk")
    refresh(Market(), "auto", tmp_path / "x", exchange=broken)
    assert published(tmp_path / "x")["exchange:exalted"]["range_source"] == SOURCE_CONFIDENCE


# --- app ----------------------------------------------------------------------------------------

def snapshot(source=SOURCE_CONFIDENCE):
    return {"league": "First League", "quotes": {
        "a": {"item_id": "exchange:exalted", "value_divine": 0.01, "low_divine": 0.009, "high_divine": 0.011,
              "range_source": source},
        "b": {"item_id": "unique:Ring", "value_divine": 2.0, "low_divine": 1.2, "high_divine": 2.8,
              "range_source": SOURCE_CONFIDENCE},
        "c": {"item_id": "unique:Ring", "value_divine": 9.0, "low_divine": 8.0, "high_divine": 10.0,
              "range_source": SOURCE_CONFIDENCE},
        "d": {"item_id": "exchange:old", "value_divine": 1.0},  # old server: no range
    }}


def test_app_applies_server_range_as_ratio_of_its_own_mid():
    ranges = QuoteRanges()
    ranges.set_feed(snapshot())
    # Selected row's range (±40%) applied to the value used.
    assert ranges.describe("unique:Ring", "Ring", ItemQuote(2.5, "ninja", feed_key="b")) == pytest.approx(
        {"low": 1.5, "mid": 2.5, "high": 3.5, "range_source": SOURCE_CONFIDENCE})
    assert ranges.describe("exalted", "Exalted Orb", ItemQuote(0.01, "ninja", feed_key="a"))["low"] == pytest.approx(0.009)
    assert ranges.describe("old", "Old", ItemQuote(1.0, "ninja", feed_key="d")) == {
        "low": None, "mid": 1.0, "high": None, "range_source": None}
    assert ranges.describe("exalted", "Exalted Orb", ItemQuote(None, "none"))["mid"] is None


def test_app_downloads_exchange_only_when_server_has_none(tmp_path):
    ranges = QuoteRanges()
    ranges.set_feed(snapshot(SOURCE_EXCHANGE))
    get = FakeGet({h: [market(EXALTED_ID, DIVINE_ID, 0.007, 0.014, 10)] for h in hour_ids()})
    feed = ExchangeFeed(CurrencyExchange(tmp_path, get, lambda: NOW))
    feed.needed, feed.league, feed.rate = ranges.needed, lambda: "First League", lambda: 500.0
    feed.poll()
    assert get.calls == [] and feed.take() is None  # server already provided GGG's range

    ranges.set_feed(snapshot())  # server blocked: confidence only
    feed.poll()
    league, found = feed.take()
    assert len(get.calls) == 7 and league == "First League"
    ranges.set_exchange(league, found)
    exalted = ranges.describe("exalted", "Exalted Orb", ItemQuote(0.01, "ninja", feed_key="a"))
    assert (exalted["low"], exalted["high"], exalted["range_source"]) == pytest.approx((0.007, 0.014, SOURCE_EXCHANGE))
    # unique does not use GGG range, even with the same name
    assert ranges.describe("unique:Ring", "Exalted Orb", ItemQuote(2.0, "ninja", feed_key="b"))["range_source"] == SOURCE_CONFIDENCE
    get.calls.clear()
    feed.poll()
    assert get.calls == [] and feed.take() is None  # 1x per hour


def test_app_exchange_failure_keeps_server_range(tmp_path):
    ranges = QuoteRanges()
    ranges.set_feed(snapshot())
    feed = ExchangeFeed(CurrencyExchange(tmp_path, FakeGet({}, URLError("offline")), lambda: NOW))
    feed.needed, feed.league, feed.rate = ranges.needed, lambda: "First League", lambda: 500.0
    feed.poll()
    assert feed.take() is None
    assert ranges.describe("exalted", "Exalted Orb", ItemQuote(0.01, "ninja", feed_key="a"))["range_source"] == SOURCE_CONFIDENCE


def test_payload_rows_carry_the_range_recorded_with_the_stack_and_profit_uses_used_value():
    from truediv.contracts import PriceSnapshot
    from truediv.payloads import Payloads
    from truediv.quote_book import QuoteBook
    from truediv.runs import Stack

    at = datetime.fromtimestamp(NOW, UTC)

    class Catalog:
        def get(self, key):
            return None

        def quote(self, key):
            return None

        def snapshot(self):
            return PriceSnapshot("First League", "2026-11-27T12:00:00+00:00", 500.0, "poe.ninja")

        def moment(self):
            return at

    payload = snapshot()
    payload["quotes"]["a"]["fetched_at"] = at.isoformat()
    payload["quotes"]["a"]["volume_divine"] = 0.49
    ranges = QuoteRanges()
    ranges.set_feed(payload)
    book = QuoteBook(Catalog(), ranges=ranges.describe)
    book.set_feed(payload)
    stack = book.stamp("exalted", 10, 0.01, 0.012, "community")  # value used: community; range around poe.ninja
    payloads = Payloads(Catalog())
    row = payloads.items({"exalted": stack})[0]
    assert row["total"] == pytest.approx(0.12)  # use the (community) value, rather than the range
    assert (row["low"], row["mid"], row["high"]) == pytest.approx((0.009, 0.01, 0.011))
    assert row["range_source"] == SOURCE_CONFIDENCE
    assert row["reason"] == "outside_range"
    restored = book.stamp("exalted", 10, 0.01, 0.01, "ninja")
    from truediv.quotes import stack_from_json, stack_json
    restored = stack_from_json(stack_json(restored))
    assert payloads.items({"exalted": restored})[0]["reason"] == "low_volume"
    # Today's range changes. The row keeps the one saved with the read (L7).
    ranges.set_feed({"league": "First League", "quotes": {}})
    assert payloads.items({"exalted": stack})[0]["low"] == pytest.approx(0.009)
    assert payloads.items({"exalted": Stack(10, 0.012)})[0]["low"] is None  # old stack: no invented range


def test_server_imports_without_vision_dependencies():
    code = (
        "import sys\n"
        "class Block:\n"
        "    def find_spec(self, name, path=None, target=None):\n"
        "        if name.split('.')[0] in {'numpy', 'cv2', 'PIL'}:\n"
        "            raise ImportError(name)\n"
        "sys.meta_path.insert(0, Block())\n"
        "import truediv.price_server, truediv.currency_exchange, truediv.price_range\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True)
