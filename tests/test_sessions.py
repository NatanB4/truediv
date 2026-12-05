"""Player sessions: migration, startup, new, resume, delete, and per-session stats."""

from datetime import datetime, timedelta, timezone
import sqlite3

import pytest

from history_world import World, freeze, screen
from test_engine_resilience import _engine
from truediv import db_backup, db_schema
from truediv.engine_data import DataMixin
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.quality_store import QualityStore
from truediv.runs import Run, RunTracker, Stack
from truediv.sessions import OPEN_RECENT_SETTING, SessionStore, log_boundaries, migrate
from truediv.store import RunStore

from test_engine_reset import T0, FakeEngine, play_one_map

class ImagesEngine(FakeEngine, DataMixin):
    pass


BRT = timezone(timedelta(hours=-3))


def _old_run(store, at, seed, loot=1.0):
    """Run saved as in the pre-session database (no session_id)."""
    store.save(Run(seed, "MapPit", seed, at, at + timedelta(minutes=5), map_seconds=300,
                   loot={"divine": Stack(1, loot)}))


def _pre_session_db(path):
    """Old-format database: runs table with no session_id column."""
    db = sqlite3.connect(path)
    db.execute("""CREATE TABLE runs (started_at TEXT NOT NULL, seed INTEGER NOT NULL, area TEXT NOT NULL,
                  ended_at TEXT, entries INTEGER NOT NULL, deaths INTEGER NOT NULL, map_seconds REAL NOT NULL,
                  loot_divine REAL NOT NULL, loot_json TEXT NOT NULL, missing_segments INTEGER NOT NULL,
                  PRIMARY KEY (started_at, seed))""")
    for seed, hours in ((1, 30), (2, 20), (3, 2), (4, 1)):
        at = (T0 - timedelta(hours=hours)).isoformat()
        db.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?,?)",
                   (at, seed, "MapPit", at, 1, 0, 300, 1.0, '{"divine": [1, 1.0]}', 0))
    db.commit()
    db.close()


def test_migration_splits_old_runs_by_the_log_backs_up_and_is_idempotent(tmp_path):
    path = tmp_path / "truediv.db"
    _pre_session_db(path)
    log = tmp_path / "truediv.log"
    log.write_text(
        f"{(T0 - timedelta(hours=25)).astimezone(BRT):%Y-%m-%d %H:%M:%S%z} Lendo C:/x/Client.txt.\n"
        f"{(T0 - timedelta(hours=3)).astimezone(BRT):%Y-%m-%d %H:%M:%S%z} Sessão arquivada e zerada.\n"
        "linha sem data\n", encoding="utf-8")
    store = RunStore(path)
    assert list(tmp_path.glob("backups/truediv-*-pre_migration.db")), "backup antes de migrar, na mesma pasta"

    assert migrate(store, log_boundaries([log])) == 3
    sessions = SessionStore(store).list()
    assert [s["maps"] for s in sessions] == [2, 1, 1]  # most recent first
    assert [(s["name"], s["name_kind"]) for s in sessions] == [("", "date"), ("", "date"), ("", "previous")]
    assert store.db.execute("SELECT COUNT(*) FROM runs WHERE session_id IS NULL").fetchone()[0] == 0

    assert migrate(store, log_boundaries([log])) == 0
    store.close()
    again = RunStore(path)  # reopening creates no extra backup or session
    assert len(list(tmp_path.glob("backups/truediv-*-pre_migration.db"))) == 1
    assert len(SessionStore(again).list()) == 3
    again.close()


def test_migration_without_log_puts_everything_in_previous(tmp_path):
    store = RunStore(tmp_path / "truediv.db")
    _old_run(store, T0, 1)
    _old_run(store, T0 + timedelta(hours=1), 2)
    assert migrate(store, log_boundaries([tmp_path / "missing.log"])) == 1
    assert [(s["name"], s["name_kind"], s["maps"]) for s in SessionStore(store).list()] == [("", "previous", 2)]


def test_first_open_creates_an_empty_active_session_without_prompt(tmp_path):
    engine = FakeEngine(tmp_path)
    assert engine.session_prompt is None
    assert engine.session_info()["id"] == engine.session_id
    assert SessionStore(engine.store).list()[0]["maps"] == 0


