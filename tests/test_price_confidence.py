import json

import pytest

from truediv.confidence import confidence
from truediv.quote_ranges import QuoteRanges
from truediv.feed_catalog import ItemQuote
from truediv.quotes import Stack, attach, combined, describe, dump_quotes, stamped


@pytest.mark.parametrize(("source", "low", "high", "reason"), [
    ("ggg_exchange", 0.25, 1.75, None),
    ("ggg_exchange", 0.25, 1.76, "wide_range"),
    ("ninja_confidence", 0.325, 1.675, None),
    ("ninja_confidence", 0.32, 1.68, "wide_range"),
    ("ninja_confidence", 0.25, 1.75, "wide_range"),
    (None, 0.5, 1.5, "wide_range"),
])
def test_band_width_is_judged_against_its_own_source(source, low, high, reason):
    assert describe(stamped(1, 1, "ninja", low=low, high=high, range_source=source))["reason"] == reason


def test_value_outside_the_exchange_band_is_uncertain_even_when_the_band_is_narrow():
    ranges = QuoteRanges()
    ranges.set_feed({"league": "Test", "quotes": {
        "row": {"value_divine": 1.0, "low_divine": 1.01, "high_divine": 1.05, "range_source": "ggg_exchange"},
    }})
    band = ranges.describe("synthetic", "Synthetic Orb", ItemQuote(1.0, "ninja", feed_key="row"))
    assert describe(stamped(1, 1.0, "ninja", low=band["low"], high=band["high"],
                            range_source=band["range_source"]))["reason"] == "outside_range"


def test_community_value_is_checked_against_the_inherited_band():
    stack = stamped(1, 1.06, "community", ninja=1.0, low=0.95, high=1.05, range_source="ninja_confidence")
    assert describe(stack)["reason"] == "outside_range"


def test_outside_range_warning_describes_only_the_triggering_lot():
    inside = stamped(8, 1.0, "ninja", low=0.9, high=1.1)
    outside = stamped(2, 2.0, "ninja", low=1.4, high=1.6)
    stack = combined(inside, outside)
    item = {"id": "synthetic", "name": "Synthetic Orb", "quantity": stack.quantity, **describe(stack)}
    assert confidence([item])["reasons"] == [
        {"code": "outside_range", "count": 1, "items": [
            {"id": "synthetic", "name": "Synthetic Orb", "quantity": 2, "low": 1.4, "high": 1.6},
        ]},
    ]


def test_wide_range_warning_lists_each_triggering_lots_own_quantity_and_band():
    firm = stamped(8, 1.0, "ninja", low=0.9, high=1.1)
    first = stamped(2, 2.0, "ninja", low=0.5, high=3.5)
    second = stamped(1, 2.0, "ninja", low=1.0, high=3.0)
    stack = combined(combined(firm, first), second)
    item = {"id": "synthetic", "name": "Synthetic Orb", "quantity": stack.quantity, **describe(stack)}
    assert confidence([item])["reasons"] == [
        {"code": "wide_range", "count": 1, "items": [
            {"id": "synthetic", "name": "Synthetic Orb", "quantity": 2, "low": 0.5, "high": 3.5},
            {"id": "synthetic", "name": "Synthetic Orb", "quantity": 1, "low": 1.0, "high": 3.0},
        ]},
    ]


def test_legacy_band_width_uses_the_community_price():
    stack = stamped(1, 1.0, "community", ninja=1.2, low=0.95, high=1.28)
    assert describe(stack)["reason"] == "wide_range"


def test_confidence_counts_the_value_of_each_lot_of_the_same_item():
    firm = stamped(2, 2.0, "ninja", low=1.9, high=2.1)
    uncertain = stamped(1, 1.0, "ninja", range_unknown=True)
    stack = combined(firm, uncertain)
    result = confidence([describe(stack)])
    assert result["level"] == "approx"
    assert (result["loot_divine"], result["firm_divine"], result["firm_share"]) == (5.0, 4.0, 0.8)
    assert confidence([describe(stack, ("ninja", 1.0))])["firm_share"] == 1.0


@pytest.mark.parametrize(("stats", "reason"), [
    ({"listing_count": 4}, "low_volume"),
    ({"listing_count": 5}, None),
    ({"volume_divine": 0.0}, "low_volume"),
    ({"volume_divine": 0.49}, "low_volume"),
    ({"volume_divine": 0.5}, None),
    ({}, None),
])
def test_only_observed_low_liquidity_is_uncertain(stats, reason):
    stack = stamped(1, 1.0, "ninja", low=0.9, high=1.1, range_source="ninja_confidence", **stats)
    assert describe(stack)["reason"] == reason


