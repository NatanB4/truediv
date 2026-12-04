"""F4 and F10 in the engine: area level and loading time, from Client.txt to SQLite."""

from datetime import datetime, timedelta, timezone
import sqlite3

from truediv.log_watcher import AreaGenerated, AreaLoaded, AreaWatcher, Death
from truediv.runs import RunTracker
from truediv.sessions import SessionStore
from truediv.store import RunStore

PREFIX = "2026/11/23 05:08:09 123794375 2caa22f9 [DEBUG Client 34116] "
T0 = datetime(2026, 11, 24, 12, 0, tzinfo=timezone.utc)
HIDEOUT = "HideoutRemidusMonastery_"


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def test_watcher_reads_level_and_loading_duration():
    watcher = AreaWatcher()
    lines = ['Generating level 79 area "MapPit" with seed 240446755', "[SCENE] Set Source [Pit]",
             "[LOADING SCREEN] (Pit) Duration = 9.65118 seconds"]
    generated, _, loaded = (watcher.feed(PREFIX + line) for line in lines)
    assert isinstance(generated, AreaGenerated) and generated.level == 79 and generated.area == "MapPit"
    assert isinstance(loaded, AreaLoaded) and loaded.loading_seconds == 9.65118 and loaded.seed == 240446755


def _visit(tracker, area, seed, start, loading, level=79):
    tracker.feed(AreaGenerated(at(start), area, seed, 65 if area == HIDEOUT else level))
    tracker.feed(AreaLoaded(at(start + loading), area, seed, loading))


def test_run_keeps_map_level_and_loading_inside_its_window():
    tracker = RunTracker()
    _visit(tracker, "MapPit", 1, 0, 8.0, level=80)  # loading before the session belongs to no run
    _visit(tracker, HIDEOUT, 1, 300, 2.0)
    _visit(tracker, "MapPit", 1, 400, 1.5)  # on re-entry, the Hideout level (65) does not replace the map level
    tracker.feed(Death(at(450), "eu"))
    _visit(tracker, HIDEOUT, 1, 500, 3.0)  # loading right after the death
    _visit(tracker, "MapIceCave", 2, 700, 6.0, level=81)  # loading the next map still belongs to the previous run
    first, second = tracker.runs
    assert (first.area_level, second.area_level) == (80, 81)
    assert first.loading_seconds == 2.0 + 1.5 + 3.0 + 6.0
    assert first.death_seconds == 3.0
    assert second.loading_seconds == 0.0
    # Map, Hideout, and loading cover the run window (from map load to the next map load).
    window = (second.started_at - first.started_at).total_seconds()
    assert abs(first.map_seconds + first.hideout_seconds + first.loading_seconds - window) <= 1


def test_store_migrates_old_database_once_with_backup(tmp_path):
    path = tmp_path / "truediv.db"
    old = sqlite3.connect(path)
    old.execute("""CREATE TABLE runs (started_at TEXT NOT NULL, seed INTEGER NOT NULL, area TEXT NOT NULL,
        ended_at TEXT, entries INTEGER NOT NULL, deaths INTEGER NOT NULL, map_seconds REAL NOT NULL,
        loot_divine REAL NOT NULL, loot_json TEXT NOT NULL, missing_segments INTEGER NOT NULL,
        PRIMARY KEY (started_at, seed))""")
    old.execute("INSERT INTO runs VALUES (?, 1, 'MapPit', ?, 1, 0, 300, 0, '{}', 0)", (at(0).isoformat(), at(600).isoformat()))
    old.commit()
    old.close()

    RunStore(path).close()
    RunStore(path).close()  # idempotent: the second start does not migrate or copy again
    assert len(list(tmp_path.glob("backups/truediv-*-pre_migration.db"))) == 1
    store = RunStore(path)
    record = store.history()[0]
    assert record["area_level"] is None
    assert store.stats_records()[0]["loading_seconds"] is None  # unmeasured, not zero
    store.close()


def test_level_and_loading_round_trip_and_continue_session(tmp_path):
    store = RunStore(tmp_path / "truediv.db")
    sessions = SessionStore(store)
    session = sessions.create("teste", at(0))
    tracker = RunTracker()
    tracker.snapshot({})
    _visit(tracker, "MapPit", 1, 0, 8.0, level=82)
    _visit(tracker, HIDEOUT, 1, 300, 2.5)
    tracker.snapshot({})
    tracker.close_session(at(400))
    store.save(tracker.runs[0], session)
    record = store.stats_records()[0]
    assert (record["area_level"], record["loading_seconds"], record["death_seconds"]) == (82, 2.5, 0.0)
    assert store.history()[0]["area_level"] == 82
    run = sessions.runs(session)[0]
    assert (run.area_level, run.loading_seconds) == (82, 2.5)
    store.close()