@pytest.mark.parametrize("legacy_runs", [False, True], ids=["new-database", "pre-versioned-runs"])
def test_schema_10_to_11_recognizes_legacy_defaults_and_preserves_typed_names(tmp_path, legacy_runs):
    path = tmp_path / "truediv.db"
    if legacy_runs:
        _pre_session_db(path)
    with sqlite3.connect(path) as db:
        db_schema.migrate(db, migrations=db_schema.MIGRATIONS[:10])
        history_start = "2026-11-25T09:00:00-03:00"
        history_end = "2026-11-25T09:12:00-03:00"
        db.executemany("INSERT INTO sessions (name, started_at, ended_at, league) VALUES (?, ?, ?, ?)", [
            ("Anterior", history_start, history_end, None),
            ("02/12 16:19", "2026-12-02T16:19:51-03:00", None, "Runes of Aldur"),
            ("02/12 16:19", "2026-12-02T17:19:51-03:00", None, "Runes of Aldur"),
            ("Anterior", "2026-12-03T18:00:00-03:00", None, None),
        ])
        db.execute("""INSERT INTO runs (session_id, started_at, ended_at, seed, area, entries, deaths, map_seconds,
                                        loot_divine, loot_json, missing_segments)
                      VALUES (1, ?, ?, 42, 'MapPit', 1, 0, 720, 0, '{}', 0)""", (history_start, history_end))
        assert db_schema.version(db) == 10
    db.close()

    store = RunStore(path)
    try:
        assert db_schema.version(store.db) == db_schema.SCHEMA_VERSION
        by_id = {row["id"]: row for row in SessionStore(store).list()}
        assert [(by_id[i]["name"], by_id[i]["name_kind"]) for i in range(1, 5)] == [
            ("Anterior", "previous"), ("02/12 16:19", "date"), ("02/12 16:19", None), ("Anterior", None),
        ]
        assert by_id[1]["maps"] == 1
    finally:
        store.close()


@pytest.mark.parametrize("legacy_columns", [
    pytest.param("", id="minimal-restored-runs"),
    pytest.param("finished_at TEXT,", id="noncanonical-end-column"),
])
@pytest.mark.parametrize("version", [10, 11], ids=["before-name-migration", "after-name-migration"])
def test_restored_incomplete_runs_degrade_without_losing_their_session(tmp_path, legacy_columns, version):
    path = tmp_path / "truediv.db"
    source = tmp_path / "historical.db"
    with sqlite3.connect(source) as db:
        db.execute(f"""CREATE TABLE runs (started_at TEXT NOT NULL, seed INTEGER NOT NULL,
                                          {legacy_columns} PRIMARY KEY (started_at, seed))""")
        db_schema.migrate(db, migrations=db_schema.MIGRATIONS[:10])
        db.executemany("INSERT INTO sessions (name, started_at, ended_at) VALUES (?, ?, ?)", [
            ("Anterior", "2026-11-25T09:00:00-03:00", "2026-11-25T09:00:00-03:00"),
            ("02/12 16:19", "2026-12-02T16:19:51-03:00", None),
            ("02/12 16:19", "2026-12-02T17:19:51-03:00", None),
        ])
        db.execute("INSERT INTO runs (started_at, seed, session_id) VALUES (?, 42, 1)", ("2026-11-25T09:00:00-03:00",))
        if version == 11:
            db_schema.migrate(db, migrations=db_schema.MIGRATIONS[:11])
        assert db_schema.version(db) == version
    db.close()
    RunStore(path).close()
    db_backup.restore(path, source)

    engine = _engine(tmp_path)
    try:
        assert db_schema.version(engine.store.db) == db_schema.SCHEMA_VERSION
        assert engine.store.db.execute("SELECT name, name_kind FROM sessions ORDER BY id").fetchall() == [
            ("Anterior", None), ("02/12 16:19", "date"), ("02/12 16:19", None),
        ]
        assert engine.sessions.get(1)["unreadable"] == 1
        assert engine.store.db.execute("SELECT seed, session_id, ended_at FROM runs").fetchall() == [(42, 1, None)]
        engine.commands.put({"cmd": "unreadable_runs", "session": "all", "range": "all"})
        engine._handle_commands()
        unreadable = next(message for message in engine.emitted if message["type"] == "unreadable_runs")
        assert unreadable["runs"][0]["area"] is None
        engine.commands.put({"cmd": "history", "session": "all", "range": "all"})
        engine._handle_commands()
        history = next(message for message in engine.emitted if message["type"] == "history")
        row, = history["incomplete_runs"]
        assert row["started_at"] == "2026-11-25T09:00:00-03:00"
        assert all(row[field] is None for field in ("name", "entries", "deaths", "loot_divine", "seconds"))
        assert history["totals"]["runs"] == 0 and history["totals"]["unreadable"] == 1
        engine._flush_background_logs()
        assert "ended_at" in (tmp_path / "truediv.log").read_text(encoding="utf-8")
    finally:
        engine.store.close()

    backup, = tmp_path.glob("backups/*-pre_migration.db")
    copy = sqlite3.connect(backup)
    try:
        assert db_schema.version(copy) == version
        assert "ended_at" not in {row[1] for row in copy.execute("PRAGMA table_info(runs)")}
        assert copy.execute("SELECT seed, session_id FROM runs").fetchall() == [(42, 1)]
    finally:
        copy.close()


