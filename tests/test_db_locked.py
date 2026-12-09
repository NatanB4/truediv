"""Database locked by another program (engine QA A2, including the review fixes).

The lock is real (`BEGIN EXCLUSIVE` on another connection) and the engine clock is simulated. The 5 s interval
really expires without waiting. The map return, its supporting read, and the entry cost do not need a database at that moment.
"""

from datetime import timedelta
import sqlite3
from types import SimpleNamespace

import numpy as np
import pytest

from test_engine_capture import HIDEOUT, T0
from test_late_read import GH, GW, IN_HIDEOUT, IN_MAP, _engine_at_the_return, _saved, open_engine
from truediv import engine_capture
from truediv.capture import Capture, Outcome
from truediv.contracts import UNIDENTIFIED_UNIQUE_KEY, DetectedItem, SnapshotResult, UnidentifiedUnique
from truediv.engine_guard import DB_BUSY, GENERIC
from truediv.engine_late import LATE_KEPT
from truediv.engine_loop import SAVED_LATE
from truediv.engine_screen import DB_RETRY_SECONDS, STATE_SECONDS
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.quality_store import RunKey
from truediv.read_quality import Assessment, Quality
from truediv.runs import Stack

ARRIVAL = SimpleNamespace(pid=1, map_area="MapPit", map_seed=240446755)
PIECE = UnidentifiedUnique(1, 4, 2, 3, ("Astramentis",), 0.7)

PROFILE = {"name": "QA", "components": [
    {"kind": "manual", "label": "Waystone", "price": 0.5, "unit": "div", "quantity": 1},
    {"kind": "tablet", "label": "Breach Tablet", "price": 2, "unit": "div", "uses": 10, "quantity": 1}]}


class Lock:
    """Another program holding a database lock (exclusive lock, like a SQLite editor writing)."""

    def __init__(self, tmp_path, kind="EXCLUSIVE"):
        self.db = sqlite3.connect(tmp_path / "truediv.db", isolation_level=None)
        self.db.execute(f"BEGIN {'DEFERRED' if kind == 'READER' else kind}")
        self.rows = None
        if kind == "READER":  # a viewer with an open query: the database can read, but no writes complete
            self.rows = self.db.execute("SELECT * FROM sqlite_master")
            self.rows.fetchone()

    def release(self):
        if self.rows is not None:
            self.rows.close()
        self.db.rollback()
        self.db.close()


def watched(engine):
    """Simulated clock, no actual wait for the lock, and everything sent to the screen in `engine.sent`."""
    engine.now = 100.0
    engine.mono = lambda: engine.now
    engine.store.db.execute("PRAGMA busy_timeout = 0")
    engine.sent = []
    engine.emit = engine.sent.append
    engine.sql = []
    engine.store.db.set_trace_callback(engine.sql.append)
    return engine


def states(engine):
    return [m for m in engine.sent if m.get("type") == "state"]


def errors(engine):
    return [m["message"] for m in engine.sent if m.get("type") == "error"]


