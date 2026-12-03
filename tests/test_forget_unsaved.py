"""Mapa que esperava o banco (disco cheio, banco travado) sai com a sessão dele: a confirmação já o contou como excluído.
Só com a exclusão feita, e nunca o mapa de outra sessão."""

from datetime import timedelta
import sqlite3
from types import SimpleNamespace

import pytest

from test_confirm_delete import _world
from test_delete_shown import confirm, shown
from test_support_data import NOW
from truediv.engine_loop import LoopMixin
from truediv.runs import Run


def _waiting(engine, *owners):
    """Um mapa não gravado por sessão dada."""
    runs = [Run(70 + n, "MapPit", 70 + n, NOW - timedelta(minutes=10 - n), None) for n in range(len(owners))]
    engine._unsaved = {(run.started_at, run.seed): (run, owner) for run, owner in zip(runs, owners)}
    return dict(engine._unsaved)


def _late(engine, *owners):
    """Uma leitura tardia (que o banco ainda não gravou) por sessão dada."""
    engine._late_reads[:] = [SimpleNamespace(session_id=owner, back=None) for owner in owners]
    return list(engine._late_reads)


def _saved(engine):
    """O que fica no banco depois de o motor gravar o que esperava: (seed, sessão) de cada mapa."""
    LoopMixin._persist(engine)
    return sorted(tuple(row) for row in engine.store.db.execute("SELECT seed, session_id FROM runs"))


def test_map_counted_as_deleted_is_not_written_later(tmp_path):
    engine, (first, _), (second, _) = _world(tmp_path, images=False)
    _waiting(engine, first, second, first, engine.session_id)
    preview = shown(engine, first)
    assert preview["maps"] == 3 and confirm(engine, first, preview) == []
    assert sorted(owner for _, owner in engine._unsaved.values()) == [second, engine.session_id]
    assert _saved(engine) == [(33, second), (71, second), (73, engine.session_id)]
    assert not engine._unsaved


def test_active_session_deleted_does_not_write_its_maps_again(tmp_path):
    engine, (first, _), (second, _) = _world(tmp_path, images=False)
    active = engine.session_id
    engine.tracker.runs += [Run(90 + n, "MapPit", 90 + n, NOW - timedelta(minutes=n), None) for n in range(3)]
    waiting = _waiting(engine, active, second)
    preview = shown(engine, active)
    assert preview["maps"] == 3 and confirm(engine, active, preview) == []  # os dois regravados e o que esperava
    assert engine._unsaved == {key: kept for key, kept in waiting.items() if kept[1] == second}
    assert _saved(engine) == [(22, first), (33, second), (71, second)]


def test_refused_deletion_keeps_the_map_waiting(tmp_path):
    engine, (first, _), (second, _) = _world(tmp_path, images=False)
    waiting = _waiting(engine, first, second)
    preview = shown(engine, first)
    assert confirm(engine, first, {**preview, "mark": "0" * 32}) and engine._unsaved == waiting
    assert engine._forget_session(first, "0" * 32) is None and engine._unsaved == waiting  # recusada já com a trava
    assert (70, first) in _saved(engine)


@pytest.mark.parametrize("table", ["runs", "sessions"])
def test_undone_deletion_keeps_the_map_waiting(tmp_path, table):
    engine, (first, _), (second, _) = _world(tmp_path, images=False)
    waiting = _waiting(engine, first, second)
    engine.store.db.execute(f"CREATE TEMP TRIGGER fail BEFORE DELETE ON {table} BEGIN SELECT RAISE(ABORT, 'x'); END")
    with pytest.raises(sqlite3.Error):
        engine._forget_session(first)
    assert engine._unsaved == waiting and not engine.store.db.in_transaction
    assert {(22, first), (70, first)} <= set(_saved(engine))


@pytest.mark.parametrize("table", [None, "runs", "sessions"])
def test_deletion_that_does_not_happen_keeps_the_late_reads_too(tmp_path, table):
    engine, (first, _), (second, _) = _world(tmp_path, images=False)
    waiting, late = _waiting(engine, first, second), _late(engine, first, second)
    if table is None:
        assert engine._forget_session(first, "0" * 32) is None  # recusada: a marca não é mais a do que sairia
    else:
        engine.store.db.execute(f"CREATE TEMP TRIGGER fail BEFORE DELETE ON {table} BEGIN SELECT RAISE(ABORT, 'x'); END")
        with pytest.raises(sqlite3.Error):
            engine._forget_session(first)
    assert engine._unsaved == waiting and engine._late_reads == late


def test_deletion_takes_only_the_late_reads_of_its_session(tmp_path):
    engine, (first, _), (second, _) = _world(tmp_path, images=False)
    waiting, late = _waiting(engine, first, second), _late(engine, first, second)
    assert confirm(engine, first, shown(engine, first)) == []
    assert engine._late_reads == late[1:] and engine._unsaved == {k: v for k, v in waiting.items() if v[1] == second}
