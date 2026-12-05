"""Database backup, schema version, and restore (W2). Data integrity: synthetic sample database,
mid-backup failure, full disk, and restoration of an older version."""

from contextlib import closing
from datetime import datetime, timedelta, timezone
import errno
import os
import queue
import sqlite3
from types import SimpleNamespace

import pytest

from truediv import db_backup, db_schema, engine_lock
from truediv.engine import Engine
from truediv.quality_store import QualityStore
from truediv.runs import Run, Stack
from truediv.sessions import SessionStore
from truediv.store import RunStore

T0 = datetime(2026, 11, 27, 10, 0, tzinfo=timezone.utc)
NOW = datetime(2026, 11, 27, 12, 0, 0)

# Unversioned schema (original runs columns only) with one saved run.
OLD_SCHEMA = """
CREATE TABLE runs (started_at TEXT NOT NULL, seed INTEGER NOT NULL, area TEXT NOT NULL, ended_at TEXT,
    entries INTEGER NOT NULL, deaths INTEGER NOT NULL, map_seconds REAL NOT NULL, loot_divine REAL NOT NULL,
    loot_json TEXT NOT NULL, missing_segments INTEGER NOT NULL, PRIMARY KEY (started_at, seed));
INSERT INTO runs VALUES ('2026-11-20T10:00:00+00:00', 7, 'MapIceCave', '2026-11-20T10:05:00+00:00',
    1, 0, 300.0, 2.5, '{"chaos": [25, 0.1]}', 0);
"""


def sample_db(path, runs=3):
    """Synthetic sample database with runs, session, and reads as the engine leaves them."""
    store = RunStore(path)
    session = SessionStore(store).create("Sessão de teste", T0)
    for i in range(runs):
        run = Run(i + 1, "MapPit", 100 + i, T0 + timedelta(minutes=10 * i), T0 + timedelta(minutes=10 * i + 5),
                  loot={"chaos": Stack(10 + i, 0.1)})
        store.save(run, session)
    QualityStore(store.db).add_read(T0, "volta", session, {"chaos": Stack(5, 0.1)})
    return store


def count(path, table="runs"):
    with sqlite3.connect(path) as db:
        return db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_backup_is_a_consistent_checked_copy_with_the_schema_version(tmp_path):
    store = sample_db(tmp_path / "truediv.db")
    made = db_backup.backup(store.db, tmp_path / "backups", "daily", NOW)
    assert made.name == "truediv-20261127-120000-daily.db"
    assert count(made) == 3 and count(made, "inventory_reads") == 1 and count(made, "sessions") == 1
    assert db_backup.schema_version(made) == db_schema.SCHEMA_VERSION
    assert not list((tmp_path / "backups").glob("*.partial"))


def test_backup_ignores_an_open_write_transaction_of_another_connection(tmp_path):
    store = sample_db(tmp_path / "truediv.db")
    writer = sqlite3.connect(tmp_path / "truediv.db")
    writer.execute("BEGIN IMMEDIATE")
    writer.execute("DELETE FROM runs")  # not confirmed yet
    made = db_backup.backup(store.db, tmp_path / "backups", "daily", NOW)
    writer.rollback()
    writer.close()
    assert count(made) == 3


class _FailingDb:
    """Fake connection: write part of the backup and then fail (I/O error or full disk)."""

    def __init__(self, message):
        self.message = message

    def backup(self, target, **options):
        target.execute("CREATE TABLE half (x)")
        target.commit()
        raise sqlite3.OperationalError(self.message)


@pytest.mark.parametrize("message", ["disk I/O error", "database or disk is full"])
def test_failure_in_the_middle_of_the_backup_leaves_no_file_and_keeps_old_copies(tmp_path, message):
    store = sample_db(tmp_path / "truediv.db")
    old = db_backup.backup(store.db, tmp_path / "backups", "daily", NOW - timedelta(days=1))
    with pytest.raises(db_backup.BackupError):
        db_backup.backup(_FailingDb(message), tmp_path / "backups", "daily", NOW)
    assert [b.path for b in db_backup.list_backups(tmp_path / "backups")] == [old]
    assert not list((tmp_path / "backups").glob("*.partial")) and count(old) == 3