def unknown_frame():
    """Return grid with one occupied cell the reader cannot recognize (row 2, column 3)."""
    frame = np.full((GH, GW, 3), 20, np.uint8)
    y, x = round(2 * GH / 5), round(3 * GW / 12)
    frame[y:y + GH // 5, x:x + GW // 12] = np.random.default_rng(3).integers(0, 255, (GH // 5, GW // 12, 3), np.uint8)
    return frame, SnapshotResult(items=[DetectedItem(2, 3, None, None, 1, 0.3, 0, 0, 0)])


def capture_ready(engine, monkeypatch, chaos=14):
    """The game screen returns the grid for the return with `chaos` (the baseline had 10)."""
    frame, result = unknown_frame()
    monkeypatch.setattr(engine_capture, "capture_grid", lambda *args: Capture(Outcome.CAPTURED_OPEN, frame))
    monkeypatch.setattr(engine_capture, "save_capture", lambda *args: None)
    monkeypatch.setattr(engine, "_read_grid", lambda grid: (result, {"chaos": Stack(chaos, 0.1)}, 1.0))
    monkeypatch.setattr(engine, "_assess", lambda grid, result: Assessment(Quality.COMPLETE))


def key_of(run) -> RunKey:
    return run.started_at.isoformat(), run.seed


def lock_then_return(tmp_path, monkeypatch, kind="EXCLUSIVE"):
    """A complete state, baseline and entry saved, and return captured with the database locked."""
    engine = watched(_engine_at_the_return(tmp_path))
    engine.publish(force=True)
    capture_ready(engine, monkeypatch)
    lock = Lock(tmp_path, kind)
    engine.sent.clear()
    engine.sql.clear()
    engine._capture_return(ARRIVAL, SimpleNamespace())
    return engine, lock


# The return
def test_return_read_under_the_lock_is_kept_whole_and_saved_with_its_link_when_the_window_ends(tmp_path, monkeypatch):
    engine, lock = lock_then_return(tmp_path, monkeypatch)
    run = engine.tracker.runs[-1]
    assert {k: s.quantity for k, s in run.loot.items()} == {"chaos": 4} and run.missing_segments == 0
    assert engine.capture_status["phase"] == "done" and not engine.tracker.pending
    assert errors(engine) == [DB_BUSY]  # the reason, once; never "something went wrong"
    first, *rest = states(engine)
    assert first["capture"]["phase"] == "reading" and not first["db_busy"]  # capture does not wait even to discover the lock
    assert rest and all(s["db_busy"] for s in rest)
    assert not any("loot_divine FROM runs" in sql for sql in engine.sql)  # even the reveal reference does not wait for the lock
    last = states(engine)[-1]
    assert last["capture"]["phase"] == "done" and last["current"]["loot"] and last["db_pending"] >= 1
    assert any(m.get("type") == "loot_revelation" for m in engine.sent)
    for _ in range(4):
        engine.now += DB_RETRY_SECONDS + 0.01
        engine._retry_writes()
        engine.publish(force=True)
        assert states(engine)[-1]["db_busy"] and engine._late_reads
    lock.release()
    engine._retry_writes()  # the window has not expired: nothing touches the database
    assert engine._late_reads
    engine.now += DB_RETRY_SECONDS + 0.01
    engine._retry_writes()  # a loop iteration with no game events
    assert engine._late_reads == [] and engine._unsaved == {} and not engine.db_quiet()
    assert {"type": "notice", "code": "engine.error.saved_late", "params": {}, "message": SAVED_LATE} in engine.sent
    engine.publish(force=True)
    assert states(engine)[-1]["db_busy"] is False and states(engine)[-1]["db_pending"] == 0
    engine.store.close()
    assert _saved(tmp_path) == ({"chaos": 4}, 0, 1)  # the loot and the link to the read that explains it
    reopened = open_engine(tmp_path, *IN_MAP, *IN_HIDEOUT)
    assert reopened.tracker.runs[-1].missing_segments == 0  # previously the map with loot came back flagged
    reopened.store.close()


def test_memory_state_keeps_warning_after_backoff_if_the_return_still_cannot_be_written(tmp_path, monkeypatch):
    engine, lock = lock_then_return(tmp_path, monkeypatch, "IMMEDIATE")
    try:
        engine.now += DB_RETRY_SECONDS + 0.01
        assert not engine.db_quiet()
        engine.publish_memory()  # A return publishes its in-memory state before touching the database again.
        assert states(engine)[-1]["db_busy"] and engine._late_reads
    finally:
        lock.release()
    engine._retry_writes()
    engine.publish(force=True)
    assert not states(engine)[-1]["db_busy"] and not engine._late_reads
    engine.store.close()
    assert _saved(tmp_path) == ({"chaos": 4}, 0, 1)


def test_base_and_return_both_read_under_the_lock_keep_the_base_the_cells_and_the_unnamed_uniques(tmp_path, monkeypatch):
    engine = watched(open_engine(tmp_path))
    engine.publish(force=True)
    tracker, at = engine.tracker, T0 + timedelta(minutes=10)
    lock = Lock(tmp_path)
    frame, result = unknown_frame()
    blank = np.full((GH, GW, 3), 20, np.uint8)
    complete = Assessment(Quality.COMPLETE)
    engine._snapshot(SnapshotResult(), "passiva", {}, 1.0, blank, complete, inventory={"chaos": Stack(10, 0.1)})
    for event in (AreaGenerated(at, "MapPit", 7), AreaLoaded(at, "MapPit", 7),
                  AreaGenerated(at + timedelta(minutes=5), HIDEOUT, 1), AreaLoaded(at + timedelta(minutes=5), HIDEOUT, 1)):
        tracker.feed(event)
    engine._last_unidentified = (PIECE,)
    engine._snapshot(result, "volta", {}, 1.0, frame, complete,
                     inventory={"chaos": Stack(14, 0.1), UNIDENTIFIED_UNIQUE_KEY: Stack(1, 0.0)})
    run, key = tracker.runs[-1], key_of(tracker.runs[-1])
    memory = states(engine)[-1]["current"]
    assert memory["unknown_pending"] == 1 and memory["confidence"]["level"] == "unknown"  # the cell already counts on screen
    lock.release()
    engine.now += DB_RETRY_SECONDS + 1
    engine._retry_writes()
    entry = engine.quality.entries(key)[0]
    bases = {row[0] for row in engine.store.db.execute("SELECT id FROM inventory_reads WHERE source = 'passiva'")}
    assert entry.base_read_id in bases and entry.base_kind.value == "fresh"
    assert [(c["row"], c["col"]) for c in engine.quality.cells(key)] == [(2, 3)]
    assert [p["candidates"] for p in engine.picks.pending(key)] == [["Astramentis"]]
    # the next return uses a read that waited as its baseline: the tracker's saved `ref` resolves to the saved ID
    engine._last_unidentified = ()
    engine._snapshot(SnapshotResult(), "passiva", {}, 1.0, blank, complete, inventory={"chaos": Stack(14, 0.1)})
    assert run.missing_segments == 0
    engine.store.close()


@pytest.mark.parametrize("kind", ["READER", "IMMEDIATE"])
def test_database_that_reads_but_does_not_write_does_not_lose_the_return_either(tmp_path, monkeypatch, kind):
    engine, lock = lock_then_return(tmp_path, monkeypatch, kind)
    run = engine.tracker.runs[-1]
    assert {k: s.quantity for k, s in run.loot.items()} == {"chaos": 4} and run.missing_segments == 0
    assert engine.capture_status["phase"] == "done" and errors(engine) == [DB_BUSY] and engine._late_reads
    lock.release()
    engine.now += DB_RETRY_SECONDS + 0.01
    engine._retry_writes()
    engine.store.close()
    assert _saved(tmp_path) == ({"chaos": 4}, 0, 1)


def test_waiting_return_is_written_with_its_map_in_one_transaction(tmp_path, monkeypatch):
    engine, lock = lock_then_return(tmp_path, monkeypatch)
    lock.release()
    assert engine._flush_late() and not engine.store.db.in_transaction
    assert _saved(tmp_path) == ({"chaos": 4}, 0, 1)  # seen by another connection before the map is written again
    engine.store.close()


def test_map_read_under_the_lock_and_killed_before_it_frees_comes_back_marked_and_without_loot(tmp_path, monkeypatch):
    engine, lock = lock_then_return(tmp_path, monkeypatch)
    lock.release()
    engine.store.close()  # the process dies here with the read still in memory
    reopened = open_engine(tmp_path, *IN_MAP, *IN_HIDEOUT)
    run = reopened.tracker.runs[-1]
    assert (run.loot, run.missing_segments) == ({}, 1)  # never save the loot without its supporting read
    reopened.store.close()


def test_lock_that_arrives_between_the_read_and_the_link_waits_instead_of_marking_the_entry(tmp_path, monkeypatch):
    engine = watched(_engine_at_the_return(tmp_path))
    real, calls = engine.quality.link_return, []

    def busy_once(*args, **kwargs):
        calls.append(args)
        if len(calls) == 1:
            raise sqlite3.OperationalError("database is locked")
        return real(*args, **kwargs)

    monkeypatch.setattr(engine.quality, "link_return", busy_once)
    frame, result = unknown_frame()
    engine._snapshot(result, "volta", {}, 1.0, frame, Assessment(Quality.COMPLETE), inventory={"chaos": Stack(14, 0.1)})
    assert engine.tracker.runs[-1].missing_segments == 0 and len(engine._late_reads) == 1
    engine.now += DB_RETRY_SECONDS + 1
    engine._retry_writes()
    engine.store.close()
    assert _saved(tmp_path) == ({"chaos": 4}, 0, 1)
    rows = sqlite3.connect(tmp_path / "truediv.db").execute("SELECT COUNT(*) FROM inventory_reads").fetchone()[0]
    assert rows == 1  # the read that already had a row is not saved again


def test_passive_reads_waiting_for_the_database_have_a_ceiling_that_never_drops_a_base(tmp_path):
    engine = watched(_engine_at_the_return(tmp_path))
    lock = Lock(tmp_path)
    blank = np.full((GH, GW, 3), 20, np.uint8)
    for index in range(LATE_KEPT + 40):
        ref = engine._record_read(blank, SnapshotResult(), {"chaos": Stack(index + 1, 0.1)}, "passiva", T0)
        if index == 0:
            engine.tracker._entry_baseline_ref = first = ref
    assert len(engine._late_reads) == LATE_KEPT and engine._late_reads[0] is first and engine._late_reads[-1] is ref
    lock.release()
    engine.store.close()


# The screen
def test_screen_keeps_its_pace_and_does_not_touch_the_database_while_the_lock_lasts(tmp_path):
    engine = watched(_engine_at_the_return(tmp_path))
    engine.publish(force=True)
    lock = Lock(tmp_path)
    engine.sent.clear()
    engine.publish(force=True)  # discover the lock
    assert states(engine)[-1]["db_busy"] is True and engine.db_quiet()
    engine.sql.clear()
    started = engine.now
    while engine.now < started + DB_RETRY_SECONDS - 0.1:
        engine.now += 0.05
        engine.publish()  # the engine loop without `force`
    # Previously: 20 states per second while locked, because the dispatched version kept becoming invalid.
    assert len(states(engine)) == 1 + int((DB_RETRY_SECONDS - 0.1) / STATE_SECONDS)
    assert engine.sql == []
    lock.release()
    engine.now += 0.2
    engine.publish()  # the window expired: full state returns immediately
    assert states(engine)[-1]["db_busy"] is False
    engine.store.close()


def test_window_that_ends_with_the_lock_still_on_opens_another(tmp_path):
    engine = watched(_engine_at_the_return(tmp_path))
    engine.publish(force=True)
    lock = Lock(tmp_path)
    for _ in range(3):
        engine.publish(force=True)
        assert engine.db_quiet()
        engine.now += DB_RETRY_SECONDS + 0.01
        assert not engine.db_quiet()
    assert all(s["db_busy"] for s in states(engine)[1:])
    lock.release()
    engine.store.close()


def test_first_state_with_the_database_already_locked_has_every_field_of_a_full_state(tmp_path):
    engine = watched(open_engine(tmp_path))
    lock = Lock(tmp_path)
    engine.publish(force=True)
    first = states(engine)[-1]
    lock.release()
    engine.now += DB_RETRY_SECONDS + 1
    engine.publish(force=True)
    full = states(engine)[-1]
    assert first["db_busy"] is True and full["db_busy"] is False
    assert first.keys() == full.keys()
    for field in ("profiles", "notices", "stats", "session_info"):
        assert type(first[field]) is type(full[field])
        if isinstance(full[field], dict):
            assert first[field].keys() == full[field].keys(), field
    assert first["stats"]["periods"].keys() == full["stats"]["periods"].keys()
    engine.store.close()


def test_first_state_with_the_strategies_and_the_session_is_the_one_of_the_opening(tmp_path):
    engine = watched(open_engine(tmp_path))
    engine.commands.put({"cmd": "profile_save", "profile": PROFILE})
    engine._handle_commands()
    engine.store.close()
    engine = watched(open_engine(tmp_path))
    opening_session = engine.session_info()
    lock = Lock(tmp_path)
    engine.publish(force=True)
    first = states(engine)[-1]
    assert first["db_busy"] and [p["name"] for p in first["profiles"]] == ["QA"]
    assert first["session_info"] == opening_session
    assert first["session_info"]["name_kind"] == "date" and first["session_info"]["started_at"]
    lock.release()
    engine.store.close()


def test_state_goes_out_even_when_the_database_never_answered(tmp_path):
    """Even the startup read failed. Fields only the database has are emitted as for an empty database."""
    engine = watched(open_engine(tmp_path))
    engine._last_state = None
    lock = Lock(tmp_path)
    engine.keep_first_state()
    assert engine._last_state is None and not engine.store.db.in_transaction
    engine.publish(force=True)
    empty = states(engine)[-1]
    assert empty["db_busy"] and empty["profiles"] == [] and empty["notices"] == {"open": 0, "items": []}
    assert empty["stats"]["periods"]["today"]["by_map"] == [] and empty["session_info"]["id"] == engine.session_id
    lock.release()
    engine.store.close()


def test_map_opened_during_the_lock_shows_a_confidence_instead_of_nothing(tmp_path):
    engine = watched(_engine_at_the_return(tmp_path))
    engine.publish(force=True)
    lock = Lock(tmp_path)
    engine.publish(force=True)
    at = T0 + timedelta(hours=1)
    engine.tail.events = [AreaGenerated(at, "MapIceCave", 9), AreaLoaded(at, "MapIceCave", 9)]
    engine._feed_log()
    engine.publish(force=True)
    shown = states(engine)[-1]["current"]
    assert shown["seed"] == 9 and shown["confidence"]["level"] in ("firm", "approx", "unknown")
    assert shown["unknown_pending"] == 0 and shown["unidentified"] == []
    lock.release()
    engine.store.close()


def test_error_that_is_not_a_lock_reaches_the_screen_with_its_stack_and_does_not_stop_the_return(tmp_path, monkeypatch):
    engine = watched(_engine_at_the_return(tmp_path))
    engine.publish(force=True)
    capture_ready(engine, monkeypatch)
    engine.sent.clear()

    def broken():
        raise sqlite3.OperationalError("no such column: cost_json")

    monkeypatch.setattr(engine.costs, "profiles", broken)
    engine._capture_return(ARRIVAL, SimpleNamespace())
    assert engine.capture_status["phase"] == "done"
    assert states(engine) and not any(s["db_busy"] for s in states(engine))  # it is a different error; do not call it a lock
    assert errors(engine) == [GENERIC] and not engine.db_quiet()
    text = (tmp_path / "truediv.log").read_text(encoding="utf-8")
    assert "estado da tela: OperationalError" in text and "Traceback" in text
    engine.store.close()
    assert _saved(tmp_path) == ({"chaos": 4}, 0, 1)


@pytest.mark.parametrize("kind", ["EXCLUSIVE", "IMMEDIATE"])  # IMMEDIATE: the database can read but cannot write
def test_notice_of_a_phase_seen_during_the_lock_is_recorded_when_it_frees(tmp_path, kind):
    engine = watched(_engine_at_the_return(tmp_path))
    engine.publish(force=True)
    lock = Lock(tmp_path, kind)
    engine._return_failed("grid_timeout")
    lock.release()
    engine.now += DB_RETRY_SECONDS + 1
    engine.publish(force=True)
    assert [item["reason"] for item in states(engine)[-1]["notices"]["items"]] == ["grid_timeout"]
    engine.store.close()
