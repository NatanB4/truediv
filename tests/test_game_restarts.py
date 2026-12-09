from contextlib import closing
from datetime import timedelta

import pytest

from client_log_fixture import ClientLog, HIDEOUT, MAP, OTHER_MAP
from truediv.costs import CostLine, RunCost
from truediv.engine import Engine
from truediv.log_clock import LogClock
from truediv.runs import REENTRY_WINDOW, RunTracker, Stack


def fixed_cost():
    return RunCost("profile", [CostLine("Synthetic", 1, 1.0)])


@pytest.mark.parametrize("read_before_exit", [False, True], ids=["inside_map", "in_hideout"])
def test_same_instance_after_game_restart_keeps_one_run(tmp_path, read_before_exit):
    log = ClientLog(tmp_path / "Client.txt")
    tail = log.tail()
    charges = []

    def charge():
        charges.append(1)
        return fixed_cost()

    tracker = RunTracker(charge, lambda: ("League", True))
    tracker.snapshot({"chaos": Stack(3, 0.1)}, log.at)
    log.visit(MAP)
    log.feed(tail, tracker)
    run = tracker.current
    if read_before_exit:
        log.visit(HIDEOUT)
        log.feed(tail, tracker)
        tracker.snapshot({"chaos": Stack(4, 0.1)}, log.at)

    log.pid += 1
    log.visit(HIDEOUT)
    log.feed(tail, tracker)
    tracker.snapshot({"chaos": Stack(4, 0.1)}, log.at)
    log.visit(MAP, seconds=REENTRY_WINDOW.total_seconds() - 5)
    log.feed(tail, tracker)

    assert tracker.runs == [run] and tracker.current is run
    assert (run.entries, run.missing_segments, len(charges)) == (2, int(not read_before_exit), 1)


@pytest.mark.parametrize("change", ["map", "seed", "timeout", "league", "unknown_league"])
def test_game_restart_opens_new_run_without_matching_instance_window_and_league(tmp_path, change):
    log = ClientLog(tmp_path / "Client.txt")
    tail = log.tail()
    league = None if change == "unknown_league" else "League"
    tracker = RunTracker(fixed_cost, lambda: (league, bool(league)))
    log.visit(MAP)
    log.feed(tail, tracker)
    log.pid += 1
    if change in {"league", "unknown_league"}:
        league = "Other League"
    next_map = OTHER_MAP if change == "map" else (MAP[0], MAP[1] + 1, MAP[2]) if change == "seed" else MAP
    log.visit(next_map, seconds=REENTRY_WINDOW.total_seconds() if change == "timeout" else 1)
    log.feed(tail, tracker)

    assert [(run.entries, run.missing_segments, run.cost_divine) for run in tracker.runs] == [(1, 1, 1.0), (1, 0, 1.0)]


@pytest.mark.parametrize("os_exit", [False, True], ids=["pid_change", "process_gone_then_pid_change"])
def test_engine_game_restart_reuses_the_database_row_and_session(tmp_path, os_exit):
    log = ClientLog(tmp_path / "Client.txt")
    db = tmp_path / "runs.db"
    engine = Engine(log.path, tmp_path / "cache", tmp_path / "captures", db, lambda _: None, offline=True)
    engine.tail.times = LogClock(lambda: log.at, lambda: (log.at - log.start).total_seconds(), live=True)

    def poll():
        engine.tail.poll()
        engine._feed_log()

    with closing(engine.store):
        log.visit(MAP)
        poll()
        row, = engine.store.db.execute("SELECT rowid, session_id FROM runs").fetchall()
        assert row[1] == engine.session_id
        if os_exit:
            engine.health.clock = lambda: (log.at - log.start).total_seconds()
            assert engine.health.game_running is True
            engine.health.alive = lambda _: False
            log.at += timedelta(seconds=5)
            assert engine._check_game_exit()
        log.pid += 1
        log.visit(HIDEOUT)
        poll()
        engine.tracker.snapshot({}, log.at)
        log.visit(MAP)
        poll()
        assert engine.store.db.execute("SELECT rowid, session_id, entries, missing_segments FROM runs").fetchall() == [
            (*row, 2, 1),
        ]


def test_engine_keeps_the_map_clock_until_the_restarted_game_reenters(tmp_path):
    log = ClientLog(tmp_path / "Client.txt")
    engine = Engine(log.path, tmp_path / "cache", tmp_path / "captures", tmp_path / "runs.db",
                    lambda _: None, offline=True)
    jump = timedelta(0)
    engine.tail.times = LogClock(lambda: log.at + jump, lambda: (log.at - log.start).total_seconds(), live=True)

    def poll():
        engine.tail.poll()
        engine._feed_log()

    with closing(engine.store):
        log.visit(MAP)
        poll()
        run = engine.tracker.current
        jump = timedelta(hours=1)
        poll()
        log.at += jump
        engine.tail.times.mono = lambda: (log.at - log.start - jump).total_seconds()
        engine.tail.times.wall = lambda: log.at
        log.pid += 1
        log.visit(HIDEOUT)
        poll()
        assert engine.tracker.current is None and run.missing_segments == 1
        poll()  # No new events. The old timeline stays available even though the run is closed.
        assert engine.tail.times.shift == jump
        log.visit(MAP)
        poll()
        assert engine.tracker.current is run and run.entries == 2


def test_switching_leagues_during_a_game_restart_blocks_reopening_an_unscoped_map(tmp_path):
    log = ClientLog(tmp_path / "Client.txt")
    engine = Engine(log.path, tmp_path / "cache", tmp_path / "captures", tmp_path / "runs.db",
                    lambda _: None, offline=True)
    engine.tail.times = LogClock(lambda: log.at, lambda: (log.at - log.start).total_seconds(), live=True)

    def poll():
        engine.tail.poll()
        engine._feed_log()

    with closing(engine.store):
        engine.league.set_available([{"id": "Synthetic League", "name": "Synthetic League"}], log.at)
        log.visit(MAP)
        poll()
        run = engine.tracker.current
        assert run.league is None
        log.pid += 1
        log.visit(HIDEOUT)
        poll()
        engine._choose_league("Synthetic League", False)
        log.visit(MAP)
        poll()
        assert [(r.league, r.entries, r.missing_segments) for r in engine.tracker.runs] == [
            (None, 1, 1), ("Synthetic League", 1, 0),
        ]