@pytest.mark.parametrize("missing", ["area", "entries", "deaths", "missing_segments", "ended_at"])
def test_restored_run_with_one_missing_column_stays_out_of_totals(tmp_path, missing):
    start, end = "2026-11-25T09:00:00-03:00", "2026-11-25T09:10:00-03:00"
    original = {
        "area": ("TEXT NOT NULL", "MapPit"),
        "ended_at": ("TEXT", end),
        "entries": ("INTEGER NOT NULL", 3),
        "deaths": ("INTEGER NOT NULL", 2),
        "map_seconds": ("REAL NOT NULL", 600),
        "loot_divine": ("REAL NOT NULL", 4.0),
        "loot_json": ("TEXT NOT NULL", '{"divine": [4, 1.0]}'),
        "missing_segments": ("INTEGER NOT NULL", 0),
    }
    path = tmp_path / "truediv.db"
    present = {column: pair for column, pair in original.items() if column != missing}
    with sqlite3.connect(path) as db:
        columns = ", ".join(f"{name} {definition}" for name, (definition, _) in present.items())
        db.execute(f"""CREATE TABLE runs (started_at TEXT NOT NULL, seed INTEGER NOT NULL, {columns},
                                          PRIMARY KEY (started_at, seed))""")
        db_schema.migrate(db, migrations=db_schema.MIGRATIONS[:10])
        db.execute("INSERT INTO sessions (name, started_at, ended_at) VALUES ('Anterior', ?, ?)", (start, end))
        db.execute(f"""INSERT INTO runs (started_at, seed, session_id, {', '.join(present)})
                       VALUES (?, 42, 1, {', '.join('?' for _ in present)})""",
                   (start, *(value for _, value in present.values())))
    db.close()

    engine = _engine(tmp_path)
    try:
        engine.commands.put({"cmd": "history", "session": "all", "range": "all"})
        engine._handle_commands()
        history = next(message for message in engine.emitted if message["type"] == "history")
        assert history["totals"]["loot_divine"] == 0.0
        assert history["totals"]["unreadable"] == 1 and history["total"] == 1
        assert history["runs"] == []
        row, = history["incomplete_runs"]
        assert row["name"] == (None if missing == "area" else "Pit")
        assert row["entries"] == (None if missing == "entries" else 3)
        assert row["deaths"] == (None if missing == "deaths" else 2)
        assert row["seconds"] == (None if missing == "map_seconds" else 600)
        assert row["loot_divine"] is None
        assert engine.sessions.get(1)["unreadable"] == 1
        assert engine.store.db.execute("SELECT repair_missing FROM runs").fetchall() == [(missing,)]
        if missing == "ended_at":
            open_map = Run(2, "MapPit", 43, datetime.fromisoformat(end), map_seconds=60,
                           loot={"divine": Stack(1, 1.0)})
            engine.store.save(open_map, engine.session_id)
            engine.store.commit()
    finally:
        engine.store.close()
    if missing == "ended_at":
        reopened = RunStore(path)
        try:
            visible, = reopened.history()
            assert visible["seed"] == 43 and visible["ended_at"] is None
        finally:
            reopened.close()


def test_generated_session_names_use_the_start_instant_and_typed_names_survive_reopen(tmp_path, monkeypatch):
    freeze(monkeypatch)
    engine = FakeEngine(tmp_path)
    try:
        for _ in range(2):
            info = engine.session_info()
            saved = SessionStore(engine.store).get(info["id"])
            assert info["name"] == saved["name"] == ""
            assert info["started_at"] == saved["started_at"]
            assert datetime.fromisoformat(info["started_at"]).utcoffset() == BRT.utcoffset(None)
            engine.send(cmd="session_new")
        engine.send(cmd="session_rename", id=engine.session_id, name="02/12 16:19")
    finally:
        engine.store.close()
    reopened = FakeEngine(tmp_path)
    try:
        assert reopened.session_info()["name"] == "02/12 16:19"
        assert reopened.session_info()["name_kind"] is None
    finally:
        reopened.store.close()


