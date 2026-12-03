"""O banco trava exatamente na leitura do primeiro estado: sem saber o que ele tem dos mapas, nenhum sai como firme."""

from datetime import timedelta

import pytest

from test_db_locked import Lock, states, watched
from test_engine_capture import T0
from test_late_read import open_engine
from truediv.engine import Engine
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.runs import Run, Stack

FIRM, UNREAD, DISMISSED, MISSING = 1, 2, 3, 4  # seeds
REAL = [(MISSING, "unknown"), (DISMISSED, "approx"), (UNREAD, "unknown"), (FIRM, "firm")]


def write_maps(folder, *seeds):
    """Uma sessão gravada, com mapas fechados e lidos: um firme, um com células não lidas, um com aviso dispensado e
    um com entrada sem leitura."""
    engine = open_engine(folder)
    for seed in seeds:
        at = T0 + timedelta(minutes=10 * seed)
        run = Run(seed, "MapPit", seed, at, at + timedelta(minutes=5), map_seconds=300.0, league="Standard",
                  league_confirmed=True, loot={"divine": Stack(2, 1.0)}, missing_segments=int(seed == MISSING))
        engine.store.save(run, engine.session_id)
        if seed in (UNREAD, DISMISSED):
            read = engine.quality.add_read(at, "volta", engine.session_id, {})
            engine.quality.add_unknowns(read, (at.isoformat(), seed), 1, [(0, 0, 1, "x.png")], 600)
        if seed == DISMISSED:
            engine.quality.dismiss_cell(engine.quality.cells((at.isoformat(), seed))[0]["id"], at)
    engine.store.close()


def open_locked(folder, monkeypatch, locked=True):
    """O motor aberto com a trava de outro programa no primeiro estado (`locked`) ou logo depois dele."""
    held, real = [], Engine.keep_first_state

    def keep(engine):
        engine.store.db.execute("PRAGMA busy_timeout = 0")
        if not locked:
            real(engine)
        held.append(Lock(folder))
        if locked:
            real(engine)

    with monkeypatch.context() as patch:
        patch.setattr(Engine, "keep_first_state", keep)
        engine = watched(open_engine(folder))
    assert (engine._last_state is None) is locked
    return engine, held[0]


def shown(engine):
    engine.sent.clear()
    engine.publish(force=True)
    state = states(engine)[-1]
    return [(run["seed"], run["confidence"]["level"]) for run in state["runs"]], state


def test_no_map_is_firm_while_the_database_never_answered(tmp_path, monkeypatch):
    write_maps(tmp_path, FIRM, UNREAD, DISMISSED, MISSING)
    engine, lock = open_locked(tmp_path, monkeypatch)
    levels, state = shown(engine)
    assert state["db_busy"] and levels == [(MISSING, "unknown"), (DISMISSED, "approx"), (UNREAD, "approx"), (FIRM, "approx")]
    assert state["current"]["confidence"]["level"] == "unknown" and state["confidence"]["level"] == "unknown"
    assert state["confidence"]["maps"] == {"firm": 0, "approx": 3, "unknown": 1}
    reasons = [run["confidence"]["reasons"] for run in state["runs"]]
    assert reasons == [[{"code": "no_base", "count": 1}], [], [], []]  # o que a memória sabe fica; nada inventado
    lock.release()
    engine._db_quiet_until = 0.0
    levels, state = shown(engine)
    assert not state["db_busy"] and levels == REAL  # liberou: vale o que o banco tem
    engine.store.close()


def test_session_of_firm_maps_is_not_firm_either(tmp_path, monkeypatch):
    """Sem confiança nenhuma o total da sessão aparecia sem marca, como exato."""
    write_maps(tmp_path, FIRM)
    engine, lock = open_locked(tmp_path, monkeypatch)
    levels, state = shown(engine)
    assert levels == [(FIRM, "approx")] and state["confidence"]["level"] == "approx"
    assert state["session"]["loot_divine"] == 2.0
    engine.tracker.unreadable = 1
    assert shown(engine)[1]["confidence"]["level"] == "unknown"
    lock.release()
    engine.store.close()


def test_map_in_progress_is_not_in_the_confidence_of_the_session(tmp_path, monkeypatch):
    engine, lock = open_locked(tmp_path, monkeypatch)
    levels, state = shown(engine)
    assert levels == [] and state["confidence"] is None and state["current"] is None
    for event in (AreaGenerated(T0, "MapPit", 9), AreaLoaded(T0, "MapPit", 9)):
        engine.tracker.feed(event)
    assert engine.tracker.waiting
    levels, state = shown(engine)
    assert levels == [(9, "approx")] and state["confidence"] is None
    lock.release()
    engine.store.close()


@pytest.mark.parametrize("lock_at", ["after_first_state", "after_publish"])
def test_normal_lock_keeps_the_marks_of_the_last_state(tmp_path, monkeypatch, lock_at):
    """A trava depois do primeiro estado é a de todo dia: as marcas são as do banco, a firme também."""
    write_maps(tmp_path, FIRM, UNREAD, DISMISSED, MISSING)
    engine, lock = open_locked(tmp_path, monkeypatch, locked=False)
    if lock_at == "after_publish":
        lock.release()
        assert shown(engine)[0] == REAL
        lock = Lock(tmp_path)
    levels, state = shown(engine)
    assert state["db_busy"] and levels == REAL and state["confidence"]["maps"] == {"firm": 1, "approx": 1, "unknown": 2}
    lock.release()
    engine.store.close()
