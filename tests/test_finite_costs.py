"""28/11 QA C2: a strategy with overflowing cost does not freeze the UI.

A manual price of 1e308 ex and quantity of 1e10 produced `Infinity`. Every engine state contained `Infinity`, so
Electron's `JSON.parse` discarded the line and the screen stayed on "Motor sem resposta". Now:
- input is capped and checked in div (the command rejects it with a validation error);
- state always goes out as valid JSON (`wire.dumps`);
- an existing database with such values is checked on read, and map costs are rewritten once.
"""

import json
import logging
import math
import sqlite3
from types import SimpleNamespace

import pytest

from test_engine_resilience import _engine, _errors
from truediv import costs, demo, wire
from truediv.costs import MAX_PRICE, MAX_QUANTITY, CostLine, InvalidProfile, RunCost, validate_profile
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.runs import Run

from test_engine_capture import T0

QA_PROFILE = {"name": "INF", "components": [
    {"kind": "manual", "label": "INF", "price": 1e308, "unit": "ex", "quantity": 10_000_000_000}]}


@pytest.fixture(autouse=True)
def fresh_warnings(monkeypatch):
    """Each test sees the "once per run" warnings from scratch."""
    monkeypatch.setattr(costs, "_WARNED", set())
    monkeypatch.setattr(wire, "_SEEN", set())


def _strict(text: str):
    """JSON accepted by `JSON.parse`: no Infinity or NaN."""
    def refuse(constant):
        raise ValueError(f"constante fora do JSON: {constant}")
    return json.loads(text, parse_constant=refuse)


def _catalog(rate):
    return SimpleNamespace(snapshot=lambda: SimpleNamespace(exalted_per_divine=rate), get=lambda item_id: None)


# 1. Input
@pytest.mark.parametrize("component,message", [
    ({"price": 1e308, "unit": "ex", "quantity": 1}, r"Informe um preço menor que 100\.000\.000 ex"),
    ({"price": MAX_PRICE + 1, "unit": "div", "quantity": 1}, r"Informe um preço menor que 100\.000 div"),
    ({"price": 1, "unit": "ex", "quantity": 1e10}, r"Quantidade: valor alto demais \(máximo 10\.000\)\."),
    ({"price": "inf", "unit": "div", "quantity": 1}, "Informe um preço menor que"),
    ({"price": "nan", "unit": "div", "quantity": 1}, "Preço: informe um número"),
    ({"price": True, "unit": "div", "quantity": 1}, "Preço: informe um número"),
    ({"price": -5, "unit": "ex", "quantity": 1}, "Preço: informe zero ou um valor positivo"),
])
def test_strategy_prices_and_quantities_have_a_finite_ceiling(component, message):
    profile = {"name": "x", "components": [{"kind": "manual", "label": "Waystone", **component}]}
    with pytest.raises(InvalidProfile, match=message):
        validate_profile(profile, catalog=None)


def test_price_in_exalted_is_checked_in_divine_with_the_league_rate():
    over = {"name": "x", "components": [{"kind": "manual", "label": "W", "price": 60_000_000, "unit": "ex", "quantity": 1}]}
    with pytest.raises(InvalidProfile, match=r"menor que 100\.000 div"):
        validate_profile(over, catalog=_catalog(500.0))  # 60 million ex at 500 ex/div = 120,000 div
    assert validate_profile(over, catalog=_catalog(1000.0))["components"][0]["price"] == 60_000_000  # 60,000 div


def test_tablet_uses_have_a_ceiling():
    profile = {"name": "x", "components": [
        {"kind": "tablet", "label": "Tablet", "price": 1, "unit": "div", "quantity": 1, "uses": 1e9}]}
    with pytest.raises(InvalidProfile, match="Usos: valor alto demais"):
        validate_profile(profile, catalog=None)


def test_largest_accepted_strategy_still_has_a_finite_cost():
    profile = {"name": "teto", "components": [
        {"kind": "manual", "label": f"c{i}", "price": math.nextafter(MAX_PRICE, 0), "unit": "div", "quantity": MAX_QUANTITY}
        for i in range(40)]}
    assert math.isfinite(sum(c["price"] * c["quantity"] for c in validate_profile(profile, None)["components"]))