def _engine_with_previous_session(tmp_path, mode=None):
    first = FakeEngine(tmp_path)
    if mode:
        first.store.set_setting("session_on_open", mode)
    play_one_map(first.tracker)
    first._persist()
    first.store.close()
    return first.session_id, FakeEngine(tmp_path)


def test_open_asks_and_keeps_the_previous_session_until_the_answer(tmp_path):
    previous, engine = _engine_with_previous_session(tmp_path)
    assert engine.session_prompt["id"] == previous and engine.session_prompt["maps"] == 1
    assert engine.session_id == previous and len(engine.tracker.runs) == 1  # resuming is the safe default
    assert engine.tracker.last_inventory is None
    engine.send(cmd="session_open_choice", choice="continue", remember=True)
    assert engine.session_prompt is None and engine.open_mode == "continue"


def test_startup_prompt_counts_only_unreadable_maps_outside_the_profit(tmp_path, monkeypatch):
    freeze(monkeypatch)
    first = World(_engine(tmp_path))
    session = first.engine.session_id
    try:
        first.add(session, 2)
        first.engine.store.set_setting(OPEN_RECENT_SETTING, "0")
        first.engine.store.db.execute("UPDATE runs SET loot_json = '{' WHERE seed = 5002")
        first.engine.store.db.commit()
    finally:
        first.engine.store.close()
    reopened = World(_engine(tmp_path))
    try:
        prompt = reopened.send(cmd="state")["session_prompt"]
        listed = reopened.send(cmd="sessions")["sessions"][0]
        history = reopened.history(session)
        assert prompt["id"] == listed["id"] == session
        assert prompt.get("unreadable") == listed["unreadable"] == history["totals"]["unreadable"] == 1
        assert prompt["maps"] == listed["maps"] == 2
        assert prompt["profit_divine"] == listed["profit_divine"] == screen(history)["profit"] == 1 - 0.0324
    finally:
        reopened.engine.store.close()


def test_startup_prompt_carries_incomplete_profit_for_readable_maps(tmp_path, monkeypatch):
    freeze(monkeypatch)
    first = World(_engine(tmp_path))
    try:
        first.add(first.engine.session_id, 7)
        first.engine.store.set_setting(OPEN_RECENT_SETTING, "0")
        first.engine.store.db.execute("UPDATE runs SET missing_segments = 1 WHERE seed IN (5002, 5004)")
        first.engine.store.db.commit()
    finally:
        first.engine.store.close()
    reopened = World(_engine(tmp_path))
    try:
        prompt = reopened.send(cmd="state")["session_prompt"]
        assert (prompt["maps"], prompt["unreadable"], prompt.get("profit_level")) == (7, 0, "unknown")
    finally:
        reopened.engine.store.close()


def test_remembered_new_starts_a_clean_session_on_open(tmp_path):
    previous, engine = _engine_with_previous_session(tmp_path, "new")
    assert engine.session_prompt is None
    assert engine.session_id != previous and engine.tracker.runs == []
    assert engine.tracker.last_inventory is None
    old = SessionStore(engine.store).get(previous)
    assert old["ended_at"] is not None and old["maps"] == 1


def test_new_session_has_no_inventory_and_next_reading_is_the_base(tmp_path):
    engine = FakeEngine(tmp_path)
    play_one_map(engine.tracker)
    engine.send(cmd="session_new", name="Farm de breach")
    assert engine.session_info()["name"] == "Farm de breach"
    tracker = engine.tracker
    assert tracker.last_inventory is None and tracker.session_stats(T0)["loot_divine"] == 0
    # Without a read in the new session, the old grid cannot be the baseline: no invented map profit.
    at = T0 + timedelta(hours=1)
    tracker.feed(AreaGenerated(at, "MapPit", 21))
    tracker.feed(AreaLoaded(at, "MapPit", 21))
    tracker.feed(AreaGenerated(at + timedelta(minutes=5), "HideoutRemidusMonastery_", 1))
    tracker.feed(AreaLoaded(at + timedelta(minutes=5), "HideoutRemidusMonastery_", 1))
    tracker.snapshot({"chaos": Stack(99, 0.1)})
    assert tracker.runs[0].missing_segments == 1 and tracker.runs[0].loot == {}
    play_one_map(tracker, T0 + timedelta(hours=2), seed=12)  # the next read becomes the baseline: 10 → 20
    assert tracker.runs[1].loot == {"chaos": Stack(10, 0.1)}