def test_disk_full_when_naming_the_copy_cleans_up_the_partial_file(tmp_path, monkeypatch):
    store = sample_db(tmp_path / "truediv.db")

    def full(src, dst):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(db_backup.os, "replace", full)
    with pytest.raises(db_backup.BackupError):
        db_backup.backup(store.db, tmp_path / "backups", "daily", NOW)
    assert not list((tmp_path / "backups").iterdir())


def test_daily_backup_once_per_day_and_engine_job_never_raises(tmp_path, monkeypatch):
    store = sample_db(tmp_path / "truediv.db")
    folder = tmp_path / "backups"
    assert db_backup.daily(store.db, folder, NOW) is not None
    assert db_backup.daily(store.db, folder, NOW + timedelta(hours=3)) is None
    job = db_backup.DailyJob(store.db, folder)
    assert job.tick(100.0, busy=True) is None  # in a map: wait
    monkeypatch.setattr(db_backup, "daily", lambda db, f: (_ for _ in ()).throw(db_backup.BackupError("disco cheio")))
    assert "não feita" in job.tick(100.0, busy=False)
    assert job.tick(130.0, busy=False) is None  # only check again after a minute


def test_daily_job_logs_the_original_write_error_with_its_traceback(tmp_path, monkeypatch, caplog):
    store = sample_db(tmp_path / "truediv.db")
    error = OSError(errno.ENOSPC, "causa interna da cópia diária")

    def full(_fd):
        raise error

    with closing(store):
        monkeypatch.setattr(db_backup.os, "fsync", full)
        job = db_backup.DailyJob(store.db, tmp_path / "backups")
        for tick in (100.0, 160.0):
            assert "cópia não feita" in job.tick(tick, busy=False)
    records = [record for record in caplog.records if record.exc_info]
    assert len(records) == 1 and records[0].exc_info[2] is not None
    assert records[0].exc_info[1].__cause__ is error


def test_engine_flushes_pending_logs_when_a_command_closes_it(tmp_path):
    engine = Engine.__new__(Engine)
    engine.out = tmp_path
    engine.log_path = tmp_path / "truediv.log"
    engine.background_logs = queue.SimpleQueue()
    engine._prune_captures = engine._apply_inventory_key = engine._warn_reader_off = engine._warn_catalog = lambda: None
    engine.publish = lambda **_args: None

    def close_from_command():
        engine.background_logs.put("Falha registrada durante o fechamento")
        return True

    engine._handle_commands = close_from_command
    engine.run(None)
    assert "Falha registrada durante o fechamento" in engine.log_path.read_text(encoding="utf-8")


def test_daily_copy_rotates_even_when_sync_fails_with_no_space(tmp_path, monkeypatch):
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE example (value INTEGER)")
        db.execute("INSERT INTO example VALUES (42)")
        db.commit()
        folder = tmp_path / "backups"
        good = db_backup.backup(db, folder, "daily", NOW - timedelta(days=1))
        old = folder / "truediv-20250101-000000-daily.db"
        for n in range(2, 61):
            date = NOW - timedelta(days=n)
            (folder / f"truediv-{date:%Y%m%d-%H%M%S}-daily.db").write_bytes(good.read_bytes())
        old.write_bytes(good.read_bytes())
        os.utime(old, (0, 0))
        pre_restore = db_backup.backup(db, folder, "pre_restore", NOW)
        untouched = {
            pre_restore: pre_restore.read_bytes(),
            folder / "truediv-20261126-120000-set_aside-corrupt.db": b"banco guardado",
            folder / "truediv-20261127-120000-daily.partial": b"copia em andamento",
        }
        for path, content in untouched.items():
            if path != pre_restore:
                path.write_bytes(content)

        def no_space(fd):
            assert os.fstat(fd).st_size > 0
            raise OSError(errno.ENOSPC, "sem espaço na gravação")

        with monkeypatch.context() as patch:
            patch.setattr(db_backup.os, "fsync", no_space)
            with pytest.raises(db_backup.BackupError) as failed:
                db_backup.daily(db, folder, NOW)
        assert failed.value.__cause__.errno == errno.ENOSPC
        assert not old.exists()
        assert not (folder / "truediv-20261127-120001-daily.partial").exists()
        assert {path: path.read_bytes() for path in untouched} == untouched
        assert count(good, "example") == 1
        assert db_backup.daily(db, folder, NOW + timedelta(days=1)).exists()


