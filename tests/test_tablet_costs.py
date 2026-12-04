from datetime import datetime, timedelta, timezone
import json
import logging
import math
from pathlib import Path

import pytest

from truediv import costs
from truediv.contracts import CatalogItem, PriceSnapshot
from truediv.cost_desk import CostDesk
from truediv.costs import CostCheck, CostLine, InvalidProfile, RunCost, check_cost, price_profile, validate_profile
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.runs import Run, RunTracker
from truediv.store import RunStore

T0 = datetime(2026, 11, 26, 20, 0, tzinfo=timezone(timedelta(hours=-3)))
TABLET = "tablet:Breach Precursor Tablet"


class Catalog:
    def __init__(self):
        self._items = {"exalted": CatalogItem("exalted", "Exalted Orb", "Currency", Path("x.png"), 0.002, 1.0)}

    def items(self):
        return list(self._items.values())

    def get(self, item_id):
        return self._items.get(item_id)

    def snapshot(self):
        return PriceSnapshot("Runes of Aldur", "2026-11-26T00:00:00Z", 500.0, "test")


QUOTES = {TABLET: ("Breach Precursor Tablet", 0.5), "waystone:Waystone (Tier 15)": ("Waystone (Tier 15)", 0.0)}
PROFILE = {"name": "Breach", "components": [
    {"kind": "catalog", "item_id": "exalted", "quantity": 4},
    {"kind": "tablet", "label": "Breach Tablet", "price": 2, "unit": "div", "uses": 3, "quantity": 1, "item_id": TABLET},
    {"kind": "manual", "label": "Waystone T15", "price": 100, "unit": "ex", "quantity": 1,
     "item_id": "waystone:Waystone (Tier 15)"},
]}


def _desk(tmp_path):
    desk = CostDesk(RunStore(tmp_path / "runs.db"), Catalog())
    desk.extra_price = QUOTES.get
    desk.handle("profile_save", {"profile": PROFILE}, RunTracker())
    profile_id = desk.store.profiles()[0]["id"]
    desk.handle("profile_activate", {"id": profile_id}, RunTracker())
    return desk, profile_id


def test_cache_quote_replaces_the_typed_price_and_shows_its_source():
    profile = validate_profile(PROFILE, Catalog())
    lines = {line.label: line for line in price_profile(profile, Catalog(), QUOTES.get).lines}
    assert lines["Exalted Orb"].source == "catalog"
    assert lines["Breach Tablet"].source == "cache" and lines["Breach Tablet"].unit_divine == pytest.approx(0.5 / 3)
    # Waystone without a cached quote (0): the entered price applies, and the line says so.
    assert lines["Waystone T15"].source == "manual" and lines["Waystone T15"].unit_divine == pytest.approx(100 / 500)
    without = {line.label: line for line in price_profile(profile, Catalog()).lines}
    assert without["Breach Tablet"].source == "manual" and without["Breach Tablet"].unit_divine == pytest.approx(2 / 3)


def test_cache_quote_only_for_tablets_and_waystones():
    bad = {"name": "x", "components": [{"kind": "manual", "label": "Divine", "price": 1, "unit": "div",
                                        "item_id": "divine"}]}
    with pytest.raises(InvalidProfile):
        validate_profile(bad, Catalog())


def test_each_new_map_spends_one_use_and_the_fourth_starts_a_new_tablet(tmp_path):
    desk, profile_id = _desk(tmp_path)
    uses = [next(line.use for line in desk.entry_cost().lines if line.label == "Breach Tablet") for _ in range(4)]
    assert uses == [1, 2, 3, 1]
    tablet = next(c for c in desk.profiles()[0]["components"] if c["kind"] == "tablet")
    assert tablet["uses_spent"] == 1
    assert desk.active_cost().lines[1].use is None  # only entry uses a charge


def test_new_tablet_restarts_the_count(tmp_path):
    desk, profile_id = _desk(tmp_path)
    desk.entry_cost()
    desk.entry_cost()
    assert desk.handle("tablet_new", {"id": profile_id, "key": f"{profile_id}:{TABLET}"}, RunTracker())
    assert next(line.use for line in desk.entry_cost().lines if line.label == "Breach Tablet") == 1
    with pytest.raises(InvalidProfile):
        desk.handle("tablet_new", {"id": profile_id, "key": "outro"}, RunTracker())