def test_continue_rename_and_delete_sessions(tmp_path):
    engine = ImagesEngine(tmp_path)
    engine.quality, engine.out, engine.crops = QualityStore(engine.store.db), tmp_path / "live", tmp_path / "crops"
    first = engine.session_id
    play_one_map(engine.tracker)
    engine.send(cmd="session_new")
    second = engine.session_id
    play_one_map(engine.tracker, T0 + timedelta(hours=1), seed=12)
    engine._persist()

    engine.send(cmd="session_activate", id=first)
    assert engine.session_id == first and [r.seed for r in engine.tracker.runs] == [11]
    assert engine.tracker.last_inventory is None
    engine.send(cmd="session_rename", id=second, name="  Segunda  ")
    sessions = {s["id"]: s for s in engine.emitted[-1]["sessions"]}
    assert sessions[second]["name"] == "Segunda" and sessions[second]["ended_at"] is not None

    engine.send(cmd="session_rename", id=second, name="   ")
    assert engine.emitted[-1]["type"] == "error"
    engine.send(cmd="session_delete", id=999)
    assert engine.emitted[-1] == {
        "type": "error",
        "code": "engine.session.missing", "params": {},
        "message": "Sessão não encontrada.", "cmd": "session_delete"
    }

    engine.send(cmd="session_delete", id=second, confirm=True, protected=True, mark=engine._forget_preview(second)["mark"])
    assert engine.store.history(session_id=second) == [] and SessionStore(engine.store).get(second) is None
    engine.send(cmd="session_delete", id=first, confirm=True, protected=True,
                mark=engine._forget_preview(first)["mark"])  # the active one: start another, empty
    assert engine.session_id not in (first, second) and engine.tracker.runs == []
    assert engine.store.history() == []


def test_history_and_stats_are_filtered_by_session(tmp_path):
    engine = FakeEngine(tmp_path)
    first = engine.session_id
    for i in range(5):
        _save(engine, first, T0 + timedelta(minutes=10 * i), i, 1.0)
    engine.send(cmd="session_new")
    second = engine.session_id
    _save(engine, second, T0 + timedelta(hours=2), 50, 9.0)

    now = T0 + timedelta(hours=3)
    tracker = RunTracker()
    one = engine.stats.periods(first, tracker, now, False)["all"]
    two = engine.stats.periods(second, tracker, now, False)["all"]
    every = engine.stats.periods(None, tracker, now, False)["all"]
    assert (one["overall"]["runs"], two["overall"]["runs"], every["overall"]["runs"]) == (5, 1, 6)
    assert one["overall"]["p50"] == 1.0
    assert [r["seed"] for r in engine.store.history(session_id=second)] == [50]


def _save(engine, session_id, at, seed, loot):
    engine.store.save(Run(seed, "MapPit", seed, at, at + timedelta(minutes=5), map_seconds=300,
                          loot={"divine": Stack(1, loot)}), session_id)


def _recent_previous(tmp_path, recent=None):
    first = FakeEngine(tmp_path)
    if recent is not None:
        first.store.set_setting("session_open_recent_min", str(recent))
    play_one_map(first.tracker, at=datetime.now().astimezone() - timedelta(minutes=12))
    first._persist()
    first.store.close()
    return first.session_id, FakeEngine(tmp_path)


def test_recent_session_continues_without_asking_and_says_so(tmp_path):
    """One prompt at a time (session startup case 4): a map under 30 min ago resumes without a prompt, with the warning."""
    previous, engine = _recent_previous(tmp_path)
    assert engine.session_prompt is None and engine.session_id == previous
    assert engine.session_resumed["id"] == previous and engine.session_resumed["last_at"]
    assert engine.session_info()["open_recent"] == 30
    engine.send(cmd="session_new")
    assert engine.session_resumed is None  # the warning disappears when the player changes sessions


def test_recent_window_zero_always_asks(tmp_path):
    previous, engine = _recent_previous(tmp_path, recent=0)
    assert engine.session_prompt["id"] == previous and engine.session_resumed is None
    engine.send(cmd="session_open_recent", value=15)
    assert engine.open_recent == 15
    engine.send(cmd="session_open_recent", value=7)
    assert engine.emitted[-1]["type"] == "error" and engine.open_recent == 15