def test_rotation_keeps_7_daily_4_weekly_and_5_of_each_safety_kind(tmp_path):
    folder = tmp_path / "backups"
    folder.mkdir()
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE example (value INTEGER)")
        content = db.serialize()
    for day in reversed(range(60)):  # in the order in which they would be made
        (folder / f"truediv-{NOW - timedelta(days=day):%Y%m%d-%H%M%S}-daily.db").write_bytes(content)
    for n in reversed(range(8)):
        (folder / f"truediv-{NOW - timedelta(hours=n):%Y%m%d-%H%M%S}-pre_restore.db").write_bytes(content)
    leftover = folder / "truediv-20261101-000000-daily.partial"
    leftover.write_bytes(b"x")
    stale = leftover.stat().st_mtime - db_backup.LEFTOVER_SECONDS - 60  # only remove old leftovers (the new one may be in use)
    os.utime(leftover, (stale, stale))
    db_backup.rotate(folder, NOW)
    kept = db_backup.list_backups(folder)
    daily = [b.at for b in kept if b.kind == "daily"]
    assert len(daily) == 7 + 4
    assert daily[:7] == [NOW - timedelta(days=d) for d in range(7)]
    assert len({d.isocalendar()[:2] for d in daily[7:]}) == 4
    assert len([b for b in kept if b.kind == "pre_restore"]) == 5
    assert not list(folder.glob("*.partial"))


def test_rotation_keeps_the_last_good_copy_when_the_newer_ones_are_invalid(tmp_path):
    folder = tmp_path / "backups"
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE example (value INTEGER)")
        good = db_backup.backup(db, folder, "manual", NOW)
    for n in range(1, 21):
        at = NOW + timedelta(minutes=n)
        (folder / f"truediv-{at:%Y%m%d-%H%M%S}-manual.db").write_bytes(b"corrupt" if n % 2 else b"")
    os.utime(good, (NOW.timestamp(), NOW.timestamp()))

    assert db_backup.rotate(folder) == []
    assert count(good, "example") == 0


@pytest.mark.parametrize("kind", ["pre_migration", "pre_restore"])
def test_safety_copies_are_bounded_without_a_daily_copy(tmp_path, kind):
    folder = tmp_path / "backups"
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE example (value INTEGER)")
        made = [db_backup.backup(db, folder, kind, NOW) for _ in range(6)]
    assert {b.path for b in db_backup.list_backups(folder)} == set(made[1:])


@pytest.mark.parametrize("fails", [False, True])
def test_restore_reads_the_chosen_pre_restore_before_rotating_it(tmp_path, monkeypatch, fails):
    path = tmp_path / "truediv.db"
    folder = db_backup.folder_for(path)
    store = sample_db(path, runs=1)
    chosen = db_backup.backup(store.db, folder, "pre_restore", NOW)
    store.db.execute("DELETE FROM runs")
    store.db.commit()
    for n in range(1, 5):
        db_backup.backup(store.db, folder, "pre_restore", NOW + timedelta(minutes=n))
    store.close()

    if fails:
        def interrupted(*_args):
            raise OSError("falha simulada na troca")

        monkeypatch.setattr(db_backup, "_hold", interrupted)
        with pytest.raises(db_backup.BackupError):
            db_backup.restore(path, chosen, NOW + timedelta(minutes=5))
        assert count(path) == 0 and count(chosen) == 1
        return

    saved = db_backup.restore(path, chosen, NOW + timedelta(minutes=5))
    assert count(path) == 1 and count(saved) == 0
    assert not chosen.exists() and len(db_backup.list_backups(folder)) == 5


def test_new_database_gets_the_current_schema_version(tmp_path):
    store = RunStore(tmp_path / "truediv.db")
    assert db_schema.version(store.db) == db_schema.SCHEMA_VERSION
    assert not (tmp_path / "backups").exists()  # empty database: nothing to save