def test_reentering_the_same_map_does_not_spend_another_use(tmp_path):
    desk, profile_id = _desk(tmp_path)
    tracker = RunTracker(desk.entry_cost)
    for minutes, area, seed in [(0, "MapPit", 7), (5, "HideoutX_", 1), (6, "MapPit", 7), (12, "HideoutX_", 1),
                                (13, "MapIceCave", 8)]:
        at = T0 + timedelta(minutes=minutes)
        tracker.feed(AreaGenerated(at, area, seed, 80))
        tracker.feed(AreaLoaded(at, area, seed))
    assert [next(line.use for line in run.cost.lines if line.label == "Breach Tablet") for run in tracker.runs] == [1, 2]


def test_seal_ignores_tablets_that_do_not_vanish_each_map():
    cost = price_profile(validate_profile(PROFILE, Catalog()), Catalog(), QUOTES.get)
    assert check_cost(cost, {"exalted": 4}) is CostCheck.CONFIRMED  # the tablet with uses remaining does not have to disappear


def test_old_cost_lines_without_source_still_load():
    old = RunCost.from_dict({"source": "profile", "lines": [{"label": "Waystone", "quantity": 1, "unit_divine": 0.2}]})
    assert old.lines[0] == CostLine("Waystone", 1.0, 0.2)
    again = CostLine.from_dict(CostLine("Breach Tablet", 1, 0.1, TABLET, "cache", 2, 10).to_dict())
    assert (again.source, again.use, again.uses) == ("cache", 2, 10)


def test_new_tablet_can_be_undone(tmp_path):
    desk, profile_id = _desk(tmp_path)
    for _ in range(2):
        desk.entry_cost()
    key = f"{profile_id}:{TABLET}"
    desk.handle("tablet_new", {"id": profile_id, "key": key}, RunTracker())
    assert desk.undo == {"cmd": "tablet_restore", "id": profile_id, "key": key, "spent": 2}
    undo = dict(desk.undo)
    desk.handle(undo.pop("cmd"), undo, RunTracker())
    assert next(line.use for line in desk.entry_cost().lines if line.label == "Breach Tablet") == 3  # back to 2
    with pytest.raises(InvalidProfile):
        desk.handle("tablet_restore", {"id": profile_id, "key": key, "spent": 99}, RunTracker())


# F16: uses are integers. The counter already used integer cycles, but pricing divided by the decimal value
# (10 div and 2.5 uses charged 4.0 per map in cycles of 2: 8 out of 10).
def _tablet(uses, **extra):
    return {"kind": "tablet", "label": "Breach Tablet", "price": 10, "unit": "div", "quantity": 1, "uses": uses, **extra}


def _typed(uses):
    return validate_profile({"name": "x", "components": [_tablet(uses)]}, Catalog())["components"][0]["uses"]


@pytest.mark.parametrize("uses", [1, 2, 10, 1000, 10.0])
def test_tablet_uses_accept_whole_numbers(uses):
    assert _typed(uses) == uses and type(_typed(uses)) is int


@pytest.mark.parametrize("uses,message", [
    (2.5, "Usos: só número inteiro, sem casas decimais"), (1.0000001, "Usos: só número inteiro"),
    (999.5, "Usos: só número inteiro"), (True, "Usos: informe um número"), (False, "Usos: informe um número"),
    ("10", "Usos: informe um número"), ("2,5", "Usos: informe um número"), ("", "Usos: informe um número"),
    (None, "Usos: informe um número"), ([10], "Usos: informe um número"), ({}, "Usos: informe um número"),
    (math.nan, "Usos: informe um número"), (math.inf, "Usos: valor alto demais"), (1001, "Usos: valor alto demais"),
    (1000.5, "Usos: valor alto demais"), (10 ** 400, "Usos: informe um número"), (0, "pelo menos 1 uso"),
    (0.5, "pelo menos 1 uso"), (-1, "Usos: informe zero ou um valor positivo"), (-2.5, "Usos: informe zero ou um valor positivo"),
])
def test_tablet_uses_refuse_anything_else_with_a_clear_message(uses, message):
    with pytest.raises(InvalidProfile, match=message):
        _typed(uses)


def test_refused_uses_leave_the_saved_strategy_as_it_was(tmp_path):
    desk, profile_id = _desk(tmp_path)
    before = desk.store.profiles()
    with pytest.raises(InvalidProfile):
        desk.handle("profile_save", {"id": profile_id, "profile": {"name": "Breach", "components": [_tablet(2.5)]}},
                    RunTracker())
    assert desk.store.profiles() == before


def _stored_desk(tmp_path, uses, **extra):
    """Strategy saved before the fix: the value goes directly into the database without validation."""
    desk = CostDesk(RunStore(tmp_path / "runs.db"), Catalog())
    desk.store.db.execute("INSERT INTO cost_profiles (name, profile_json) VALUES (?, ?)",
                          ("antiga", json.dumps({"name": "antiga", "components": [_tablet(uses, **extra)]})))
    profile_id = desk.store.profiles()[0]["id"]
    desk.handle("profile_activate", {"id": profile_id}, RunTracker())
    return desk, profile_id


