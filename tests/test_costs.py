from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3

import pytest

from truediv.contracts import CatalogItem, PriceSnapshot
from truediv.cost_desk import CostDesk
from truediv.costs import InvalidProfile, price_profile, validate_profile
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.runs import Run, RunTracker, Stack
from truediv.store import RunStore

T0 = datetime(2026, 11, 24, 12, 0, tzinfo=timezone(timedelta(hours=-3)))
HIDEOUT = ("HideoutRemidusMonastery_", 1)


class FakeCatalog:
    def __init__(self):
        self._items = {
            "exalted": CatalogItem("exalted", "Exalted Orb", "Currency", Path("x.png"), 0.002, 1.0),
            "ancient-crisis-fragment": CatalogItem("ancient-crisis-fragment", "Ancient Crisis Fragment", "Fragments", Path("x.png"), 0.8, 400.0),
        }

    def items(self):
        return list(self._items.values())

    def get(self, item_id):
        return self._items.get(item_id)

    def snapshot(self):
        return PriceSnapshot("Runes of Aldur", "2026-11-24T00:00:00Z", 500.0, "test")


PROFILE = {
    "name": "T15 boss",
    "components": [
        {"kind": "catalog", "item_id": "ancient-crisis-fragment", "quantity": 2},
        {"kind": "manual", "label": "Waystone T15", "price": 100, "unit": "ex"},
        {"kind": "tablet", "label": "Breach Tablet", "price": 3, "unit": "div", "uses": 10},
    ],
}


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def go(tracker, area, seed, start, loaded):
    tracker.feed(AreaGenerated(at(start), area, seed))
    tracker.feed(AreaLoaded(at(loaded), area, seed))


def test_profile_prices_catalog_manual_in_exalted_and_tablet_per_use():
    catalog = FakeCatalog()
    cost = price_profile(validate_profile(PROFILE, catalog), catalog)
    assert [round(line.total, 4) for line in cost.lines] == [1.6, 0.2, 0.3]
    assert round(cost.total, 4) == 2.1 and cost.profile == "T15 boss"


@pytest.mark.parametrize("bad", [
    {"name": "", "components": []},
    {"name": "x", "components": [{"kind": "catalog", "item_id": "nope", "quantity": 1}]},
    {"name": "x", "components": [{"kind": "manual", "label": "w", "price": -1, "unit": "div"}]},
    {"name": "x", "components": [{"kind": "tablet", "label": "t", "price": 1, "unit": "div", "uses": 0}]},
    {"name": "x", "components": [{"kind": "shell", "label": "rm"}]},
])
def test_invalid_profiles_are_rejected(bad):
    with pytest.raises(InvalidProfile):
        validate_profile(bad, FakeCatalog())


def test_validation_drops_unknown_fields():
    clean = validate_profile({**PROFILE, "id": 99, "extra": "x"}, FakeCatalog())
    assert set(clean) == {"name", "components"}


def test_run_freezes_active_cost_and_records_consumption_as_suggestion():
    catalog = FakeCatalog()
    cost = price_profile(validate_profile(PROFILE, catalog), catalog)
    tracker = RunTracker(lambda: cost)
    tracker.snapshot({"ancient-crisis-fragment": Stack(5, 0.8), "exalted": Stack(20, 0.002)})
    tracker.snapshot({"ancient-crisis-fragment": Stack(3, 0.8), "exalted": Stack(20, 0.002)})  # used 2 at the monolith
    go(tracker, "MapIceCave", 7, 0, 2)
    run = tracker.current
    assert run.cost is cost
    assert run.consumed == {"ancient-crisis-fragment": Stack(2, 0.8)}
    go(tracker, *HIDEOUT, 60, 62)
    tracker.snapshot({"ancient-crisis-fragment": Stack(3, 0.8), "exalted": Stack(26, 0.002)})
    assert round(run.profit_divine, 4) == round(6 * 0.002 - 2.1, 4)


def test_desk_switches_run_cost_to_suggestion_and_persists(tmp_path):
    catalog = FakeCatalog()
    store = RunStore(tmp_path / "runs.db")
    desk = CostDesk(store, catalog)
    desk.handle("profile_save", {"profile": PROFILE}, RunTracker())
    profile_id = store.profiles()[0]["id"]
    desk.handle("profile_activate", {"id": profile_id}, RunTracker())
    tracker = RunTracker(desk.active_cost)
    tracker.snapshot({"ancient-crisis-fragment": Stack(4, 0.8)})
    tracker.snapshot({"ancient-crisis-fragment": Stack(3, 0.8)})
    go(tracker, "MapPit", 9, 0, 1)
    run = tracker.current
    assert round(run.cost_divine, 4) == 2.1
    desk.handle("run_cost", {"started_at": run.started_at.isoformat(), "seed": 9, "source": "suggestion"}, tracker)
    assert run.cost.source == "suggestion" and round(run.cost_divine, 4) == 0.8
    saved = store.history()[0]
    assert saved["cost"].source == "suggestion" and saved["consumed"] == {"ancient-crisis-fragment": [1, 0.8]}


