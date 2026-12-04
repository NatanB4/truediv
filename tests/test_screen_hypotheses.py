"""Provas do estado enviado pelo motor com uma trava real no SQLite."""

from collections import Counter
from dataclasses import replace
from datetime import timedelta

import pytest

from history_world import NOW, freeze
from test_db_locked import Lock, key_of, states, watched
from test_league import ALDUR, write_catalog
from truediv.engine import Engine
from truediv.runs import Run, Stack


@pytest.fixture
def engine(tmp_path, monkeypatch):
    freeze(monkeypatch)
    log = tmp_path / "Client.txt"
    log.touch()
    cache = write_catalog(tmp_path / "cache")
    engine = watched(Engine(log, cache, tmp_path / "live", tmp_path / "truediv.db", lambda _: None, offline=True))
    yield engine
    engine.store.close()


def command(engine, cmd, **fields):
    engine.sent.clear()
    engine.commands.put({"cmd": cmd, **fields})
    engine._handle_commands()
    return engine.sent


def saved_maps(engine, count):
    session = engine.sessions.create("Mapas de teste", NOW - timedelta(hours=8), ALDUR)
    for number in range(1, count + 1):
        at = NOW - timedelta(hours=8) + timedelta(minutes=10 * number)
        run = Run(number, "MapPit", number, at, at + timedelta(minutes=5), map_seconds=300.0,
                  loot={"divine": Stack(2, 1.0)}, league=ALDUR, league_confirmed=True)
        engine.store.save(run, session)
        if number == 1:
            first = run
    return session, first


def add_cell(engine, session, run):
    read = engine.quality.add_read(run.ended_at, "volta", session, {})
    engine.quality.add_unknowns(read, key_of(run), 1, [(0, 0, 1, "x.png")], 600)
    cell, = engine.quality.cells(key_of(run))
    return cell["id"]


def test_session_switch_cannot_show_firm_rates_with_only_the_previous_state(engine, tmp_path, monkeypatch):
    session, _ = saved_maps(engine, 1)
    command(engine, "state")
    assert states(engine)[-1]["session_info"]["id"] != session
    locks = []
    emit = engine.emit

    def lock_on_activation(message):
        emit(message)
        if message["type"] == "notice" and engine.session_id == session:
            locks.append(Lock(tmp_path))

    try:
        with monkeypatch.context() as patch:
            patch.setattr(engine, "emit", lock_on_activation)
            command(engine, "session_activate", id=session)
        assert len(locks) == 1
        state = states(engine)[-1]
        assert state["db_busy"] and engine.session_id == session
        assert state["current"]["confidence"]["level"] == "approx"
        assert state["session"]["rate_map"] == 24.0
        assert state["session"]["rate_level"] == state["stats"]["session"]["rate_level"] == "approx"
    finally:
        for lock in locks:
            lock.release()

    engine.now += 60
    command(engine, "state")
    state = states(engine)[-1]
    assert state["session_info"]["id"] == session and state["session"]["rate_level"] == "firm"


def test_dismissing_a_cell_on_an_old_map_updates_the_session_seal(engine, tmp_path, monkeypatch):
    session, old = saved_maps(engine, 34)
    cell = add_cell(engine, session, old)
    command(engine, "session_activate", id=session)
    state = states(engine)[-1]
    assert old.seed not in [run["seed"] for run in state["runs"]]
    assert state["confidence"]["maps"] == {"firm": 33, "approx": 0, "unknown": 1}
    old_seeds = {run.seed for run in engine.tracker.runs[:-30]}
    recalculated = Counter()
    locks = []
    stats, confidence = engine._stats_state, engine._confidence

    def count_old_maps(payload, *args, **kwargs):
        if payload["seed"] in old_seeds:
            recalculated[payload["seed"]] += 1
        return confidence(payload, *args, **kwargs)

    def lock_after_stats(now):
        result = stats(now)  # as taxas já leram a contagem atual; ainda falta publicar o selo
        locks.append(Lock(tmp_path))
        return result

    try:
        with monkeypatch.context() as patch:
            patch.setattr(engine, "_stats_state", lock_after_stats)
            patch.setattr(engine, "_confidence", count_old_maps)
            command(engine, "cell_dismiss", id=cell, confirm=True)
            for _ in range(4):
                engine.publish_memory()
        assert len(locks) == 1
        publications = states(engine)
        assert len(publications) == 5
        assert recalculated == Counter(dict.fromkeys(old_seeds, 1))
        for state in publications:
            assert state["db_busy"]
            assert state["confidence"]["maps"] == {"firm": 33, "approx": 1, "unknown": 0}
            assert state["confidence"]["reasons"] == [{"code": "dismissed", "count": 1}]
    finally:
        for lock in locks:
            lock.release()

    engine.now += 60
    command(engine, "state")
    assert states(engine)[-1]["confidence"] == state["confidence"]


def test_confidence_signature_distinguishes_maps_even_with_shared_loot(engine):
    _, run = saved_maps(engine, 1)
    other_seed = replace(run, seed=run.seed + 1)
    other_start = replace(run, started_at=run.started_at + timedelta(minutes=1))
    version = engine._confidence_version()
    assert len({engine._confidence_signature(item, version) for item in (run, other_seed, other_start)}) == 3


def test_successful_undo_does_not_report_failure_if_database_locks_after_commit(engine, tmp_path, monkeypatch):
    session, run = saved_maps(engine, 1)
    cell = add_cell(engine, session, run)
    command(engine, "session_activate", id=session)
    assert any("undo" in message for message in command(engine, "cell_label", id=cell, item_id="chaos", quantity=1))
    assert "chaos" in engine.quality.run_state(key_of(run))[0]
    db, locks = engine.store.db, []
    commit = db.commit

    def lock_after_restore():
        commit()
        if not locks and any("UPDATE unknown_cells SET status = 'pending'" in query for query in engine.sql):
            locks.append(Lock(tmp_path))

    try:
        with monkeypatch.context() as patch:
            patch.setattr(db, "commit", lock_after_restore)
            engine.sql.clear()
            messages = command(engine, "cell_restore", id=cell)
        assert len(locks) == 1
    finally:
        for lock in locks:
            lock.release()
    assert engine.quality.cell(cell)["status"] == "pending"
    assert "chaos" not in engine.quality.run_state(key_of(run))[0]
    assert [m["message"] for m in messages if m["type"] == "error" and m.get("cmd") == "cell_restore"] == []
    assert {
        "type": "notice", "code": "engine.quality.cell_restored", "params": {},
        "message": "A célula voltou para conferir."
    } in messages
    state = states(engine)[-1]
    assert state["db_busy"] and state["current"]["unknown_pending"] == 1