@pytest.mark.parametrize("liquidity", [
    {"lc": 2, "vd": -1},
    {"lc": 2.5, "vd": 0.1},
    {"lc": "unknown"},
    {"vd": float("inf")},
])
def test_invalid_saved_liquidity_preserves_the_uncertain_and_unpriced_lots(liquidity):
    pairs = {"synthetic": (4, 0.5)}
    lots = [{"q": 2, "u": 1.0, "s": "ninja", "t": "2026-12-06T00:00:00Z",
             "lo": 0.9, "hi": 1.1, "rs": "ninja_confidence", **liquidity},
            {"q": 2, "s": "none"}]
    first = attach(pairs, json.dumps({"synthetic": lots}))
    for saved in (first, attach(pairs, dump_quotes(first))):
        row = describe(saved["synthetic"])
        assert row["recorded"] and row["unpriced"] == 2
        assert (row["unit"], row["total"], row["low"], row["high"], row["range_source"]) == (
            1.0, 2.0, 0.9, 1.1, "ninja_confidence")
        assert [(lot["quantity"], lot["unit"], lot["source"], lot["quoted_at"]) for lot in row["quotes"]] == [
            (2, 1.0, "ninja", "2026-12-06T00:00:00Z"), (2, None, "none", None)]
        assert row["price_reasons"] == ["low_volume"]
        assert confidence([row])["firm_share"] == 0.0


def test_saved_lot_recalibration_changes_confidence_without_repricing_a_batch():
    values = {"exchange:synthetic": (2, 1.0), "unique:synthetic": (1, 0.5), "legacy": (1, 0.25)}
    lots = {
        "exchange:synthetic": [{"q": 2, "u": 1.0, "s": "ninja", "lo": 0.5, "hi": 1.5, "rs": "ggg_exchange"}],
        "unique:synthetic": [{"q": 1, "u": 0.5, "s": "ninja", "lo": 0.125, "hi": 0.875, "rs": "ninja_confidence"}],
    }
    restored = attach(values, json.dumps(lots))
    assert restored["legacy"] == Stack(1, 0.25)
    rows = {key: describe(stack) for key, stack in restored.items()}
    assert {key: row["reason"] for key, row in rows.items()} == {
        "exchange:synthetic": None, "unique:synthetic": "wide_range", "legacy": None,
    }
    result = confidence(list(rows.values()))
    assert result["loot_divine"] == 2.75
    assert rows["legacy"]["firm_divine"] == 0.25
    assert result["firm_divine"] == 2.25


@pytest.mark.parametrize("source", [42, {"unexpected": "ggg_exchange"}])
def test_corrupt_saved_range_source_only_discards_the_affected_lots_band(source):
    pairs = {"synthetic": (4, 1.0)}
    dated = {"q": 2, "u": 1.0, "s": "community", "t": "2026-12-06T00:00:00Z", "r": 400.0,
             "n": 1.1, "lc": 10, "vd": 1.0}
    firm = {"q": 1, "u": 2.0, "s": "ninja", "lo": 1.9, "hi": 2.1, "rs": "ninja_confidence"}
    unpriced = {"q": 1, "s": "none"}
    raw = json.dumps({"synthetic": [{**dated, "lo": 0.9, "hi": 1.1, "rs": source}, firm, unpriced]})
    restored = attach(pairs, raw)
    row = describe(restored["synthetic"])
    assert (row["recorded"], row["unpriced"], row["total"], row["firm_divine"]) == (True, 1, 4.0, 2.0)
    assert row["price_reasons"] == ["range_unknown"]
    assert json.loads(dump_quotes(restored)) == {"synthetic": [{**dated, "ru": True}, firm, unpriced]}


def test_missing_price_and_launch_fallback_remain_uncertain():
    missing = describe(stamped(1, None, "none"), ("ninja", 0.0))
    unknown = describe(stamped(1, 1.0, "ninja", range_unknown=True))
    legacy = describe(stamped(1, 1.0, "ninja"))
    assert (missing["reason"], unknown["reason"], legacy["reason"]) == ("unpriced", "range_unknown", None)
    assert confidence([missing, unknown, legacy])["firm_share"] == 0.5
