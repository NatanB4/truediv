"""A failed write leaves no partial state in memory or in an open transaction a later write would commit."""

from datetime import timedelta
import json
import sqlite3

import numpy as np
import pytest

from test_db_locked import PROFILE, Lock, errors, key_of, lock_then_return, watched
from test_engine_capture import T0
from test_late_read import GH, GW, IN_HIDEOUT, IN_MAP, _engine_at_the_return, _saved, open_engine
from truediv import db_backup
from truediv.contracts import SnapshotResult
from truediv.engine_backups import NOT_SAVED, RESTART_EXIT
from truediv.engine_guard import COMMAND_BUSY, DISK_FULL
from truediv.engine_screen import DB_RETRY_SECONDS
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.messages import message_text
from truediv.read_quality import Assessment, Quality
from truediv.runs import Stack

LOCKED, FULL = "database is locked", "database or disk is full"


@pytest.fixture(autouse=True)
def no_catalog(tmp_path, monkeypatch):
    """Without icons, the engine starts instantly. The checks here do not depend on them."""
    monkeypatch.setattr("test_late_read.CACHE", tmp_path / "cache")


def enter(engine, seed, minute):
    at = T0 + timedelta(minutes=minute)
    engine.tracker.feed(AreaGenerated(at, "MapPit", seed))
    engine.tracker.feed(AreaLoaded(at, "MapPit", seed))


def ask(engine, _command, **message):
    engine.sent.clear()
    engine.commands.put({"cmd": _command, **message})
    return engine._handle_commands()


def other_reads(tmp_path):
    """Another program can read and write: the engine left no transaction open."""
    other = sqlite3.connect(tmp_path / "truediv.db", timeout=0, isolation_level=None)
    try:
        other.execute("BEGIN EXCLUSIVE")
        other.rollback()
        return True
    except sqlite3.OperationalError:
        return False
    finally:
        other.close()


# Restore a backup with unsaved maps
def pending(engine, monkeypatch, text):
    """A read map while the database cannot write: stays in memory."""
    real = engine.store.save
    stuck = [True]

    def save(*args):
        if stuck[0]:
            raise sqlite3.OperationalError(text)
        return real(*args)

    monkeypatch.setattr(engine.store, "save", save)
    engine.tracker.runs[-1].deaths = 5
    engine._persist()
    assert engine._unsaved
    return stuck


@pytest.mark.parametrize("text", [LOCKED, FULL])
def test_restore_with_maps_still_to_be_saved_is_refused_and_says_why(tmp_path, monkeypatch, text):
    engine = watched(_engine_at_the_return(tmp_path))
    made = db_backup.backup(engine.store.db, engine._backup_folder(), "daily")
    stuck = pending(engine, monkeypatch, text)
    assert ask(engine, "backup_restore", name=made.name, confirm=True) is False
    assert NOT_SAVED in errors(engine) and engine.exit_code == 0 and engine._unsaved
    assert [path.name for path in engine._backup_folder().iterdir()] == [made.name]  # even the pre-restore backup was skipped
    assert engine.store.setting("nada") is None  # the database remains open
    stuck[0] = False
    engine.now += DB_RETRY_SECONDS + 1
    assert ask(engine, "backup_restore", name=made.name, confirm=True) is True and engine.exit_code == RESTART_EXIT
    saved, = engine._backup_folder().glob("*pre_restore*")
    db = sqlite3.connect(saved)
    assert db.execute("SELECT deaths FROM runs").fetchall() == [(5,)]  # pending work was saved before the database was set aside
    db.close()


@pytest.mark.parametrize("what", ["read", "tablet"])
def test_restore_is_refused_for_whatever_is_only_in_the_memory(tmp_path, monkeypatch, what):
    engine = watched(_engine_at_the_return(tmp_path))
    made = db_backup.backup(engine.store.db, engine._backup_folder(), "daily")
    engine.publish(force=True)
    monkeypatch.setattr(engine, "_flush_late", lambda: False)
    if what == "read":
        engine._late_reads.append(object())
    else:
        engine._strategy.changed = {"tablet_uses": "{}"}
    engine._persist_waiting = engine._write_pending = lambda: engine.__dict__.update(_unsaved={})
    assert ask(engine, "backup_restore", name=made.name, confirm=True) is False
    assert errors(engine) == [NOT_SAVED] and engine.exit_code == 0
    engine._late_reads.clear()
    engine._strategy.changed = {}
    engine.store.close()


def test_restore_with_the_current_map_not_saved_yet_saves_it_first(tmp_path):
    engine = watched(_engine_at_the_return(tmp_path))
    made = db_backup.backup(engine.store.db, engine._backup_folder(), "daily")
    engine.tracker.runs[-1].deaths = 9  # changed since the last write
    assert ask(engine, "backup_restore", name=made.name, confirm=True) is True
    saved, = engine._backup_folder().glob("*pre_restore*")
    db = sqlite3.connect(saved)
    assert db.execute("SELECT deaths FROM runs").fetchall() == [(9,)]
    db.close()