def test_old_database_is_backed_up_then_migrated_and_keeps_its_data(tmp_path):
    path = tmp_path / "truediv.db"
    with sqlite3.connect(path) as db:
        db.executescript(OLD_SCHEMA)
    store = RunStore(path)
    columns = {row[1] for row in store.db.execute("PRAGMA table_info(runs)")}
    assert {"session_id", "area_level", "death_seconds"} <= columns
    assert db_schema.version(store.db) == db_schema.SCHEMA_VERSION
    assert store.db.execute("SELECT loot_json FROM runs").fetchone()[0] == '{"chaos": [25, 0.1]}'
    backups = db_backup.list_backups(tmp_path / "backups")
    assert [b.kind for b in backups] == ["pre_migration"] and db_backup.schema_version(backups[0].path) == 0
    store.db.close()
    RunStore(path).db.close()  # reopening does not migrate or back up again
    assert len(db_backup.list_backups(tmp_path / "backups")) == 1


def test_migrations_run_in_order_once_and_a_failing_one_rolls_back(tmp_path):
    db = sqlite3.connect(tmp_path / "x.db")
    ran = []
    steps = [lambda d: ran.append(1) or d.execute("CREATE TABLE a (x)"),
             lambda d: ran.append(2) or d.execute("CREATE TABLE b (x)")]
    assert db_schema.migrate(db, steps) == 2 and ran == [1, 2] and db_schema.version(db) == 2
    assert db_schema.migrate(db, steps) == 0 and ran == [1, 2]  # idempotent

    def broken(d):
        d.execute("CREATE TABLE c (x)")
        raise RuntimeError("migração quebrada")

    with pytest.raises(RuntimeError):
        db_schema.migrate(db, steps + [broken])
    assert db_schema.version(db) == 2
    assert not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'c'").fetchone()


def test_migration_1_is_idempotent_on_a_complete_database(tmp_path):
    store = sample_db(tmp_path / "truediv.db")
    db_schema.MIGRATIONS[0](store.db)
    store.db.commit()
    assert count(tmp_path / "truediv.db") == 3


def test_engine_refuses_a_database_from_a_newer_app(tmp_path):
    path = tmp_path / "truediv.db"
    sample_db(path).db.close()
    with sqlite3.connect(path) as db:
        db.execute(f"PRAGMA user_version = {db_schema.SCHEMA_VERSION + 1}")
    before = path.read_bytes()
    with pytest.raises(db_schema.NewerSchemaError):
        RunStore(path)
    assert path.read_bytes() == before


def test_restore_saves_the_current_database_first_and_brings_the_copy_back(tmp_path):
    path = tmp_path / "truediv.db"
    store = sample_db(path)
    copy = db_backup.backup(store.db, tmp_path / "backups", "daily", NOW)
    store.db.execute("DELETE FROM runs")
    store.db.commit()
    store.db.close()
    saved = db_backup.restore(path, copy, NOW + timedelta(hours=1))
    assert count(path) == 3 and count(saved) == 0 and saved.name.endswith("-pre_restore.db")


def test_restore_of_an_old_version_copy_migrates_on_open(tmp_path):
    path = tmp_path / "truediv.db"
    sample_db(path, runs=2).db.close()
    old = tmp_path / "old.db"
    with sqlite3.connect(old) as db:
        db.executescript(OLD_SCHEMA)
    db_backup.restore(path, old, NOW)
    assert db_backup.schema_version(path) == 0
    store = RunStore(path)  # the engine opens, migrates (with pre_migration backup), and preserves the data
    assert db_schema.version(store.db) == db_schema.SCHEMA_VERSION and count(path) == 1
    assert {b.kind for b in db_backup.list_backups(tmp_path / "backups")} == {"pre_restore", "pre_migration"}


def test_restore_refuses_newer_or_corrupt_copies_and_keeps_the_database(tmp_path):
    path = tmp_path / "truediv.db"
    sample_db(path).db.close()
    newer = tmp_path / "newer.db"
    with sqlite3.connect(newer) as db:
        db.execute(f"PRAGMA user_version = {db_schema.SCHEMA_VERSION + 1}")
    corrupt = tmp_path / "corrupt.db"
    corrupt.write_bytes(b"SQLite format 3\x00" + b"\xff" * 4000)
    for bad in (newer, corrupt, tmp_path / "missing.db"):
        with pytest.raises(db_backup.BackupError):
            db_backup.restore(path, bad, NOW)
    assert count(path) == 3 and not (tmp_path / "backups").exists()