def test_qa_strategy_is_refused_by_the_engine_and_not_saved(tmp_path):
    engine = _engine(tmp_path)
    engine.commands.put({"cmd": "profile_save", "profile": QA_PROFILE})
    assert engine._handle_commands() is False
    assert _errors(engine) == ["Informe um preço menor que 100.000.000 ex."]
    assert engine.store.profiles() == []
    engine.store.close()


# 2. State always valid
def test_wire_turns_non_finite_values_into_null_and_logs_once(caplog):
    message = {"type": "state", "a": math.inf, "b": [math.nan, 1.5], "c": {"d": -math.inf}}
    with caplog.at_level(logging.WARNING, logger="truediv.wire"):
        first, second = wire.dumps(message), wire.dumps(message)
    assert _strict(first) == {"type": "state", "a": None, "b": [None, 1.5], "c": {"d": None}} == _strict(second)
    records = [r for r in caplog.records if r.name == "truediv.wire"]
    assert len(records) == 1 and ".a" in records[0].getMessage() and ".c.d" in records[0].getMessage()


def test_wire_does_not_hide_other_serialization_bugs():
    loop: dict = {}
    loop["self"] = loop
    with pytest.raises(ValueError, match="Circular"):
        wire.dumps(loop)


def test_demo_lines_are_valid_json_too(capsys):
    demo._emit({"type": "state", "total": math.inf})
    assert _strict(capsys.readouterr().out) == {"type": "state", "total": None}


# 3. Database already poisoned
def _poison(tmp_path, *, extra_costs=()):
    """Database predating the fix: the active QA strategy, a tablet strategy with NaN, one that is not even an
    object, and a session map with `Infinity` cost. `extra_costs`: (seed, raw cost_json) for other maps."""
    engine = _engine(tmp_path)
    run = Run(1, "MapPit", 7, T0, cost=RunCost("profile", [CostLine("INF", 1e10, math.inf)], "INF", 1))
    engine.store.save(run, engine.session_id)
    for offset, (seed, _) in enumerate(extra_costs, start=1):
        engine.store.save(Run(1 + offset, "MapIceCave", seed, T0.replace(minute=offset)), engine.session_id)
    engine.store.close()
    db = sqlite3.connect(tmp_path / "truediv.db")
    for seed, raw in extra_costs:
        db.execute("UPDATE runs SET cost_json = ? WHERE seed = ?", (raw, seed))
    db.execute("INSERT INTO cost_profiles (name, profile_json) VALUES (?, ?)", ("INF", json.dumps(QA_PROFILE)))
    db.execute("INSERT INTO cost_profiles (name, profile_json) VALUES (?, ?)", ("NaN", json.dumps(
        {"name": "NaN", "components": [{"kind": "tablet", "label": "T", "price": math.nan, "unit": "div",
                                        "quantity": 1, "uses": math.inf}]})))
    db.execute("INSERT INTO cost_profiles (name, profile_json) VALUES (?, ?)", ("Lista", "[1, 2, 3]"))
    profile_id = db.execute("SELECT id FROM cost_profiles WHERE name = 'INF'").fetchone()[0]
    db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('active_profile', ?)", (str(profile_id),))
    db.commit()
    db.close()
    assert b"Infinity" in (tmp_path / "truediv.db").read_bytes()  # the database really is poisoned
    return profile_id


def _backups(tmp_path):
    folder = tmp_path / "backups"
    return sorted(path.name for path in folder.glob("*.db")) if folder.exists() else []