def test_restore_tries_to_save_even_before_the_interval_of_the_lock_ends(tmp_path):
    engine = watched(_engine_at_the_return(tmp_path))
    engine._db_quiet_until = engine._next_write = engine.now + DB_RETRY_SECONDS  # recently locked; now free
    engine.tracker.runs[-1].deaths = 4
    assert engine._everything_saved() is True
    assert engine.store.db.execute("SELECT deaths FROM runs").fetchone() == (4,)
    engine.store.close()


# Consent for crop upload
@pytest.mark.parametrize("step", ["lock", "disk", "file"])
def test_consent_that_did_not_save_is_not_confirmed_by_the_next_map(tmp_path, monkeypatch, step):
    """The lock (a reader) arrives between the probe and `COMMIT`. The command says nothing changed, and nothing may change."""
    engine = watched(_engine_at_the_return(tmp_path))
    real, locks = engine.store.set_setting, []

    def set_setting(key, value):
        if key != "label_upload":
            return real(key, value)
        if step == "lock":
            locks.append(Lock(tmp_path, "READER"))
            return real(key, value)
        engine.store.db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (key, value))  # wrote without committing
        raise sqlite3.OperationalError(FULL) if step == "disk" else OSError(5, "dispositivo")

    monkeypatch.setattr(engine.store, "set_setting", set_setting)
    ask(engine, "label_upload_set", on=True)
    assert len(errors(engine)) == 1 and engine.label_upload_on is False and not engine.store.db.in_transaction
    for lock in locks:
        lock.release()
    assert other_reads(tmp_path)
    engine.now += DB_RETRY_SECONDS + 1
    engine.tracker.runs[-1].deaths = 1
    engine._persist()  # the game continues: another write would commit what was left open
    assert engine.store.setting("label_upload") is None
    engine.store.close()
    again = open_engine(tmp_path, *IN_MAP, *IN_HIDEOUT)
    assert again.label_upload_on is False
    again.store.close()


def test_order_refused_for_its_content_leaves_no_transaction_open(tmp_path, monkeypatch):
    engine = watched(_engine_at_the_return(tmp_path))

    def refuse(message):
        engine.store.db.execute("INSERT INTO settings VALUES ('meia', 'x')")
        raise ValueError(message_text("engine.quality.confirm_dismiss"))

    monkeypatch.setattr(engine, "_q_cell_dismiss", refuse)
    ask(engine, "cell_dismiss", id=1)
    assert errors(engine) == ["Confirme para marcar que essa célula não conta."] and not engine.store.db.in_transaction
    assert engine.store.setting("meia") is None
    engine.store.close()


def test_lock_found_by_a_check_command_opens_the_interval(tmp_path, monkeypatch):
    engine = watched(_engine_at_the_return(tmp_path))

    def locked(message):
        raise sqlite3.OperationalError(LOCKED)

    monkeypatch.setattr(engine, "_q_cell_dismiss", locked)
    ask(engine, "cell_dismiss", id=1)
    assert errors(engine) == [COMMAND_BUSY] and engine.db_quiet()
    engine.store.close()


# Map cost changed manually
@pytest.mark.parametrize(("text", "answer"), [(LOCKED, COMMAND_BUSY), (FULL, DISK_FULL)])
@pytest.mark.parametrize("source", ["none", "profile", "suggestion"])
def test_cost_that_did_not_save_is_not_kept_in_the_memory(tmp_path, monkeypatch, text, answer, source):
    engine = watched(_engine_at_the_return(tmp_path))
    ask(engine, "profile_save", profile=PROFILE)
    run = engine.tracker.runs[-1]
    before, version, real = run.cost, engine.tracker.version, engine.store.save

    def stuck(*args):
        raise sqlite3.OperationalError(text)

    monkeypatch.setattr(engine.store, "save", stuck)
    ask(engine, "run_cost", started_at=run.started_at.isoformat(), seed=run.seed, source=source, profile_id=1)
    assert errors(engine) == [answer] and run.cost is before and engine.tracker.version == version
    monkeypatch.setattr(engine.store, "save", real)
    engine.now += DB_RETRY_SECONDS + 1
    engine._persist()
    assert engine.store.db.execute("SELECT cost_json FROM runs").fetchone()[0] == (json.dumps(before.to_dict()) if before else None)
    ask(engine, "run_cost", started_at=run.started_at.isoformat(), seed=run.seed, source=source, profile_id=1)
    assert errors(engine) == [] and run.cost is not before and engine.tracker.version > version  # unlocked, switch
    engine.store.close()


