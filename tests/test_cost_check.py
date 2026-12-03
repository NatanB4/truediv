"""Selo do custo por mapa (Sprint 6 enxuta): estratégia prevista contra o que sumiu do inventário."""

import json

import pytest

from truediv.costs import CostCheck, CostLine, RunCost, check_cost, price_profile, validate_profile
from truediv.runs import RunTracker, Stack
from tests.test_costs import PROFILE, FakeCatalog, go

FRAGMENT = "ancient-crisis-fragment"


def profile_cost(*lines: CostLine) -> RunCost:
    return RunCost("profile", list(lines), "T15 boss", 1)


TWO_ITEMS = profile_cost(
    CostLine("Ancient Crisis Fragment", 2, 0.8, FRAGMENT),
    CostLine("Exalted Orb", 3, 0.002, "exalted"),
    CostLine("Waystone T15", 1, 0.2),  # manual: fora do catálogo, não entra na conferência
)


@pytest.mark.parametrize("consumed, expected", [
    ({FRAGMENT: 2, "exalted": 3}, CostCheck.CONFIRMED),
    ({FRAGMENT: 4, "exalted": 5, "chaos": 1}, CostCheck.CONFIRMED),  # sumiu mais (baú): ainda bateu
    ({}, CostCheck.UNSEEN),
    ({"chaos": 9}, CostCheck.UNSEEN),  # sumiu outra coisa
    ({FRAGMENT: 2}, CostCheck.PARTIAL),
    ({FRAGMENT: 1, "exalted": 3}, CostCheck.PARTIAL),
])
def test_check_compares_catalog_items_with_what_disappeared(consumed, expected):
    assert check_cost(TWO_ITEMS, consumed) is expected


def test_same_item_in_two_lines_is_summed():
    cost = profile_cost(CostLine("Fragmento", 1, 0.8, FRAGMENT), CostLine("Fragmento", 1, 0.8, FRAGMENT))
    assert check_cost(cost, {FRAGMENT: 1}) is CostCheck.PARTIAL
    assert check_cost(cost, {FRAGMENT: 2}) is CostCheck.CONFIRMED


@pytest.mark.parametrize("cost", [
    None,
    RunCost("custom", []),
    RunCost("suggestion", [CostLine("Fragmento", 2, 0.8, FRAGMENT)]),  # já é o que sumiu: conferir não diz nada
    profile_cost(CostLine("Waystone T15", 1, 0.2)),  # só itens fora do catálogo
    profile_cost(CostLine("Fragmento", 0, 0.8, FRAGMENT)),
])
def test_no_badge_without_catalog_items_from_a_strategy(cost):
    assert check_cost(cost, {FRAGMENT: 2}) is None


def test_tracker_run_gets_confirmed_badge_from_frozen_cost_and_consumption():
    catalog = FakeCatalog()
    cost = price_profile(validate_profile(PROFILE, catalog), catalog)
    tracker = RunTracker(lambda: cost)
    tracker.snapshot({FRAGMENT: Stack(5, 0.8)})
    tracker.snapshot({FRAGMENT: Stack(3, 0.8)})  # usou 2 no monólito
    go(tracker, "MapIceCave", 7, 0, 2)
    run = tracker.current
    assert check_cost(run.cost, {k: s.quantity for k, s in run.consumed.items()}) is CostCheck.CONFIRMED


def test_badge_is_plain_text_in_the_payload():
    assert json.dumps({"cost_check": CostCheck.PARTIAL}) == '{"cost_check": "partial"}'
