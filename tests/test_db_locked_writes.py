"""Database locked by another program, part two: writes, entry cost, and player commands."""

from datetime import timedelta
import json
import sqlite3

import pytest

from test_db_locked import PROFILE, Lock, errors, lock_then_return, watched
from test_engine_capture import T0
from test_late_read import _engine_at_the_return, _saved, open_engine
from truediv import db_backup
from truediv.engine_guard import COMMAND_BUSY, DB_BUSY, DISK_FULL, GENERIC
from truediv.engine_late import COST_UNREAD
from truediv.engine_loop import SAVED_LATE
from truediv.messages import MESSAGES
from truediv.engine_screen import DB_RETRY_SECONDS
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.runs import Stack


QUIT_UNSAVED = MESSAGES["engine.error.quit_unsaved"]


# Writing
def test_pending_maps_stop_at_the_first_lock_and_a_save_that_works_ends_the_window(tmp_path, monkeypatch):
    engine = watched(open_engine(tmp_path))
    lock = Lock(tmp_path)
    tried = []
    real = engine.store.save
    monkeypatch.setattr(engine.store, "save", lambda run, session=None: (tried.append(run.seed), real(run, session)))
    for index, seed in enumerate((1, 2)):
        at = T0 + timedelta(minutes=10 * index)
        engine.tracker.feed(AreaGenerated(at, "MapPit", seed))
        engine.tracker.feed(AreaLoaded(at, "MapPit", seed))
    engine._db_quiet_until = 0.0  # entry hit the lock too; only the write matters here
    engine._persist()
    assert tried == [1] and len(engine._unsaved) == 2 and engine.db_quiet()
    lock.release()
    engine.now += DB_RETRY_SECONDS + 1
    engine._retry_writes()
    assert tried == [1, 1, 2] and engine._unsaved == {} and not engine.db_quiet()
    rows = engine.store.db.execute("SELECT seed, session_id FROM runs ORDER BY seed").fetchall()
    assert rows == [(1, engine.session_id), (2, engine.session_id)]
    engine.store.close()


def test_map_that_waited_out_the_window_is_announced_when_it_is_saved(tmp_path):
    engine = watched(_engine_at_the_return(tmp_path))
    lock = Lock(tmp_path)
    engine.publish(force=True)  # the screen discovers the lock; the map just waits
    engine.tracker.runs[-1].deaths = 3
    engine._persist()
    assert errors(engine) == [DB_BUSY] and engine._late_reads == []
    lock.release()
    engine.now += DB_RETRY_SECONDS + 1
    engine._retry_writes()
    assert {
        "type": "notice", "code": "engine.error.saved_late", "params": {},
        "message": SAVED_LATE
    } in engine.sent  # the "stays saved" message has a corresponding ending
    assert engine.store.history()[0]["deaths"] == 3
    engine.sent.clear()
    engine._persist()
    assert engine.sent == []  # a normal write announces nothing
    engine.store.close()


def test_one_map_that_never_saves_does_not_take_the_others_with_it(tmp_path, monkeypatch):
    engine = watched(open_engine(tmp_path))
    for index, seed in enumerate((1, 2)):
        at = T0 + timedelta(minutes=10 * index)
        engine.tracker.feed(AreaGenerated(at, "MapPit", seed))
        engine.tracker.feed(AreaLoaded(at, "MapPit", seed))
    engine.tracker.runs[0].deaths = 2**70  # SQLite cannot store it: OverflowError, which is not a sqlite3 error
    engine._persist()
    assert [row[0] for row in engine.store.db.execute("SELECT seed FROM runs")] == [2]
    assert list(engine._unsaved.values())[0][0].seed == 1 and errors(engine) == [GENERIC]
    engine.store.close()


def test_quit_with_the_database_locked_says_what_was_not_saved(tmp_path, monkeypatch):
    engine, lock = lock_then_return(tmp_path, monkeypatch)
    engine.commands.put({"cmd": "quit"})
    assert engine._handle_commands() is True
    assert errors(engine)[-1] == QUIT_UNSAVED.format(maps=1)
    assert "sem gravar no banco" in (tmp_path / "truediv.log").read_text(encoding="utf-8")
    lock.release()
    engine.store.close()


def test_quit_after_the_lock_frees_saves_even_inside_the_window(tmp_path, monkeypatch):
    engine, lock = lock_then_return(tmp_path, monkeypatch)
    lock.release()
    engine.commands.put({"cmd": "quit"})
    assert engine.db_quiet() and engine._handle_commands() is True
    assert not any(QUIT_UNSAVED.split("{")[0] in message for message in errors(engine))
    engine.store.close()
    assert _saved(tmp_path) == ({"chaos": 4}, 0, 1)


def test_the_same_lock_found_in_many_places_is_one_warning_and_a_new_lock_warns_again(tmp_path, monkeypatch):
    engine, lock = lock_then_return(tmp_path, monkeypatch)
    for _ in range(4):
        engine.now += DB_RETRY_SECONDS + 1
        engine._retry_writes()
        engine.publish(force=True)
    assert errors(engine) == [DB_BUSY]
    lock.release()
    engine.now += DB_RETRY_SECONDS + 1
    engine._retry_writes()
    again = Lock(tmp_path)
    engine._persist()
    assert errors(engine) == [DB_BUSY, DB_BUSY]
    again.release()
    engine.store.close()


def test_session_deleted_by_the_player_does_not_come_back_with_what_was_waiting(tmp_path, monkeypatch):
    engine = watched(_engine_at_the_return(tmp_path))
    session = engine.session_id
    run = engine.tracker.runs[-1]
    engine._unsaved = {(run.started_at, run.seed): (run, session)}
    engine._forget_session(session)
    assert engine._unsaved == {} and engine._late_reads == []
    engine.store.close()