def test_tablet_reset_that_did_not_save_offers_no_undo(tmp_path, monkeypatch):
    engine = watched(_engine_at_the_return(tmp_path))
    ask(engine, "profile_save", profile=PROFILE)
    key = "1:" + next(c["label"] for c in PROFILE["components"] if c["kind"] == "tablet")
    real = engine.store.set_setting

    def stuck(*args):
        raise sqlite3.OperationalError(FULL)

    monkeypatch.setattr(engine.store, "set_setting", stuck)
    ask(engine, "tablet_new", id=1, key=key)
    assert errors(engine) == [DISK_FULL] and engine.costs.undo is None
    monkeypatch.setattr(engine.store, "set_setting", real)
    ask(engine, "tablet_new", id=1, key=key)
    assert errors(engine) == [] and any("undo" in json.dumps(m) for m in engine.sent)
    engine.store.close()


# Tablet count
def test_map_that_comes_in_the_same_turn_the_interval_ends_does_not_lose_the_tablet_count(tmp_path):
    """Entry arrives before the write retry. The database still has the old count, and memory has the correct one."""
    engine = watched(open_engine(tmp_path))
    ask(engine, "profile_save", profile=PROFILE)
    ask(engine, "profile_activate", id=1)
    engine.publish(force=True)
    lock = Lock(tmp_path)
    enter(engine, 1, 0)
    lock.release()
    engine.now = engine._db_quiet_until + 0.01  # the interval ended, and nobody has written yet
    enter(engine, 2, 10)
    uses = [line.use for run in engine.tracker.runs for line in run.cost.lines if line.uses]
    assert uses == [1, 2] and engine._strategy.changed
    engine._retry_writes()
    assert list(json.loads(engine.store.setting("tablet_uses")).values()) == [2] and engine._strategy.changed == {}
    enter(engine, 3, 20)
    uses = [line.use for run in engine.tracker.runs for line in run.cost.lines if line.uses]
    assert uses == [1, 2, 3]  # written: count from the database again
    engine.store.close()


def test_cost_comes_from_the_database_when_nothing_is_waiting_for_it(tmp_path):
    """Memory keeps the last strategy read by the UI. With the database unlocked, the database wins."""
    engine = watched(open_engine(tmp_path))
    ask(engine, "profile_save", profile=PROFILE)
    ask(engine, "profile_activate", id=1)
    engine.publish(force=True)
    known = engine._strategy
    assert known is not None and not known.changed
    engine.store.set_setting("active_profile", None)  # changed since the last UI read
    enter(engine, 1, 0)
    assert engine.tracker.runs[-1].cost is None and engine._strategy is known and not known.changed
    engine.store.close()


# Open transaction and queue
@pytest.mark.parametrize("kind", ["READER", "IMMEDIATE", "EXCLUSIVE"])
def test_read_that_did_not_save_leaves_the_database_free_for_the_other_program(tmp_path, kind):
    """With a reader open, `INSERT` succeeds and only `COMMIT` fails. Without rollback, the engine would keep the lock."""
    engine = watched(_engine_at_the_return(tmp_path))
    lock = Lock(tmp_path, kind)
    engine._snapshot(*read_of(14))
    assert not engine.store.db.in_transaction and engine._late_reads
    if kind == "READER":
        other = sqlite3.connect(tmp_path / "truediv.db", timeout=0)
        assert other.execute("SELECT COUNT(*) FROM runs").fetchone() == (1,)
        other.close()
    lock.release()
    assert other_reads(tmp_path)
    engine.store.close()


def read_of(chaos):
    return (SnapshotResult(), "passiva", {}, 1.0, np.full((GH, GW, 3), 20, np.uint8), Assessment(Quality.COMPLETE), None,
            {"chaos": Stack(chaos, 0.1)})


def test_undo_takes_back_what_was_not_confirmed(tmp_path):
    engine = watched(open_engine(tmp_path))
    engine.store.db.execute("INSERT INTO settings VALUES ('meia', 'x')")
    engine._undo()
    assert not engine.store.db.in_transaction and engine.store.setting("meia") is None and other_reads(tmp_path)
    engine._undo()  # no open transaction is fine
    engine.store.close()
    engine._undo()  # even with the database already closed


def test_waiting_read_with_an_error_that_does_not_pass_does_not_hold_the_others_forever(tmp_path, monkeypatch):
    engine, lock = lock_then_return(tmp_path, monkeypatch)
    run = engine.tracker.runs[-1]
    engine._snapshot(*read_of(20))  # another read in the queue, behind the return
    lock.release()
    bad, good = engine._late_reads
    assert bad.back is not None and good.back is None
    real = engine._write_late

    def broken(late):
        if late is bad:
            raise sqlite3.IntegrityError("NOT NULL constraint failed")
        return real(late)

    monkeypatch.setattr(engine, "_write_late", broken)
    engine.now += DB_RETRY_SECONDS + 1
    engine._retry_writes()
    assert engine._late_reads == [] and engine._unsaved == {} and not engine._write_failed  # the queue advanced
    assert run.missing_segments == 1  # without the read supporting the loot, the entry remains flagged
    assert good.id is not None and engine.store.db.execute(
        "SELECT COUNT(*) FROM inventory_reads WHERE id = ?", (good.id,)).fetchone() == (1,)
    assert engine.quality.entries(key_of(run)) == []
    engine.store.close()
    assert _saved(tmp_path)[1] == 1