def test_cli_restore_asks_for_confirmation_and_refuses_with_the_engine_open(tmp_path, monkeypatch, capsys):
    path = tmp_path / "truediv.db"
    store = sample_db(path)
    copy = db_backup.backup(store.db, tmp_path / "backups", "daily", NOW)
    store.db.execute("DELETE FROM runs")
    store.db.commit()
    store.db.close()
    monkeypatch.setattr(engine_lock, "hold", lambda: None)
    assert db_backup.main(["--db", str(path), "restore", copy.name, "--yes"]) == 2 and count(path) == 0
    monkeypatch.setattr(engine_lock, "hold", lambda: SimpleNamespace(release=lambda: None))
    monkeypatch.setattr("builtins.input", lambda prompt: "não")
    assert db_backup.main(["--db", str(path), "restore", copy.name]) == 1 and count(path) == 0
    monkeypatch.setattr("builtins.input", lambda prompt: "sim")
    assert db_backup.main(["--db", str(path), "restore", copy.name]) == 0 and count(path) == 3
    assert db_backup.main(["--db", str(path), "list"]) == 0 and "pre_restore" in capsys.readouterr().out


def test_database_with_sessions_but_no_runs_is_backed_up_before_migrating(tmp_path):
    path = tmp_path / "truediv.db"
    with sqlite3.connect(path) as db:
        db.executescript(OLD_SCHEMA.split("INSERT")[0])
        db.execute("CREATE TABLE sessions (id INTEGER PRIMARY KEY, name TEXT, started_at TEXT, ended_at TEXT)")
        db.execute("INSERT INTO sessions VALUES (1, 'só a sessão', '2026-11-20', NULL)")
    RunStore(path).db.close()
    assert [b.kind for b in db_backup.list_backups(tmp_path / "backups")] == ["pre_migration"]


def test_locked_database_reports_the_real_error_when_migrating(tmp_path):
    path = tmp_path / "x.db"
    holder = sqlite3.connect(path)
    holder.execute("CREATE TABLE t (x)")
    holder.commit()
    holder.execute("BEGIN IMMEDIATE")  # another connection holds the write lock
    db = sqlite3.connect(path, timeout=0.1)
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        db_schema.migrate(db, [lambda d: d.execute("CREATE TABLE a (x)")])
    holder.rollback()
    assert db_schema.version(db) == 0


# W2b: the QualityStore tables are covered by schema versioning (migration 2).
def _table_rows(db):
    names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    return {n: sorted(db.execute(f'SELECT * FROM "{n}"').fetchall(), key=repr) for n in names}


def test_new_database_has_the_quality_tables_inside_the_schema_version(tmp_path):
    store = RunStore(tmp_path / "truediv.db")
    tables = {r[0] for r in store.db.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'index')")}
    assert {"inventory_reads", "unknown_cells", "reads_run", "reads_at", "unknown_run"} <= tables
    assert db_schema.version(store.db) == db_schema.SCHEMA_VERSION >= 2


def test_v13_preserves_an_existing_tooltip_column(tmp_path):
    path = tmp_path / "truediv.db"
    with sqlite3.connect(path) as db:
        db_schema.migrate(db, db_schema.MIGRATIONS[:12])
        db.execute("ALTER TABLE runs ADD COLUMN tooltip_partial_segments INTEGER NOT NULL DEFAULT 0")
    store = RunStore(path)
    try:
        assert db_schema.version(store.db) == db_schema.SCHEMA_VERSION
        columns = [row[1] for row in store.db.execute("PRAGMA table_info(runs)")]
        assert columns.count("tooltip_partial_segments") == 1
    finally:
        store.close()


