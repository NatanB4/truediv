"""Falhas de gravação nos comandos de sessão, com SQLite e mapas sintéticos."""

import pytest

from test_db_locked import Lock, errors, watched
from test_late_read import open_engine
from test_league_return import ALDUR, choose
from test_nothing_half_done import ask, enter
from truediv.engine_guard import COMMAND_BUSY, COMMAND_FAILED
from truediv.engine_screen import DB_RETRY_SECONDS
from truediv.sessions import ACTIVE_SETTING, OPEN_RECENT_SETTING, OPEN_SETTING

REPLACEMENT_WARNING = {
    "type": "notice",
    "code": "engine.session.deleted_start_failed",
    "params": {},
    "message": "Sessão excluída; a nova não pôde ser criada.",
}


@pytest.fixture
def engine(tmp_path, monkeypatch):
    monkeypatch.setattr("test_late_read.CACHE", tmp_path / "cache")
    engine = watched(open_engine(tmp_path))
    try:
        yield engine
    finally:
        engine.store.close()


def _delete_active(engine):
    active = engine.session_id
    ask(engine, "session_forget_preview", id=active)
    return ask(engine, "session_delete", id=active, mark=engine.sent[-1]["mark"], confirm=True)


def _fail_replacement(engine, step="create"):
    insert = "sessions" if step == "create" else f"settings WHEN NEW.key = '{ACTIVE_SETTING}'"
    engine.store.db.execute(f"""CREATE TEMP TRIGGER fail_replacement BEFORE INSERT ON {insert}
                               BEGIN SELECT RAISE(ABORT, 'falha injetada'); END""")


@pytest.mark.parametrize("command", ["session_new", "session_activate"])
def test_failed_switch_keeps_the_previous_session_and_its_open_map(engine, command):
    db = engine.store.db
    active = engine.session_id
    target = engine.sessions.create("Outra sessão", engine.tail.times.now())
    enter(engine, seed=21, minute=10)
    engine._persist()
    tracker, current = engine.tracker, engine.tracker.current
    before = engine.sessions.list()
    if command == "session_new":
        db.execute(f"""CREATE TEMP TRIGGER fail_switch BEFORE INSERT ON settings WHEN NEW.key = '{ACTIVE_SETTING}'
                    BEGIN SELECT RAISE(ABORT, 'falha injetada'); END""")
    else:
        db.execute(f"""CREATE TEMP TRIGGER fail_switch BEFORE UPDATE OF ended_at ON sessions WHEN NEW.id = {target}
                    BEGIN SELECT RAISE(ABORT, 'falha injetada'); END""")

    assert ask(engine, command, id=target) is False

    assert errors(engine) == [COMMAND_FAILED]
    assert engine.session_id == active and engine.store.setting(ACTIVE_SETTING) == str(active)
    assert engine.tracker is tracker and tracker.current is current and current.missing_segments == 0
    assert engine.sessions.list() == before
    assert db.execute("SELECT ended_at, missing_segments FROM runs").fetchall() == [(None, 0)]
    assert not db.in_transaction


@pytest.mark.parametrize("step", ["create", "activate"])
def test_failed_replacement_after_delete_leaves_no_active_session(engine, step):
    db = engine.store.db
    enter(engine, seed=21, minute=10)
    engine._persist()
    _fail_replacement(engine, step)

    assert _delete_active(engine) is False

    assert errors(engine) == []
    assert REPLACEMENT_WARNING in engine.sent
    assert engine.sent[-1] == {"type": "sessions", "sessions": [], "active": None}
    assert engine.sessions.list() == []
    assert engine.session_id is None and engine.store.setting(ACTIVE_SETTING) is None
    assert engine.tracker.runs == [] and not db.in_transaction
    engine.publish_memory()  # o último estado completo ainda tem o ID antigo
    assert engine.sent[-1]["session_info"] is None
    enter(engine, seed=22, minute=20)
    engine._persist()
    assert db.execute("SELECT seed, session_id FROM runs").fetchall() == [(22, None)]
    db.execute("DROP TRIGGER fail_replacement")
    ask(engine, "session_new")
    assert errors(engine) == [] and engine.session_id is not None
    enter(engine, seed=23, minute=30)
    engine._persist()
    assert db.execute("SELECT seed, session_id FROM runs ORDER BY seed").fetchall() == [(22, None), (23, engine.session_id)]