def test_poisoned_database_opens_with_a_valid_state_and_the_strategies_still_listed(tmp_path, caplog):
    profile_id = _poison(tmp_path)
    with caplog.at_level(logging.WARNING):
        engine = _engine(tmp_path)  # the session with the poisoned map continues
        engine.publish(force=True)
    state = next(m for m in reversed(engine.emitted) if m.get("type") == "state")
    _strict(json.dumps(state, allow_nan=False))  # already finite at the source, with no sanitization needed
    profiles = {p["name"]: p for p in state["profiles"]}
    assert set(profiles) == {"INF", "NaN", "Lista"}  # all listed: can be corrected or deleted from the UI
    inf = profiles["INF"]["components"][0]
    assert profiles["INF"]["id"] == profile_id and inf["invalid"] is True
    assert (inf["price"], inf["quantity"]) == (1e308, 10_000_000_000)  # the saved finite value stays as it was
    assert (profiles["INF"]["cost"], profiles["INF"]["cost_unpriced"]) == (0, 1)  # excluded from cost, not counted as 0
    nan = profiles["NaN"]["components"][0]
    assert (nan["price"], nan["uses"], nan["invalid"]) == (None, None, True)  # only non-finite values become null
    assert profiles["Lista"]["invalid"] is True and profiles["Lista"]["components"] == []
    run = engine.tracker.runs[0]
    assert (run.cost_divine, run.cost.unpriced) == (0.0, 1)
    stored = [row[0] for row in engine.store.db.execute("SELECT cost_json FROM runs")]
    assert stored and not any("Infinity" in text for text in stored)  # map cost was rewritten on startup
    assert any(name.endswith("pre_migration.db") for name in _backups(tmp_path))  # backed up first
    messages = [r.getMessage() for r in caplog.records if r.name.startswith("truediv")]
    assert not any("INF" in text or "NaN\"" in text for text in messages)  # log without free text (IDs only)
    cost = engine.costs.entry_cost()  # the next map with the poisoned active strategy does not break
    assert cost.total == 0.0 and cost.unpriced == 1
    engine.store.close()


def test_second_opening_does_not_rewrite_or_warn_again(tmp_path, caplog, monkeypatch):
    _poison(tmp_path)
    _engine(tmp_path).store.close()
    before = (_backups(tmp_path), [r for r in sqlite3.connect(tmp_path / "truediv.db").execute("SELECT cost_json FROM runs")])
    monkeypatch.setattr(costs, "_WARNED", set())
    caplog.clear()  # warnings from the second startup only
    with caplog.at_level(logging.WARNING, logger="truediv.store"):
        _engine(tmp_path).store.close()
    after = (_backups(tmp_path), [r for r in sqlite3.connect(tmp_path / "truediv.db").execute("SELECT cost_json FROM runs")])
    assert after == before and not [r for r in caplog.records if r.name == "truediv.store"]


def test_names_with_nan_or_infinity_are_not_mistaken_for_broken_costs(tmp_path, caplog):
    good = json.dumps(RunCost("profile", [CostLine("Remnant of Infinity NaN", 2, 0.5)], "Fernanda").to_dict())
    engine = _engine(tmp_path)
    engine.store.save(Run(1, "MapPit", 7, T0), engine.session_id)
    engine.store.close()
    db = sqlite3.connect(tmp_path / "truediv.db")
    db.execute("UPDATE runs SET cost_json = ?", (good,))
    db.commit()
    db.close()
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="truediv.store"):
        reopened = _engine(tmp_path)
    # Same values (the engine may rewrite a map when closing it, with 2.0 instead of 2): the check did not touch them.
    assert json.loads(reopened.store.db.execute("SELECT cost_json FROM runs").fetchone()[0]) == json.loads(good)
    assert _backups(tmp_path) == [] and not [r for r in caplog.records if r.name == "truediv.store"]
    assert reopened.tracker.runs[0].cost_divine == 1.0
    reopened.store.close()


def test_malformed_or_non_object_map_cost_does_not_break_the_opening(tmp_path):
    _poison(tmp_path, extra_costs=((8, '{"lines": [1'), (9, "[1, 2]")))
    engine = _engine(tmp_path)
    # Unreadable cost is an unknown amount: exclude the map from the sum, count it, and mark session profit "?"
    # (it used to be a firm map "with no cost", overstating profit).
    assert {run.seed for run in engine.tracker.runs} == {7} == {record["seed"] for record in engine.store.history()}
    engine.publish(force=True)
    assert engine.emitted[-1]["session"]["unreadable"] == 2 and engine.emitted[-1]["confidence"]["level"] == "unknown"
    _strict(json.dumps(engine.emitted[-1], allow_nan=False))
    engine.store.close()


def test_stored_strategy_goes_back_through_validation_when_saved():
    """Save the output of `profiles()` again through the editor and pass it through `validate_profile`: the value
    over the cap is rejected (the player corrects it), and a valid value comes back unchanged."""
    stored = costs.stored_profile({"id": 1, **QA_PROFILE})
    with pytest.raises(InvalidProfile, match="Informe um preço menor que"):
        validate_profile({"name": stored["name"], "components": stored["components"]}, None)
    good = {"name": "ok", "components": [{"kind": "manual", "label": "W", "price": 3.0, "unit": "div", "quantity": 1.0}]}
    again = costs.stored_profile({"id": 2, **validate_profile(good, None)})
    assert validate_profile({"name": again["name"], "components": again["components"]}, None) == good