@pytest.mark.parametrize("uses,cycle", [(2.5, 2), (1.9, 1), (3.999, 3), (10.0, 10), (10, 10), (7.1, 7)])
def test_a_whole_cycle_of_maps_costs_exactly_one_tablet(tmp_path, uses, cycle):
    desk, _profile = _stored_desk(tmp_path, uses)
    lines = [desk.entry_cost().lines[0] for _ in range(2 * cycle)]
    assert [line.use for line in lines] == 2 * list(range(1, cycle + 1)), "o ciclo do contador não mudou"
    assert {line.uses for line in lines} == {cycle}
    for turn in (lines[:cycle], lines[cycle:]):  # the sum of the tablet's maps is its price
        assert sum(line.total for line in turn) == pytest.approx(10.0, abs=1e-12)
    assert desk.profiles()[0]["cost"] == pytest.approx(10.0 / cycle) == desk.active_cost().total


def test_stored_decimal_uses_are_kept_and_warned_once(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(costs, "_WARNED", set())
    with caplog.at_level(logging.WARNING, logger="truediv.costs"):
        desk, profile_id = _stored_desk(tmp_path, 2.5)
        for _ in range(3):
            tablet = desk.profiles()[0]["components"][0]
            desk.entry_cost()
    assert tablet["uses"] == 2.5 and "invalid" not in tablet, "não some, e o editor mostra o que o jogador gravou"
    raw = desk.store.db.execute("SELECT profile_json FROM cost_profiles").fetchone()[0]
    assert json.loads(raw)["components"][0]["uses"] == 2.5
    warnings = [r.getMessage() for r in caplog.records if r.name == "truediv.costs"]
    assert len(warnings) == 1 and f"#{profile_id}" in warnings[0] and "usos" in warnings[0] and "inteira" in warnings[0]


@pytest.mark.parametrize("uses", [10, 10.0, 1])
def test_whole_uses_are_not_warned_about(tmp_path, monkeypatch, caplog, uses):
    monkeypatch.setattr(costs, "_WARNED", set())
    with caplog.at_level(logging.WARNING, logger="truediv.costs"):
        desk, _profile = _stored_desk(tmp_path, uses)
        desk.profiles()
    assert not [r for r in caplog.records if r.name == "truediv.costs"]


def test_decimal_uses_stay_until_the_player_fixes_them(tmp_path):
    desk, profile_id = _stored_desk(tmp_path, 2.5)
    broken = desk.store.profiles()[0]
    with pytest.raises(InvalidProfile, match="só número inteiro"):  # save without correcting: the editor reports what is missing
        desk.handle("profile_save", {"id": profile_id, "profile": broken}, RunTracker())
    assert desk.profiles()[0]["components"][0]["uses"] == 2.5
    fixed = {**broken, "components": [{**broken["components"][0], "uses": 3}]}
    desk.handle("profile_save", {"id": profile_id, "profile": fixed}, RunTracker())
    assert desk.profiles()[0]["components"][0]["uses"] == 3
    assert desk.active_cost().total == pytest.approx(10 / 3)


def test_cache_quote_of_a_tablet_with_decimal_uses_is_divided_by_the_same_cycle(tmp_path):
    desk, _profile = _stored_desk(tmp_path, 2.5, item_id=TABLET)
    desk.extra_price = QUOTES.get
    assert sum(desk.entry_cost().total for _ in range(2)) == pytest.approx(0.5)


def test_maps_already_recorded_keep_the_cost_they_had(tmp_path):
    desk, _profile = _stored_desk(tmp_path, 2.5)
    old = RunCost("profile", [CostLine("Breach Tablet", 1.0, 4.0, None, "manual", 1, 2)], "antiga", 1)
    desk.store.save(Run(1, "MapPit", 7, T0, T0 + timedelta(minutes=5), cost=old))
    desk.entry_cost()
    desk.store.close()
    again = RunStore(tmp_path / "runs.db")
    assert again.run_record(T0.isoformat(), 7)["cost"] == old


def test_count_of_a_tablet_with_decimal_uses_can_be_restored_only_inside_the_cycle(tmp_path):
    desk, profile_id = _stored_desk(tmp_path, 2.5)
    key = f"{profile_id}:Breach Tablet"
    desk.handle("tablet_restore", {"id": profile_id, "key": key, "spent": 2}, RunTracker())
    with pytest.raises(InvalidProfile, match="Contagem inválida"):
        desk.handle("tablet_restore", {"id": profile_id, "key": key, "spent": 3}, RunTracker())
