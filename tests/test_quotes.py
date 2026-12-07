"""Provenance for each stack's value (L7): lots per quote, "unpriced" distinct from 0, and what goes to the
database and overlay."""

from datetime import datetime, timedelta, timezone
import json

import pytest

from truediv.base_choice import swap_entry_loot
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.quotes import (SOURCE_NINJA, SOURCE_NONE, Lot, Stack, attach, combined, describe, dump_quotes, removed,
                            resized, stack_from_json, stack_json, stamped, total)
from truediv.runs import RunTracker, gained, lost, merge, value_of

T0 = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)
AT_1 = "2026-11-27T11:00:00+00:00"
AT_2 = "2026-11-27T12:00:00+00:00"
HIDEOUT = "HideoutRemidusMonastery_"


def chaos(quantity, unit=0.07, at=AT_1, rate=400.0):
    return stamped(quantity, unit, SOURCE_NINJA, at, rate)


def test_stamped_stack_keeps_price_source_date_and_rate():
    stack = chaos(10)
    assert (stack.quantity, stack.value_divine_unit, stack.value) == (10, 0.07, pytest.approx(0.7))
    assert stack.lots == (Lot(10, 0.07, SOURCE_NINJA, AT_1, 400.0),) and stack.unpriced == 0


def test_no_quote_is_not_zero():
    """Count unpriced lines but exclude them from the sum. Quoted 0 is a price and does not count as unpriced."""
    missing = stamped(5, None, SOURCE_NONE, None, 400.0)
    worthless = stamped(5, 0.0, SOURCE_NINJA, AT_1, 400.0)
    assert (missing.value, missing.unpriced, missing.value_divine_unit) == (0.0, 5, 0.0)
    assert (worthless.value, worthless.unpriced) == (0.0, 0)
    assert describe(missing)["unit"] is None and describe(missing)["reason"] == "unpriced"
    assert describe(worthless)["unit"] == 0.0 and describe(worthless)["reason"] is None
    assert value_of({"a": missing, "b": chaos(10)}) == pytest.approx(0.7)


def test_old_stack_without_record_reads_zero_as_no_quote():
    """Stack predating provenance: quantity × unit value applies, and 0 means "unpriced" (old rule)."""
    assert (Stack(3, 0.0).unpriced, Stack(3, 0.5).unpriced, Stack(3, 0.5).value) == (3, 0, 1.5)
    row = describe(Stack(3, 0.5))
    assert (row["recorded"], row["source"], row["quotes"], row["unit"]) == (False, None, [], 0.5)


def test_gained_and_lost_carry_the_quote_of_the_reading():
    before = {"chaos": chaos(10, at=AT_1)}
    after = {"chaos": chaos(14, 0.08, AT_2), "divine": stamped(1, 1.0, SOURCE_NINJA, AT_2, 400.0)}
    loot = gained(before, after)
    assert loot["chaos"] == chaos(4, 0.08, AT_2) and loot["divine"].lots[0].quoted_at == AT_2
    assert lost(after, before) == {"chaos": chaos(4, 0.08, AT_2), "divine": after["divine"]}


def test_reentry_at_another_price_never_revalues_what_was_already_there():
    """runs.py:82 repriced accumulated quantity at the last quote: 10 × 0.07 + 5 × 0.08 became 15 × 0.08."""
    run_loot = merge({"chaos": chaos(10, 0.07, AT_1)}, {"chaos": chaos(5, 0.08, AT_2)})
    stack = run_loot["chaos"]
    assert stack.quantity == 15 and stack.value == pytest.approx(1.1)
    assert stack.quantity * stack.value_divine_unit == pytest.approx(1.1)  # calculations by [quantity, unit] match
    assert [(lot.quantity, lot.unit, lot.quoted_at) for lot in stack.lots] == [(10, 0.07, AT_1), (5, 0.08, AT_2)]
    # same quote in both entries: one lot, with no floating-point arithmetic on unit value
    same = combined(chaos(4, 0.1), chaos(3, 0.1))
    assert same == chaos(7, 0.1)


