"""Map left open (engine died) and database that locks, fills up, or fails while checking the entry without a return.

Never `confirmed`: the engine either waits for the database and really checks, or flags the entry.
"""

import gc
import queue
import sqlite3
from types import SimpleNamespace

import pytest

from test_late_read import IN_HIDEOUT, IN_MAP, open_engine, play_until_the_return
from truediv import engine_start
from truediv.quality_store import BaseKind, QualityStore
from truediv.store import RunStore



@pytest.fixture(autouse=True)
def no_catalog(tmp_path, monkeypatch):
    """Without icons, the engine starts instantly. The checks here do not depend on them."""
    monkeypatch.setattr("test_late_read.CACHE", tmp_path / "cache")


LOCKED, FULL, BAD = "database is locked", "database or disk is full", "database disk image is malformed"


@pytest.fixture
def broken(monkeypatch):
    """`broken(onde, texto, vezes)`: the operation fails the first `vezes` times."""
    def arm(where, text, times=1):
        owner, name = {"read": (QualityStore, "entries"), "save": (RunStore, "save")}[where]
        real, left = getattr(owner, name), [times]

        def step(self, *args):
            if left[0] > 0:
                left[0] -= 1
                if where == "save":
                    self.db.execute("INSERT INTO settings VALUES ('meia', 'x')")
                raise (sqlite3.DatabaseError if text == BAD else sqlite3.OperationalError)(text)
            return real(self, *args)
        monkeypatch.setattr(owner, name, step)
        return left
    return arm


def left_in_the_map(tmp_path):
    play_until_the_return(open_engine(tmp_path), read_return=False)  # the process died in the map


def reopened(tmp_path):
    """Startup in `main`: wait for the database and rebuild the engine when database access is denied."""
    sent = []
    engine = engine_start.open_when_possible(lambda: open_engine(tmp_path, *IN_MAP, *IN_HIDEOUT), sent.append, queue.Queue(),
                                             lambda seconds: None)
    return engine, [m["kind"] for m in sent if m["type"] == "db_wait"]


def state(engine):
    sent = []
    engine.emit = sent.append
    engine.publish(force=True)
    run, = [m for m in sent if m["type"] == "state"][-1]["runs"]
    return run["state"], run["incomplete"], run["confidence"]["level"]


@pytest.mark.parametrize("where", ["read", "save"])
@pytest.mark.parametrize(("text", "kind"), [(LOCKED, "busy"), ("disk I/O error", "unavailable")])
@pytest.mark.parametrize("times", [1, 3])
def test_opening_waits_for_the_database_and_checks_the_entry_for_real(tmp_path, broken, where, text, kind, times):
    left_in_the_map(tmp_path)
    left = broken(where, text, times)
    engine, waited = reopened(tmp_path)
    assert left == [0] and waited == [kind]
    assert engine.tracker.runs[-1].missing_segments == 1 and state(engine) == ("partial", True, "unknown")
    assert engine.store.history()[0]["missing_segments"] == 1 and engine.store.setting("meia") is None
    engine.store.close()
    again, waited = reopened(tmp_path)
    assert waited == [] and again.tracker.runs[-1].missing_segments == 1  # do not flag it again
    again.store.close()


@pytest.mark.parametrize("where", ["read", "save"])
def test_disk_full_leaves_and_the_next_opening_checks_the_entry_for_real(tmp_path, broken, where):
    left_in_the_map(tmp_path)
    raw = sqlite3.connect(tmp_path / "truediv.db")
    before = raw.execute("SELECT missing_segments FROM runs").fetchall()
    raw.close()
    left = broken(where, FULL)
    with pytest.raises(sqlite3.OperationalError):
        reopened(tmp_path)
    gc.collect()  # the exited process does not hold the database
    raw = sqlite3.connect(tmp_path / "truediv.db")
    assert raw.execute("SELECT missing_segments FROM runs").fetchall() == before  # the map was not flagged without being checked
    raw.close()
    engine, waited = reopened(tmp_path)
    assert left == [0] and waited == []
    assert engine.tracker.runs[-1].missing_segments == 1 and state(engine) == ("partial", True, "unknown")
    assert engine.store.history()[0]["missing_segments"] == 1 and engine.store.setting("meia") is None
    engine.store.close()