def test_publish_memory_after_publishing_without_an_active_session(engine):
    _fail_replacement(engine)
    _delete_active(engine)

    engine.publish(force=True)
    assert engine.sent[-1]["session_info"] is None
    engine.publish_memory()
    assert engine.sent[-1]["session_info"] is None


def test_confirming_a_league_without_an_active_session_does_not_write_a_session(engine):
    _fail_replacement(engine)
    _delete_active(engine)
    engine.league.set_available([{"id": ALDUR, "name": ALDUR, "fetched_at": None}], engine.tail.times.now())
    engine.sql.clear()

    choose(engine)

    assert errors(engine) == [] and engine.league.choice.id == ALDUR
    assert not any("UPDATE sessions" in query for query in engine.sql)


def test_lock_right_after_deletion_still_reports_deleted_session_and_refreshes_list(engine, tmp_path, monkeypatch):
    archived = engine.sessions.create("Guardada", engine.tail.times.now())
    expected = [engine.sessions.get(archived)]
    delete = engine._forget_session
    locks = []

    def delete_then_lock(*args, **kwargs):
        result = delete(*args, **kwargs)
        if result is not None:
            locks.append(Lock(tmp_path))
        return result

    monkeypatch.setattr(engine, "_forget_session", delete_then_lock)
    try:
        assert _delete_active(engine) is False
        assert errors(engine) == [] and engine.db_quiet()
        assert REPLACEMENT_WARNING in engine.sent
        assert engine.sent[-1] == {"type": "sessions", "sessions": expected, "active": None}
    finally:
        for lock in locks:
            lock.release()
    assert engine.sessions.list() == expected and engine.session_id is None


def test_ask_can_retry_new_without_remembering_a_failed_choice(engine, tmp_path):
    active = engine.session_id
    engine.store.set_setting(OPEN_SETTING, "ask")
    engine.store.set_setting(OPEN_RECENT_SETTING, "0")
    enter(engine, seed=21, minute=10)
    engine._persist()
    engine.store.close()
    reopened = watched(open_engine(tmp_path))
    try:
        db = reopened.store.db
        prompt = reopened.session_prompt
        assert prompt["id"] == active
        db.execute(f"""CREATE TEMP TRIGGER fail_preference BEFORE INSERT ON settings WHEN NEW.key = '{OPEN_SETTING}'
                     BEGIN SELECT RAISE(ABORT, 'falha injetada'); END""")

        ask(reopened, "session_open_choice", choice="new", remember=True)

        assert errors(reopened) == [COMMAND_FAILED]
        assert reopened.session_prompt == prompt and reopened.open_mode == "ask"
        assert reopened.session_id == active and reopened.store.setting(ACTIVE_SETTING) == str(active)
        assert [session["id"] for session in reopened.sessions.list()] == [active]

        db.execute("DROP TRIGGER fail_preference")
        ask(reopened, "session_open_choice", choice="new", remember=True)
        assert errors(reopened) == [] and reopened.session_prompt is None and reopened.open_mode == "new"
        assert reopened.session_id != active and reopened.tracker.runs == []
    finally:
        reopened.store.close()


@pytest.mark.parametrize("kind", ["IMMEDIATE", "READER"])
def test_lock_after_write_probe_keeps_the_map_open_until_the_switch_can_be_retried(engine, tmp_path, monkeypatch, kind):
    active = engine.session_id
    enter(engine, seed=21, minute=10)
    engine._persist()
    probe = engine._probe_write
    locks = []

    def lock_after_probe():
        assert probe()
        locks.append(Lock(tmp_path, kind))
        return True

    with monkeypatch.context() as patch:
        patch.setattr(engine, "_probe_write", lock_after_probe)
        try:
            assert ask(engine, "session_new") is False
            assert COMMAND_BUSY in errors(engine) and engine.db_quiet()
            assert engine.session_id == active
            assert engine.tracker.current is not None and engine.tracker.current.seed == 21
        finally:
            for lock in locks:
                lock.release()

    engine.now += DB_RETRY_SECONDS + 1
    assert not engine.db_quiet()
    assert engine.store.setting(ACTIVE_SETTING) == str(active)
    original, = engine.sessions.runs(active)
    assert original.ended_at is None and original.missing_segments == 0
    assert ask(engine, "session_new") is False
    assert errors(engine) == [] and engine.session_id != active and engine.tracker.runs == []
    saved, = engine.sessions.runs(active)
    assert saved.seed == 21 and saved.ended_at is not None and saved.missing_segments == 1