def test_old_database_gets_new_columns(tmp_path):
    path = tmp_path / "old.db"
    db = sqlite3.connect(path)
    db.execute("""CREATE TABLE runs (started_at TEXT NOT NULL, seed INTEGER NOT NULL, area TEXT NOT NULL,
        ended_at TEXT, entries INTEGER NOT NULL, deaths INTEGER NOT NULL, map_seconds REAL NOT NULL,
        loot_divine REAL NOT NULL, loot_json TEXT NOT NULL, missing_segments INTEGER NOT NULL,
        PRIMARY KEY (started_at, seed))""")
    db.execute(
        "INSERT INTO runs VALUES ('2026-11-23T10:00:00-03:00', 1, 'MapPit', NULL, 1, 0, 60, 0.5, ?, 0)",
        ('{"chaos": [2, 0.25]}',),
    )
    db.commit()
    db.close()
    record = RunStore(path).history()[0]
    assert record["loot"] == {"chaos": [2, 0.25]} and record["loot_divine"] == 0.5
    assert record["cost"] is None and record["consumed"] == {}


# F15: old map outside the latest 500 (the screen's `history` has a limit; the cost lookup has none)
def _desk_with_old_map(tmp_path, newer):
    """An old map and `newer` newer maps, all outside the tracker (another session)."""
    store = RunStore(tmp_path / "runs.db")
    store.db.execute("PRAGMA synchronous = OFF")  # many maps: test database, with no waiting for disk
    desk = CostDesk(store, FakeCatalog())
    desk.handle("profile_save", {"profile": PROFILE}, RunTracker())
    for number in range(newer + 1):
        store.save(Run(number + 1, "MapPit", 1000 + number, T0 + timedelta(minutes=10 * number),
                       T0 + timedelta(minutes=10 * number + 5), loot={"exalted": Stack(1, 0.002)},
                       consumed={"exalted": Stack(3, 0.002)}))
    return store, desk


@pytest.mark.parametrize("newer", [0, 499, 500, 700])
def test_cost_of_an_old_map_is_found_by_its_key_whatever_came_after_it(tmp_path, newer):
    store, desk = _desk_with_old_map(tmp_path, newer)
    old = {"started_at": T0.isoformat(), "seed": 1000}
    profile_id = store.profiles()[0]["id"]
    assert desk.handle("run_cost", {**old, "source": "profile", "profile_id": profile_id}, RunTracker())
    total = price_profile(store.profiles()[0], FakeCatalog()).total
    assert store.run_record(T0.isoformat(), 1000)["cost"].total == pytest.approx(total)
    desk.handle("run_cost", {**old, "source": "suggestion"}, RunTracker())  # use the consumption saved with the map
    assert store.run_record(T0.isoformat(), 1000)["cost"].total == pytest.approx(0.006)
    assert sum(1 for (cost,) in store.db.execute("SELECT cost_json FROM runs") if cost) == 1, "só o mapa pedido mudou"


@pytest.mark.parametrize("key", [
    {"started_at": T0.isoformat(), "seed": 999}, {"started_at": "2020-01-01T00:00:00+00:00", "seed": 1000},
    {"started_at": T0.isoformat(), "seed": "1000"}, {"started_at": T0.isoformat(), "seed": True},
    {"started_at": T0.isoformat(), "seed": 1000.0}, {"started_at": T0.isoformat(), "seed": 2 ** 70},
    {"started_at": T0.isoformat(), "seed": [1000]}, {"seed": 1000}, {"started_at": T0.isoformat()},
])
def test_cost_of_a_map_that_does_not_exist_is_a_clear_error_and_changes_nothing(tmp_path, key):
    store, desk = _desk_with_old_map(tmp_path, 1)
    with pytest.raises(InvalidProfile, match="Mapa não encontrado"):
        desk.handle("run_cost", {**key, "source": "none"}, RunTracker())
    assert store.run_record(key.get("started_at"), key.get("seed")) is None
    assert store.db.execute("SELECT COUNT(*) FROM runs WHERE cost_json IS NOT NULL").fetchone() == (0,)


@pytest.mark.parametrize("extra", [{}, {"confirm": False}, {"confirm": None}, {"confirm": 1}, {"confirm": "true"}, {"confirm": [True]}])
def test_strategy_is_deleted_only_with_the_confirmation_in_the_request(tmp_path, extra):
    """The screen shows the dialog and the engine enforces it. Without `confirm: true` in the request, nothing is removed."""
    store, tracker = RunStore(tmp_path / "db.sqlite"), RunTracker()
    desk = CostDesk(store, FakeCatalog())
    desk.handle("profile_save", {"profile": PROFILE}, tracker)
    profile_id = store.profiles()[0]["id"]
    desk.handle("profile_activate", {"id": profile_id}, tracker)
    with pytest.raises(InvalidProfile, match="falta confirmar a exclusão"):
        desk.handle("profile_delete", {"id": profile_id, **extra}, tracker)
    assert [p["id"] for p in store.profiles()] == [profile_id] and desk.active_id() == profile_id
    assert desk.handle("profile_delete", {"id": profile_id, "confirm": True}, tracker) == "Estratégia removida."
    assert store.profiles() == [] and desk.active_id() is None
    store.close()