def test_daily_copy_does_not_stop_the_engine_while_another_program_holds_the_lock(tmp_path, monkeypatch):
    engine = watched(_engine_at_the_return(tmp_path))
    monkeypatch.setattr(db_backup, "LOCK_SECONDS", 0.2)
    lock = Lock(tmp_path)
    with pytest.raises(db_backup.BackupError, match="travado"):  # previously it retried forever with the engine stopped
        db_backup.backup(engine.store.db, tmp_path / "backups", "daily")
    assert list((tmp_path / "backups").iterdir()) == []
    lock.release()
    assert db_backup.backup(engine.store.db, tmp_path / "backups", "daily").exists()
    engine.store.close()


# Entry cost


def _enter(engine, seed, minutes):
    at = T0 + timedelta(minutes=minutes)
    engine.tail.events = [AreaGenerated(at, "MapPit", seed), AreaLoaded(at, "MapPit", seed)]
    engine._feed_log()


def test_map_entered_during_the_lock_opens_with_the_last_known_strategy_and_counts_the_tablet_later(tmp_path):
    engine = watched(open_engine(tmp_path))
    for command in ({"cmd": "profile_save", "profile": PROFILE}, {"cmd": "profile_activate", "id": 1}):
        engine.commands.put(command)
    engine._handle_commands()
    _enter(engine, 1, 0)
    engine.publish(force=True)
    lock = Lock(tmp_path)
    _enter(engine, 2, 10)  # previously the cost raised during the event and the map never opened
    _enter(engine, 3, 20)
    runs = engine.tracker.runs
    assert [run.seed for run in runs] == [1, 2, 3] and all(run.missing_segments <= 1 for run in runs)
    assert [run.cost.total for run in runs] == [pytest.approx(0.7)] * 3
    assert [run.cost.lines[1].use for run in runs] == [1, 2, 3]
    lock.release()
    engine.now += DB_RETRY_SECONDS + 1
    engine._retry_writes()
    assert list(json.loads(engine.store.setting("tablet_uses")).values()) == [3]
    assert [row[0] for row in engine.store.db.execute("SELECT seed FROM runs ORDER BY seed")] == [1, 2, 3]
    engine.publish(force=True)
    assert engine._strategy.changed == {}
    engine.store.close()


def test_map_entered_without_any_strategy_ever_read_is_marked_as_cost_without_a_price(tmp_path):
    engine = watched(open_engine(tmp_path))
    lock = Lock(tmp_path)
    _enter(engine, 1, 0)
    run = engine.tracker.runs[-1]
    assert run.cost.unpriced == 1 and run.cost.lines[0].label == COST_UNREAD and run.cost.total == 0
    lock.release()
    engine.store.close()


# Player commands
@pytest.mark.parametrize("kind", ["EXCLUSIVE", "IMMEDIATE", "READER"])
@pytest.mark.parametrize("message", [
    {"cmd": "session_new"}, {"cmd": "session_rename", "id": 1, "name": "x"}, {"cmd": "profile_save", "profile": PROFILE},
    {"cmd": "inventory_key_set", "key": "K", "confirmed": True}, {"cmd": "backup_restore", "name": "x", "confirm": True},
    {"cmd": "set_pause_hideout", "on": True}, {"cmd": "loot_exclude", "started_at": "x", "seed": 1, "item_id": "chaos"}])
def test_player_command_with_the_database_locked_changes_nothing_and_says_so(tmp_path, message, kind):
    engine = watched(_engine_at_the_return(tmp_path))
    engine.publish(force=True)
    tracker, session = engine.tracker, engine.session_id
    before = [(run.ended_at, run.missing_segments, dict(run.loot)) for run in tracker.runs]
    lock = Lock(tmp_path, kind)
    engine.sent.clear()
    engine.commands.put(message)
    assert engine._handle_commands() is False
    assert errors(engine) == [COMMAND_BUSY]  # not the read message ("what was read stays saved")
    assert engine.tracker is tracker and engine.session_id == session
    assert [(run.ended_at, run.missing_segments, dict(run.loot)) for run in tracker.runs] == before
    assert engine.health.inventory_key is None
    lock.release()
    engine.store.close()


def test_command_after_the_lock_frees_first_saves_what_was_waiting(tmp_path, monkeypatch):
    engine, lock = lock_then_return(tmp_path, monkeypatch)
    run = engine.tracker.runs[-1]
    lock.release()
    engine.commands.put({"cmd": "loot_exclude", "started_at": run.started_at.isoformat(), "seed": run.seed, "item_id": "chaos"})
    engine._handle_commands()  # still within the window: the player's request does not wait
    assert run.excluded == ["chaos"] and engine._late_reads == []
    engine.store.close()
    assert _saved(tmp_path) == ({"chaos": 4}, 0, 1)


def test_loot_mark_that_does_not_save_is_undone_in_memory_too(tmp_path, monkeypatch):
    engine = watched(_engine_at_the_return(tmp_path))
    run = engine.tracker.runs[-1]
    run.loot = {"chaos": Stack(4, 0.1)}

    def full(*args):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(engine.store, "save", full)
    engine.commands.put({"cmd": "loot_exclude", "started_at": run.started_at.isoformat(), "seed": run.seed, "item_id": "chaos"})
    engine._handle_commands()
    assert run.excluded == [] and errors(engine) == [DISK_FULL]
    engine.store.close()