def test_merge_of_old_stacks_keeps_the_value_too():
    assert combined(Stack(4, 0.1), Stack(3, 0.1)) == Stack(7, 0.1)
    mixed = combined(Stack(10, 0.07), Stack(5, 0.08))
    assert mixed.lots == () and mixed.value == pytest.approx(1.1)
    part = combined(Stack(10, 0.07), chaos(5, 0.08, AT_2))  # old plus newly read: the old becomes "not recorded"
    assert [lot.source for lot in part.lots] == ["unrecorded", SOURCE_NINJA] and part.value == pytest.approx(1.1)


def test_tracker_keeps_one_lot_per_entry_quote():
    tracker = RunTracker()
    tracker.snapshot({"chaos": chaos(10, 0.07, AT_1)}, T0)
    for minute, quantity, unit, at in ((0, 14, 0.07, AT_1), (10, 20, 0.09, AT_2)):
        start = T0 + timedelta(minutes=minute)
        tracker.feed(AreaGenerated(start, "MapIceCave", 11))
        tracker.feed(AreaLoaded(start, "MapIceCave", 11))
        tracker.feed(AreaGenerated(start + timedelta(minutes=5), HIDEOUT, 1))
        tracker.feed(AreaLoaded(start + timedelta(minutes=5), HIDEOUT, 1))
        tracker.snapshot({"chaos": chaos(quantity, unit, at)}, start + timedelta(minutes=5))
    run = tracker.runs[0]
    assert run.entries == 2 and run.loot["chaos"].quantity == 10
    assert [(lot.quantity, lot.unit) for lot in run.loot["chaos"].lots] == [(4, 0.07), (6, 0.09)]
    assert run.loot_divine == pytest.approx(4 * 0.07 + 6 * 0.09)


def test_resized_takes_the_newest_lots_and_removed_takes_the_matching_ones():
    stack = combined(chaos(10, 0.07, AT_1), chaos(5, 0.08, AT_2))
    assert resized(stack, 3) == chaos(3, 0.08, AT_2)
    assert [lot.quantity for lot in resized(stack, 7).lots] == [2, 5]
    left = removed(stack, chaos(10, 0.07, AT_1))  # remove the entire 0.07 entry and keep the 0.08 one
    assert left == chaos(5, 0.08, AT_2)
    assert removed(stack, chaos(15, 0.07, AT_1)) is None
    assert removed(stack, Stack(2, 0.5)) == combined(chaos(10, 0.07, AT_1), chaos(3, 0.08, AT_2))  # no matching lot: start with the newest


def test_swapping_an_entry_loot_keeps_the_other_entries_prices():
    """Manually chosen baseline: replace only loot from that entry. Previously the whole stack took the new price."""
    first, second = chaos(10, 0.07, AT_1), chaos(5, 0.08, AT_2)
    loot = {"chaos": combined(first, second), "divine": stamped(1, 1.0, SOURCE_NINJA, AT_1, 400.0)}
    swapped = swap_entry_loot(loot, {"chaos": second}, {"chaos": chaos(2, 0.08, AT_2), "exalted": chaos(3, 0.002, AT_2)})
    assert swapped["chaos"] == combined(first, chaos(2, 0.08, AT_2))
    assert swapped["exalted"].quantity == 3 and swapped["divine"] == loot["divine"]
    assert "chaos" not in swap_entry_loot({"chaos": second}, {"chaos": second}, {})
    assert swap_entry_loot({"chaos": Stack(4, 0.1)}, {}, {"chaos": Stack(3, 0.1)}) == {"chaos": Stack(7, 0.1)}