@pytest.mark.parametrize(("fields", "unpriced"), [({"price": 0}, False), ({"quantity": 0}, True)])
def test_legacy_zero_price_is_known_on_new_maps_when_quantity_is_valid(fields, unpriced):
    component = {"kind": "manual", "label": "Waystone", "price": 2, "unit": "div", "quantity": 1, **fields}
    profile = costs.stored_profile({"id": 1, "name": "Old strategy", "components": [component]})
    cost = costs.price_profile(profile, _catalog(500))
    assert (cost.total, cost.lines[0].unpriced) == (0, unpriced)
    assert all(profile["components"][0][key] == value for key, value in fields.items())


def test_poisoned_strategy_can_be_fixed_and_the_unreadable_one_deleted(tmp_path):
    profile_id = _poison(tmp_path)
    engine = _engine(tmp_path)
    fixed = {"name": "INF", "components": [{"kind": "manual", "label": "INF", "price": 2, "unit": "div", "quantity": 1}]}
    engine.commands.put({"cmd": "profile_save", "profile": fixed, "id": profile_id})
    unreadable = next(p["id"] for p in engine.store.profiles() if p["name"] == "Lista")
    engine.commands.put({"cmd": "profile_delete", "id": unreadable, "confirm": True})
    assert engine._handle_commands() is False and _errors(engine) == []
    names = {p["name"]: p for p in engine.store.profiles()}
    assert set(names) == {"INF", "NaN"}
    assert "invalid" not in names["INF"]["components"][0] and names["INF"]["components"][0]["price"] == 2.0
    engine.store.close()


def test_active_strategy_with_an_invalid_tablet_still_registers_the_map(tmp_path):
    """Cost validation: with the tablet saved as `uses: Infinity` (becomes None) active, `entry_cost` called
    `int(None)`, the tracker fell back to its safe path, and no maps were recorded."""
    _poison(tmp_path)
    engine = _engine(tmp_path)
    nan_id = next(p["id"] for p in engine.store.profiles() if p["name"] == "NaN")
    engine.commands.put({"cmd": "profile_activate", "id": nan_id})
    engine.commands.put({"cmd": "tablet_new", "id": nan_id, "key": f"{nan_id}:T"})
    assert engine._handle_commands() is False
    assert _errors(engine) == ["Tábua não encontrada."]  # the invalid tablet has no count to reset
    at = T0.replace(hour=13)
    engine.tail.events = [AreaGenerated(at, "MapSteppe", 11), AreaLoaded(at, "MapSteppe", 11)]
    engine._feed_log()
    run = engine.tracker.current
    assert run is not None and (run.area, run.seed) == ("MapSteppe", 11)
    assert (run.cost.total, run.cost.unpriced) == (0.0, 1)
    assert "tablet_uses" not in {key for (key,) in engine.store.db.execute("SELECT key FROM settings")} or \
        f"{nan_id}:T" not in json.loads(engine.store.setting("tablet_uses") or "{}")
    engine.store.close()


def test_failed_backup_skips_the_rewrite_instead_of_breaking_the_opening(tmp_path, monkeypatch, caplog):
    from truediv import db_backup

    _poison(tmp_path)

    def broken(*args, **kwargs):
        raise db_backup.BackupError("disco cheio")

    monkeypatch.setattr(db_backup, "backup", broken)
    with caplog.at_level(logging.WARNING, logger="truediv.store"):
        engine = _engine(tmp_path)  # opens even without the backup
    assert any("não regravados" in r.getMessage() for r in caplog.records if r.name == "truediv.store")
    assert b"Infinity" in (tmp_path / "truediv.db").read_bytes()  # without a backup, the database was untouched
    assert engine.tracker.runs[0].cost.unpriced == 1  # reading still neutralizes it
    engine.store.close()


def test_components_that_are_not_a_list_do_not_break_the_strategy_list():
    for raw in (5, "texto", {"kind": "manual"}):
        found = costs.stored_profile({"id": 3, "name": "x", "components": raw})
        assert found["invalid"] is True and found["components"] == []