def test_v1_database_with_quality_rows_only_gets_the_number_and_a_copy(tmp_path):
    path = tmp_path / "truediv.db"
    store = sample_db(path)  # runs, session, and a read, as the engine leaves them
    store.db.execute("PRAGMA user_version = 1")  # database saved by the W2 version (v1)
    store.db.commit()
    before = _table_rows(store.db)
    store.db.close()
    store = RunStore(path)
    assert db_schema.version(store.db) == db_schema.SCHEMA_VERSION
    copies = db_backup.list_backups(tmp_path / "backups")
    assert [b.kind for b in copies] == ["pre_migration"] and db_backup.schema_version(copies[0].path) == 1
    # Migration 2 alone (on the earlier backup) only sets the version: no row is created or changed.
    # Later migrations have their own tests (4 adds columns: tests/test_league_migration.py).
    with sqlite3.connect(copies[0].path) as copy:
        db_schema.migrate(copy, db_schema.MIGRATIONS[:2])
        assert db_schema.version(copy) == 2 and _table_rows(copy) == before


def test_v1_database_without_quality_tables_gets_them_empty(tmp_path):
    path = tmp_path / "truediv.db"
    with sqlite3.connect(path) as db:
        db.executescript(OLD_SCHEMA)
        db_schema.migrate(db, db_schema.MIGRATIONS[:1])  # stop at v1, without the read tables
    assert not sqlite3.connect(path).execute("SELECT 1 FROM sqlite_master WHERE name='inventory_reads'").fetchone()
    store = RunStore(path)
    assert db_schema.version(store.db) == db_schema.SCHEMA_VERSION
    assert store.db.execute("SELECT COUNT(*) FROM inventory_reads").fetchone()[0] == 0
    assert store.db.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 1


def test_quality_store_on_a_raw_connection_still_creates_its_tables(tmp_path):
    db = sqlite3.connect(tmp_path / "raw.db")
    QualityStore(db).add_read(T0, "passiva", None, {"chaos": Stack(1, 0.1)})
    assert db.execute("SELECT COUNT(*) FROM inventory_reads").fetchone()[0] == 1
    columns = {row[1]: row[2] for row in db.execute("PRAGMA index_list(unknown_cells)")}
    assert columns["consumption_cell_slot"] == 1


def test_v9_consumption_review_without_stack_evidence_goes_back_to_pending(tmp_path):
    path = tmp_path / "before-stack-evidence.db"
    keys = [(T0.isoformat(), seed) for seed in (7, 8)]
    with sqlite3.connect(path) as db:
        db_schema.migrate(db, db_schema.MIGRATIONS[:9])
        db.executemany(
            """INSERT INTO runs (started_at, seed, area, entries, deaths, map_seconds, loot_divine, loot_json, missing_segments)
               VALUES (?, ?, 'MapPit', 1, 0, 180, 0, '{}', 0)""", keys)
        db.execute(
            """INSERT INTO unknown_cells (read_id, run_started_at, run_seed, entry, row, col, quantity, image, suggested_id,
                                          consumption_review, status, item_id, label_quantity, label_unit)
               VALUES (0, ?, ?, 1, -2, 0, 0, '', 'exalted', '["previous",[5,0.5]]', 'labeled', 'exalted', 4, 0.5)""", keys[0])
    store = RunStore(path)
    try:
        assert {row["seed"]: row["consumption_pending"] for row in store.history()} == {7: True, 8: False}
    finally:
        store.close()


def test_waystone_migration_preserves_existing_labels_and_backs_up_v5(tmp_path):
    path = tmp_path / "old.db"
    key = (T0.isoformat(), 7)
    with sqlite3.connect(path) as db:
        db_schema.migrate(db, db_schema.MIGRATIONS[:5])
        db.execute(
            """INSERT INTO unknown_cells (read_id, run_started_at, run_seed, entry, row, col, quantity, image,
                                          status, item_id, label_quantity, label_unit)
               VALUES (1, ?, ?, 1, 0, 0, 2, 'crop.png', 'labeled', 'chaos', 2, 0.1)""", key)
    store = RunStore(path)
    try:
        [cell] = QualityStore(store.db).cells(key)
        assert (cell["status"], cell["item_id"], cell["label_quantity"], cell["label_unit"]) == ("labeled", "chaos", 2, 0.1)
        assert (cell["waystone"], cell["label_stack"]) == (0, None)
        [backup] = db_backup.list_backups(db_backup.folder_for(path))
        assert backup.kind == "pre_migration" and db_backup.schema_version(backup.path) == 5
    finally:
        store.close()
