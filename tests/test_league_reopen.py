"""Re-entering the same map after a league switch (A → B).

The A map closed on switching (or when the app closed). Returning to the same instance within `REENTRY_WINDOW` reopened
that map, and new loot got league B's price in an A map, firm in Div/h (10×0.07 + 6×0.2). Now re-entry after a switch
starts a new map in the active league. Re-entry in the same league still reopens it, as does a map run without a league
(first choice: the "~" of today's confidence rule).
"""

from datetime import timedelta

import numpy as np
import pytest

from test_db_locked import Lock, errors, watched
from test_late_read import GH, GW, HIDEOUT as PIT_HIDEOUT, open_engine
from test_league import ALDUR, CHAOS, HIDEOUT, RITES, T0, LeagueEngine, serve
from truediv import engine_league
from truediv.contracts import SnapshotResult
from truediv.engine_guard import COMMAND_BUSY
from truediv.engine_screen import DB_RETRY_SECONDS
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.read_quality import Assessment, Quality
from truediv.run_model import Run
from truediv.runs import REENTRY_WINDOW, RunTracker, Stack


@pytest.fixture
def server(monkeypatch):
    return serve(monkeypatch)


def in_aldur_with_map_one_read(tmp_path, monkeypatch):
    engine = LeagueEngine(tmp_path)
    monkeypatch.setattr(engine_league, "_now", lambda: engine.clock)  # switching closes the map on the game clock
    engine.send(cmd="league_set", league=ALDUR)
    engine.download()
    engine.play(1, {"chaos": 10}, {"chaos": 20})  # 10 chaos at 0.07; map 1 stays open in the Hideout
    return engine


def to_rites(engine):
    engine.send(cmd="league_set", league=RITES)
    engine.download()
    assert engine.catalog.get("chaos").value_divine == CHAOS[RITES]


def assert_new_map_in_rites(engine, gained):
    first, second = engine.tracker.runs
    assert (first.league, first.loot["chaos"].quantity, first.ended_at is not None) == (ALDUR, 10, True)
    assert [lot.unit for lot in first.loot["chaos"].lots] == [CHAOS[ALDUR]]
    assert (second.league, second.seed, second.loot["chaos"].quantity) == (RITES, 1, gained)
    assert [lot.unit for lot in second.loot["chaos"].lots] == [CHAOS[RITES]]
    assert engine.rows("league, entries") == [(ALDUR, 1), (RITES, 1)]


def test_reentering_the_same_map_after_the_change_starts_a_map_in_the_new_league(tmp_path, server, monkeypatch):
    engine = in_aldur_with_map_one_read(tmp_path, monkeypatch)
    to_rites(engine)
    engine.read(chaos=20)  # the new league's baseline
    engine.enter(1)  # the same instance a few minutes later
    engine.leave(chaos=26)
    engine._persist()
    assert_new_map_in_rites(engine, 6)
    stats = engine.tracker.session_stats(engine.clock)
    assert stats["coverage"]["counted"] == 2  # each map priced using its league


def test_reentering_after_the_change_with_the_return_still_unread_starts_a_map_in_the_new_league(tmp_path, server, monkeypatch):
    engine = in_aldur_with_map_one_read(tmp_path, monkeypatch)
    engine.read(chaos=20)
    engine.enter(2)
    engine.clock += timedelta(minutes=5)
    engine.tracker.feed(AreaGenerated(engine.clock, HIDEOUT, 1))
    engine.tracker.feed(AreaLoaded(engine.clock, HIDEOUT, 1))
    to_rites(engine)  # return pending at switch: the entry is flagged as before
    engine.read(chaos=25)
    engine.enter(2)
    engine.leave(chaos=27)
    engine._persist()
    closed, new = engine.tracker.runs[1:]
    assert (closed.league, closed.missing_segments, closed.loot) == (ALDUR, 1, {})
    assert (new.league, new.seed, new.loot["chaos"].quantity, new.loot["chaos"].lots[0].unit) == (RITES, 2, 2, CHAOS[RITES])


