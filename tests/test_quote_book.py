"""Which quote each stack's value came from (L7): the stamp added by `Pricing.reprice`."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from truediv import quote_age
from truediv.community import CommunityQuote, Pricing
from truediv.contracts import CatalogItem, PriceSnapshot
from truediv.engine import Engine
from truediv.payloads import Payloads
from truediv.price_client import NO_QUOTE, FeedCatalog, ItemQuote
from truediv.quote_book import QuoteBook
from truediv.quote_ranges import QuoteRanges
from truediv.quotes import Lot, Stack, describe
from truediv.store import RunStore


def test_effective_quote_uses_community_value_and_keeps_divines_across_exchange_rate_updates(book):
    pricing = Pricing("community", lambda: NAMES)
    pricing.set_quotes({"exchange:chaos": CommunityQuote(0.09, 12, 0.08, 0.1, 0.07, False, False)})
    first = book.effective_quote("chaos", pricing)
    assert (first.source, first.unit, first.rate) == ("community", 0.09, 400.0)
    later = snapshot() | {"exalted_per_divine": 90.0}
    book.catalog.apply(later)
    book.set_feed(later)
    same = book.effective_quote("chaos", pricing)
    assert (same.source, same.unit, same.rate) == ("community", 0.09, 90.0)
    pricing.set_quotes({"exchange:chaos": CommunityQuote(0.08, 12, 0.08, 0.1, 0.07, False, False)})
    assert book.effective_quote("chaos", pricing).unit == 0.08
    pricing.mode = "ninja"
    assert book.effective_quote("chaos", pricing).source == "ninja"

NOW = datetime.now(UTC)
AT = NOW.isoformat()
EARLIER = (NOW - timedelta(hours=5)).isoformat()
EXPIRED = (NOW - timedelta(days=8)).isoformat()
CACHED = (NOW - timedelta(days=2)).isoformat()  # cached catalog date
NAMES = {"unique:ring-a": "Ring", "unique:ring-b": "Ring", "tablet:breach-rare": "Breach Precursor Tablet",
         "waystone:t15": "Waystone (Tier 15)"}


class Local:
    def snapshot(self):
        return PriceSnapshot("Runes of Aldur", CACHED, 500.0, "poe.ninja")

    def items(self):
        return [CatalogItem("chaos", "Chaos Orb", "Currency", Path("c.png"), 0.13, 65.0),
                CatalogItem("mirror-shard", "Mirror Shard", "Currency", Path("m.png"), 0.0, 0.0)]


def quote(item_id, value, at=AT, **extra):
    return {"item_id": item_id, "value_divine": value, "fetched_at": at, "variant": None, "corrupted": False, **extra}


def snapshot():
    return {"schema_version": 1, "league": "Runes of Aldur", "source": "poe.ninja", "fetched_at": AT,
            "exalted_per_divine": 400.0, "rate_fetched_at": AT, "quotes": {
                "chaos": quote("exchange:chaos", 0.07, low_divine=0.063, high_divine=0.077,
                               range_source="ninja_confidence"),
                "ring-a": quote("unique:ring-a", 2.0, EARLIER),
                "ring-b": quote("unique:ring-b", 9.0),
                "ring-corrupted": quote("unique:ring-a", 0.5) | {"corrupted": True},
                "tablet": quote("tablet:breach-rare", 0.12),
                "gem": quote("exchange:uncut-skill-gem-20", 8.0),
                "siphoner": quote("exchange:vaal-siphoner", 1.5),
                "expired": quote("exchange:old-thing", 3.0, EXPIRED),
                "worthless": quote("exchange:scrap", 0.0),
                "manual": quote("waystone:t15", 0.3) | {"source": "manual"},
                "broken": {"item_id": "exchange:x", "value_divine": "caro", "fetched_at": AT},
            }}


@pytest.fixture
def book():
    catalog = FeedCatalog(Local())
    payload = snapshot()
    catalog.apply(payload)
    ranges = QuoteRanges()
    ranges.set_feed(payload)
    found = QuoteBook(catalog, lambda: NAMES, ranges=ranges.describe, community_at=lambda: EARLIER)
    found.set_feed(payload)
    return found


@pytest.mark.parametrize("bounds", [{}, {"low": 0.06}, {"low": float("nan"), "high": 0.08},
                                    {"low": 0.06, "high": float("inf")}])
def test_fresh_market_quote_with_missing_or_invalid_band_is_uncertain(book, bounds):
    book.ranges = lambda *args: bounds
    stack = book.stamp("chaos", 1, 0.07, 0.07, "ninja")
    assert describe(stack)["reason"] == "range_unknown"
    assert stack.lots[0].low is None and stack.lots[0].high is None


def test_confirmations_lapse_when_offline_fallback_switches_with_unchanged_counts(book, tmp_path, monkeypatch):
    moment = NOW
    monkeypatch.setattr(quote_age, "now", lambda: moment)
    payload = snapshot()
    edge = NOW - quote_age.MAX_QUOTE_AGE + timedelta(seconds=1)
    payload["quotes"]["chaos"]["fetched_at"] = edge.isoformat()
    book.catalog.apply(payload)
    book.set_feed(payload)
    book.ranges = lambda *args: {"low": 0.01, "high": 0.5}
    pricing = Pricing("ninja", lambda: NAMES)
    league = book.catalog.snapshot().league
    with_store = RunStore(tmp_path / "runs.db")
    try:
        payloads = Payloads(book.catalog)
        payloads.attach_price_reliability(with_store, lambda scope: book.effective_quote(scope[1], pricing))
        service = payloads.price_reliability
        engine = SimpleNamespace(payloads=payloads, catalog=book.catalog, community=pricing,
                                 prices=SimpleNamespace(version=1), db_quiet=lambda: False)

        def confirm(source, unit):
            lot = book.effective_quote("chaos", pricing)
            assert (lot.source, lot.unit) == (source, unit)
            message = {"league": league, "item_id": "chaos", "source": source, "unit": unit}
            assert service.handle("price_confirm", message)["type"] == "price_reliability"

        def counts():
            validity = book.catalog.validity()
            return tuple(validity[key] for key in ("valid", "expired", "missing", "unverified"))

        Engine._observe_price_reliability(engine)
        confirm("ninja", 0.07)
        before = counts()
        moment += timedelta(seconds=2)
        assert counts() == before
        Engine._observe_price_reliability(engine)
        assert service.confirmed(league, "chaos") is None

        confirm("catalog", 0.13)
        moment = NOW
        assert counts() == before
        Engine._observe_price_reliability(engine)
        assert service.confirmed(league, "chaos") is None
    finally:
        with_store.close()


def test_catalog_currency_gets_the_feed_quote_its_date_the_rate_and_the_range(book):
    stack = book.stamp("chaos", 10, 0.07, 0.07, "ninja")
    assert stack.lots == (Lot(10, 0.07, "ninja", AT, 400.0, pytest.approx(0.063), pytest.approx(0.077),
                              "ninja_confidence"),)
    assert stack.value == pytest.approx(0.7) and stack.unpriced == 0


def test_item_without_any_quote_is_stamped_as_no_quote_not_as_zero(book):
    """price_client.py gave an unpriced item 0.0 and silently added 0."""
    assert book.origin("mirror-shard", 0.0) == NO_QUOTE
    stack = book.stamp("mirror-shard", 3, 0.0, 0.0, "ninja")
    assert stack.unpriced == 3 and stack.value == 0.0 and stack.lots == (Lot(3, None, "none", None, 400.0),)
    assert book.stamp("unique:Unknown Thing", 1, 0.0, 0.0, "ninja").unpriced == 1
    assert book.stamp("exchange:old-thing", 1, 0.0, 0.0, "ninja").unpriced == 1  # expired quotes do not count
    # Quoted 0 in the feed is a price: add 0 to the sum and do not count it as unpriced.
    scrap = book.stamp("exchange:scrap", 5, 0.0, 0.0, "ninja")
    assert scrap.unpriced == 0 and scrap.lots[0].unit == 0.0 and scrap.lots[0].quoted_at == AT


def test_unique_and_extra_items_find_the_quote_the_reader_used(book):
    # unique: the reader uses the lowest uncorrupted quote among bases with the same name
    ring = book.stamp("unique:Ring", 1, 2.0, 2.0, "ninja")
    assert (ring.lots[0].unit, ring.lots[0].quoted_at, ring.lots[0].source) == (2.0, EARLIER, "ninja")
    tablet = book.stamp("tablet:Breach Precursor Tablet", 2, 0.12, 0.12, "ninja")
    assert (tablet.lots[0].quoted_at, tablet.value) == (AT, pytest.approx(0.24))
    # monetary item quoted by name on the exchange route (`money_reader.exchange_id`) and official art with the feed ID
    assert book.origin("money:Vaal Siphoner", 1.5) == ItemQuote(1.5, "ninja", AT)
    assert book.origin("exchange:uncut-skill-gem-20", 8.0) == ItemQuote(8.0, "ninja", AT)
    assert book.origin("waystone:Waystone (Tier 15)", 0.3) == ItemQuote(0.3, "manual", AT)  # fixed price from the extra catalog
    # the reader found no price (0) even though a quote exists: 0 does not become a price on its own
    assert book.origin("unique:Ring", 0.0) == NO_QUOTE
    # value the ledger cannot find in the snapshot: keep the source without guessing the date
    assert book.origin("unique:Lost", 1.5) == ItemQuote(1.5, "ninja", None)


def test_community_value_records_both_the_used_price_and_the_ninja_one(book):
    stack = book.stamp("chaos", 10, 0.07, 0.09, "community")
    lot = stack.lots[0]
    assert (lot.unit, lot.source, lot.quoted_at, lot.ninja, lot.rate) == (0.09, "community", EARLIER, 0.07, 400.0)
    assert (lot.low, lot.high) == (pytest.approx(0.063), pytest.approx(0.077))  # range around poe.ninja
    only = book.stamp("unique:Unknown Thing", 1, 0.0, 3.0, "community_only")
    assert (only.lots[0].unit, only.lots[0].ninja, only.unpriced) == (3.0, None, 0)


def test_local_catalog_value_is_stamped_as_cache_with_its_own_date():
    catalog = FeedCatalog(Local())  # no feed snapshot (offline mode): use the cached catalog
    stack = QuoteBook(catalog).stamp("chaos", 4, 0.13, 0.13, "ninja")
    assert stack.lots == (Lot(4, 0.13, "catalog", CACHED, 500.0, range_unknown=True),)
    other = FeedCatalog(Local(), "Forbidden Rites")  # different league, no snapshot: nothing is quoted
    gone = QuoteBook(other).stamp("chaos", 4, 0.0, 0.0, "ninja")
    assert gone.unpriced == 4 and gone.lots[0].rate is None


def test_reprice_stamps_every_reading_and_the_row_shows_what_was_recorded(book):
    pricing = Pricing("community", lambda: NAMES)
    pricing.set_quotes({"exchange:chaos": CommunityQuote(0.09, 12, 0.08, 0.1, 0.07, False, False)})
    book.attach(pricing)
    inventory = pricing.reprice({"chaos": Stack(10, 0.07), "mirror-shard": Stack(1, 0.0), "unique:Ring": Stack(1, 2.0)})
    assert {key: stack.lots[0].source for key, stack in inventory.items()} == {
        "chaos": "community", "mirror-shard": "none", "unique:Ring": "ninja"}
    payloads = Payloads(book.catalog)
    payloads.quote = pricing.describe
    rows = {row["id"]: row for row in payloads.items(inventory)}
    assert (rows["chaos"]["unit"], rows["chaos"]["source"], rows["chaos"]["mid"]) == (0.09, "community", 0.07)
    assert rows["chaos"]["quotes"] == [{"quantity": 10, "unit": 0.09, "source": "community", "quoted_at": EARLIER,
                                "rate": 400.0, "ninja": 0.07, "firm": False}]
    assert (rows["mirror-shard"]["unit"], rows["mirror-shard"]["unpriced"], rows["mirror-shard"]["total"]) == (None, 1, 0.0)

    # Quotes change later. The saved line still explains the value using what was valid at the time.
    later = snapshot()
    later["quotes"]["chaos"] = quote("exchange:chaos", 0.5, low_divine=0.1, high_divine=0.9,
                                     range_source="ninja_confidence")
    later["exalted_per_divine"] = 90.0
    book.catalog.apply(later)
    book.set_feed(later)
    pricing.set_quotes({})
    again = {row["id"]: row for row in payloads.items(inventory)}["chaos"]
    assert (again["unit"], again["source"], again["low"], again["quotes"]) == (
        0.09, "community", rows["chaos"]["low"], rows["chaos"]["quotes"])
    assert again["ninja_divine"] == 0.5 and again["community_divine"] is None  # only these two are "current"
