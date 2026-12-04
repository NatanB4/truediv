"""Session rates with the database locked: each map's level (run_level.py) uses already-read data without touching the
database, and unread data never counts as firm."""

from datetime import timedelta

import numpy as np

from test_db_locked import GH, GW, Lock, states, unknown_frame, watched
from test_engine_capture import HIDEOUT, T0
from test_first_state_locked import FIRM, UNREAD, open_locked, shown, write_maps
from test_late_read import open_engine
from truediv.contracts import SnapshotResult
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.read_quality import Assessment, Quality
from truediv.runs import Stack


def rates(engine):
    """What the screen now receives: the rate badge, how many maps qualify, and how many "?" maps are excluded."""
    session = shown(engine)[1]["session"]
    return session["rate_level"], session["coverage"]["counted"], session["coverage"]["left_out"]


def opened(folder, *seeds):
    write_maps(folder, *seeds)
    engine = watched(open_engine(folder))
    engine.publish(force=True)
    return engine


def test_known_levels_stay_in_the_rates_while_the_database_is_locked(tmp_path):
    engine = opened(tmp_path, FIRM, UNREAD)
    free = rates(engine)
    lock = Lock(tmp_path)
    assert rates(engine) == free == ("firm", 1, 1)
    lock.release()
    engine.now += 60
    engine.store.db.execute("DELETE FROM unknown_cells")
    engine.store.db.commit()
    engine.quality._changed()
    assert rates(engine) == ("firm", 2, 0)  # once unlocked, level comes from the database again
    engine.store.close()


def test_state_before_the_capture_reads_nothing_even_with_cells_to_read_again(tmp_path):
    engine = opened(tmp_path, FIRM, UNREAD)
    engine.quality._changed()
    engine.sql.clear()
    engine.publish_memory()
    assert engine.sql == [] and states(engine)[-1]["session"]["coverage"]["left_out"] == 1
    engine.store.close()


def test_rate_is_not_firm_while_what_was_written_last_is_not_read(tmp_path):
    engine = opened(tmp_path, FIRM, UNREAD)
    engine.quality._changed()  # successful write, then the database locks before it is read again
    lock = Lock(tmp_path)
    assert rates(engine) == ("approx", 1, 1)
    lock.release()
    engine.now += 60
    assert rates(engine) == ("firm", 1, 1)
    engine.store.close()


def test_rate_is_not_firm_before_the_first_read(tmp_path, monkeypatch):
    write_maps(tmp_path, FIRM)
    engine, lock = open_locked(tmp_path, monkeypatch)
    assert rates(engine) == ("approx", 1, 0)
    lock.release()
    engine.now += 60
    assert rates(engine) == ("firm", 1, 0)
    engine.store.close()


def test_cells_that_wait_for_the_database_leave_their_map_out_of_the_rates(tmp_path):
    engine = watched(open_engine(tmp_path))
    engine.publish(force=True)
    at, (frame, result) = T0 + timedelta(minutes=10), unknown_frame()
    complete = Assessment(Quality.COMPLETE)
    lock = Lock(tmp_path)
    engine._snapshot(SnapshotResult(), "passiva", {}, 1.0, np.full((GH, GW, 3), 20, np.uint8), complete,
                     inventory={"divine": Stack(10, 1.0)})
    for event in (AreaGenerated(at, "MapPit", 7), AreaLoaded(at, "MapPit", 7),
                  AreaGenerated(at + timedelta(minutes=5), HIDEOUT, 1), AreaLoaded(at + timedelta(minutes=5), HIDEOUT, 1)):
        engine.tracker.feed(event)
    engine._snapshot(result, "volta", {}, 1.0, frame, complete, inventory={"divine": Stack(12, 1.0)})
    assert [late.back is not None for late in engine._late_reads] == [False, True]
    assert states(engine)[-1]["runs"][0]["confidence"]["level"] == "unknown"
    assert rates(engine) == (None, 0, 1)
    lock.release()
    engine.store.close()