def test_session_total_sums_runs_by_quote_in_one_pass():
    stacks = [("chaos", chaos(10, 0.07, AT_1)), ("chaos", chaos(5, 0.08, AT_2)), ("chaos", chaos(2, 0.07, AT_1)),
              ("old", Stack(1, 0.5)), ("old", Stack(2, 0.5)), ("gone", stamped(4, None, SOURCE_NONE))]
    summed = total(stacks)
    assert [(lot.quantity, lot.unit) for lot in summed["chaos"].lots] == [(12, 0.07), (5, 0.08)]
    assert summed["old"] == Stack(3, 0.5) and summed["gone"].unpriced == 4
    assert total([]) == {}


def test_quotes_json_round_trip_and_reconcile_with_the_loot():
    loot = {"chaos": combined(chaos(10, 0.07, AT_1), chaos(5, 0.08, AT_2)), "old": Stack(2, 0.5),
            "gone": stamped(3, None, SOURCE_NONE, None, 400.0)}
    pairs = {key: [stack.quantity, stack.value_divine_unit] for key, stack in loot.items()}
    raw = dump_quotes(loot)
    assert set(json.loads(raw)) == {"chaos", "gone"} and dump_quotes({"old": Stack(2, 0.5)}) is None
    assert attach(pairs, raw) == loot
    # if loot changed without provenance, stack returns as "not recorded", never with wrong data
    pairs["chaos"] = [16, 0.07]
    assert attach(pairs, raw)["chaos"] == Stack(16, 0.07)
    assert attach(pairs, "isto não é json")["gone"] == Stack(3, 0.0)
    assert attach(pairs, json.dumps({"gone": [{"q": 3, "s": "none", "u": "x"}]}))["gone"] == Stack(3, 0.0)
    assert attach(pairs, None) == {key: Stack(*pair) for key, pair in pairs.items()}


def test_read_json_keeps_the_record_and_still_opens_old_pairs():
    stack = chaos(10)
    assert stack_from_json(json.loads(json.dumps(stack_json(stack)))) == stack
    assert stack_json(Stack(2, 0.5)) == [2, 0.5] and stack_from_json([2, 0.5]) == Stack(2, 0.5)


def test_describe_explains_the_value_with_what_was_recorded():
    band = {"low": 0.063, "high": 0.077, "range_source": "ninja_confidence"}
    row = describe(stamped(10, 0.07, SOURCE_NINJA, AT_1, 400.0, **band))
    assert (row["unit"], row["total"], row["source"], row["recorded"]) == (0.07, pytest.approx(0.7), "ninja", True)
    assert (row["low"], row["mid"], row["high"], row["range_source"]) == (0.063, 0.07, 0.077, "ninja_confidence")
    assert row["reason"] is None and row["quotes"] == [
        {"quantity": 10, "unit": 0.07, "source": "ninja", "quoted_at": AT_1, "rate": 400.0, "ninja": None, "firm": True}]
    wide = describe(stamped(1, 1.0, SOURCE_NINJA, AT_1, 400.0, low=0.3, high=1.7, range_source="ninja_confidence"))
    assert wide["reason"] == "wide_range"
    # community: range around the poe.ninja value from that time
    community = describe(stamped(10, 0.012, "community", AT_2, 400.0, ninja=0.01, low=0.009, high=0.011))
    assert (community["unit"], community["mid"], community["source"]) == (0.012, 0.01, "community")


def test_describe_of_a_stack_with_two_quotes_and_a_part_without_quote():
    stack = combined(combined(chaos(10, 0.07, AT_1), chaos(5, 0.08, AT_2)), stamped(5, None, SOURCE_NONE))
    row = describe(stack)
    assert (row["unpriced"], row["source"], row["reason"]) == (5, "mixed", "unpriced")
    assert row["unit"] == pytest.approx(1.1 / 15) and row["total"] == pytest.approx(1.1)  # average price of the quoted portion
    assert [quote["unit"] for quote in row["quotes"]] == [0.07, 0.08, None]