@pytest.mark.parametrize("where", ["read", "save"])
def test_trouble_that_waiting_does_not_solve_leaves_the_entry_marked_and_not_confirmed(tmp_path, broken, where):
    left_in_the_map(tmp_path)
    broken(where, BAD)
    engine, waited = reopened(tmp_path)
    assert waited == [] and engine.tracker.runs[-1].missing_segments == 1
    assert state(engine) == ("partial", True, "unknown") and not engine.store.db.in_transaction
    engine._persist_waiting()  # the loop saves what stayed in memory
    assert engine.store.history()[0]["missing_segments"] == 1
    engine.store.close()


@pytest.mark.parametrize("where", ["read", "save"])
@pytest.mark.parametrize("keep", [True, False], ids=["continued", "closed"])
def test_session_activated_during_the_trouble_is_marked_in_memory_and_saved_when_it_passes(tmp_path, broken, where, keep):
    left_in_the_map(tmp_path)
    engine = open_engine(tmp_path)  # no checks: the database remains as the dead engine left it
    with engine.store.db:
        engine.store.db.execute("UPDATE runs SET missing_segments = 0, ended_at = NULL")
    runs = engine.sessions.runs(engine.session_id)
    assert runs[0].missing_segments == 0 and runs[0].ended_at is None
    broken(where, LOCKED)
    engine._settle_open_run(runs, engine.session_id, keep)
    ended = where == "save" or not keep  # old map: closes if checked; without checking, only closes when the session ends
    assert runs[0].missing_segments == 1 and (runs[0].ended_at is not None) is ended
    assert not engine.store.db.in_transaction and engine.db_quiet()
    engine.mono = lambda: engine._next_write + 1
    engine._retry_writes()
    row = engine.store.history()[0]
    assert row["missing_segments"] == 1 and (row["ended_at"] is not None) is ended and engine.store.setting("meia") is None
    engine.store.close()


def test_entry_already_marked_is_not_marked_again_by_the_trouble(tmp_path, broken):
    left_in_the_map(tmp_path)
    engine = open_engine(tmp_path, *IN_MAP, *IN_HIDEOUT)
    runs = engine.sessions.runs(engine.session_id)
    runs[0].ended_at = None
    assert runs[0].missing_segments == runs[0].entries == 1
    broken("read", LOCKED)
    engine._settle_open_run(runs, engine.session_id)
    assert runs[0].missing_segments == 1
    engine.store.close()


def test_what_was_checked_before_the_save_failed_is_what_stays(tmp_path, broken, monkeypatch):
    """Two entries, the first read with a baseline. Once checked, only the second is flagged, even if writing fails."""
    left_in_the_map(tmp_path)
    engine = open_engine(tmp_path, *IN_MAP, *IN_HIDEOUT)
    runs = engine.sessions.runs(engine.session_id)
    runs[0].ended_at, runs[0].missing_segments, runs[0].entries = None, 0, 2
    read = SimpleNamespace(entry=1, base_kind=BaseKind.FRESH, manual_read_id=None)
    monkeypatch.setattr(engine.quality, "entries", lambda key: [read])
    broken("save", LOCKED)
    engine._settle_open_run(runs, engine.session_id)
    assert runs[0].missing_segments == 1
    engine.store.close()


@pytest.mark.parametrize("keep", [True, False], ids=["continued", "closed"])
@pytest.mark.parametrize("opening", [True, False])
def test_time_of_the_map_that_does_not_fit_a_date_marks_the_entry_and_does_not_stop_the_opening(tmp_path, keep, opening):
    left_in_the_map(tmp_path)
    engine = open_engine(tmp_path, *IN_MAP, *IN_HIDEOUT)
    runs = engine.sessions.runs(engine.session_id)
    runs[0].ended_at, runs[0].missing_segments, runs[0].map_seconds = None, 0, 1e300
    engine.opening = opening
    engine._settle_open_run(runs, engine.session_id, keep)
    assert runs[0].missing_segments == 1 and runs[0].ended_at == (None if keep else runs[0].started_at)
    engine.store.close()