def test_reentering_after_the_window_was_already_a_new_map(tmp_path, server, monkeypatch):
    engine = in_aldur_with_map_one_read(tmp_path, monkeypatch)
    to_rites(engine)
    engine.read(chaos=20)
    engine.clock += REENTRY_WINDOW
    engine.enter(1)
    engine.leave(chaos=26)
    engine._persist()
    assert_new_map_in_rites(engine, 6)


def test_new_session_after_the_change_starts_the_map_in_it(tmp_path, server, monkeypatch):
    engine = in_aldur_with_map_one_read(tmp_path, monkeypatch)
    old = engine.session_id
    to_rites(engine)
    engine.send(cmd="session_new")
    engine.read(chaos=20)
    engine.enter(1)
    engine.leave(chaos=26)
    engine._persist()
    [run] = engine.tracker.runs
    assert (run.league, run.loot["chaos"].lots[0].unit) == (RITES, CHAOS[RITES]) and engine.session_id != old


@pytest.mark.parametrize("map_league, in_use, reopens", [
    (ALDUR, ALDUR, True),  # same league: re-entry continues the map (app reopened, session resumed)
    (ALDUR, RITES, False),  # the app reopens already in a different league
    (None, ALDUR, True),  # map run without a league: today's "~" (made_without_league)
])
def test_map_closed_with_the_app_reopens_only_in_its_own_league(map_league, in_use, reopens):
    tracker = RunTracker(league=lambda: (in_use, True))
    closed = Run(1, "MapIceCave", 7, T0, league=map_league, league_confirmed=True)
    closed.ended_at = T0 + timedelta(minutes=5)
    tracker.runs = [closed]
    at = T0 + timedelta(minutes=10)
    tracker.feed(AreaGenerated(at, "MapIceCave", 7))
    tracker.feed(AreaLoaded(at, "MapIceCave", 7))
    assert (tracker.current is closed) is reopens and len(tracker.runs) == (1 if reopens else 2)
    assert tracker.current.league == (map_league if reopens else in_use)


def test_change_with_the_database_locked_changes_nothing_and_the_reentry_after_it_is_a_new_map(tmp_path, monkeypatch):
    engine = watched(open_engine(tmp_path))
    engine.league.set_available([{"id": league, "name": league, "fetched_at": None} for league in (ALDUR, RITES)], T0)

    def choose(league):
        engine.sent.clear()
        engine.commands.put({"cmd": "league_set", "league": league})
        engine._handle_commands()

    def visit(at, back):
        for event in (AreaGenerated(at, "MapPit", 9), AreaLoaded(at, "MapPit", 9),
                      AreaGenerated(at + timedelta(minutes=5), PIT_HIDEOUT, 1),
                      AreaLoaded(at + timedelta(minutes=5), PIT_HIDEOUT, 1)):
            engine.tracker.feed(event)
        engine._snapshot(SnapshotResult(), "volta", {}, 1.0, np.full((GH, GW, 3), 20, np.uint8),
                         Assessment(Quality.COMPLETE), inventory={"chaos": Stack(back, 0.1)})

    choose(ALDUR)
    engine.tracker.snapshot({"chaos": Stack(10, 0.1)}, T0)
    visit(T0 + timedelta(minutes=1), 14)
    lock = Lock(tmp_path)
    choose(RITES)
    assert errors(engine) == [COMMAND_BUSY] and engine.league.choice.id == ALDUR  # nothing changes, even in memory
    assert engine.tracker.current is engine.tracker.runs[0]
    lock.release()
    engine.now += DB_RETRY_SECONDS + 1
    monkeypatch.setattr(engine_league, "_now", lambda: T0 + timedelta(minutes=7))
    choose(RITES)
    assert errors(engine) == [] and engine.tracker.current is None
    visit(T0 + timedelta(minutes=8), 16)
    first, second = engine.tracker.runs
    assert (first.league, second.league, second.entries) == (ALDUR, RITES, 1)
    rows = engine.store.db.execute("SELECT league, entries FROM runs ORDER BY started_at").fetchall()
    assert rows == [(ALDUR, 1), (RITES, 1)]
    engine.store.close()
