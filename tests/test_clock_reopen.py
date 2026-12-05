"""The Windows clock jumps with a map open, then the app closes and reopens. The same map must not split or incur cost twice.

The map's end is saved on the timeline where it started. Client.txt and Windows are already on the other one.
Without the jump stored with the map, re-entry went unrecognized.
"""

from datetime import datetime, timedelta
import json
import sqlite3

import pytest

from test_log_clock import CRYPT, HOME, PIT, World
from truediv import engine as engine_module, engine_loop, engine_quality, engine_sessions
from truediv.costs import CostLine, RunCost
from truediv.engine_loop import SHIFT_SETTING
from truediv.log_clock import JUMP, LogClock
from truediv.log_watcher import AreaWatcher
from truediv.runs import Stack

JUMPS = [timedelta(hours=3), timedelta(hours=-2), timedelta(days=2190), timedelta(days=-2190), timedelta(seconds=30),
         timedelta(seconds=-30)]
IDS = ["3h", "-2h", "6y", "-6y", "30s", "-30s"]


class Game(World):
    """The real engine on a temporary database, with both clocks controlled by the test and an app that closes and reopens."""

    def __init__(self, tmp_path, monkeypatch):
        super().__init__(tmp_path)
        self.folder, self.engine = tmp_path, None
        monkeypatch.setattr(engine_module, "ClientTail", lambda path, *, live: self.tail)
        world = self

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return world.wall.astimezone(tz) if tz else world.wall.astimezone().replace(tzinfo=None)

        for module in (engine_module, engine_loop, engine_quality, engine_sessions):
            if getattr(module, "datetime", None) is datetime:
                monkeypatch.setattr(module, "datetime", Clock)
        self.go(HOME)
        self.open()

    def open(self):
        self.tail = type(self.tail)(self.path, clock=lambda: self.wall, mono=lambda: self.mono, live=True)
        self.engine = engine_module.Engine(self.path, self.folder / "cache", self.folder / "live", self.folder / "truediv.db",
                                           lambda message: None)
        self.engine.costs.entry_cost = lambda: RunCost("profile", [CostLine("Waystone", 1, 0.5)])
        self.engine.tracker.pricing = self.engine._map_cost

    def play(self, *steps):
        for step in steps:
            if isinstance(step, timedelta):
                self.jump(days=step.days, seconds=step.seconds)
                self.feed()
            elif isinstance(step, tuple):
                self.go(step)
                self.feed()
            elif isinstance(step, int):
                for _ in range(step):
                    self.wait(minutes=1)
                    self.feed()
            else:
                step()

    def feed(self):
        if self.engine is not None:
            self.tail.poll()
            self.engine._feed_log()

    def read(self, chaos):
        def step():
            self.engine.tracker.snapshot({"chaos": Stack(chaos, 1.0)}, self.wall)
            self.engine._persist()
        return step

    def close(self):
        self.engine._quit()
        self.engine.store.close()
        self.engine = None

    def crash(self):
        self.engine.store.close()
        self.engine = None

    def maps(self):
        """(seed, minutes in map, window in minutes, loot, unread, entries, cost) for each saved map."""
        db = sqlite3.connect(self.folder / "truediv.db")
        rows = db.execute("SELECT seed, map_seconds, started_at, ended_at, loot_json, missing_segments, entries, cost_json "
                          "FROM runs ORDER BY rowid").fetchall()
        db.close()

        def window(start, end):
            return round((datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds() / 60) if end else None
        return [(seed, round(seconds / 60), window(start, end), json.loads(loot).get("chaos", [0])[0], missing, entries,
                 json.loads(cost)["total"]) for seed, seconds, start, end, loot, missing, entries, cost in rows]

    def setting(self):
        return self.engine.store.setting(SHIFT_SETTING)


@pytest.fixture
def game(tmp_path, monkeypatch):
    made = Game(tmp_path, monkeypatch)
    yield made
    if made.engine is not None:
        made.engine.store.close()


@pytest.mark.parametrize("jump", JUMPS, ids=IDS)
def test_same_map_entered_again_after_reopening_is_one_map_with_one_cost(game, jump):
    game.play(game.read(10), PIT, 4, jump, 3, HOME, game.read(14), 1)
    game.close()
    game.wait(minutes=2)
    game.open()
    game.play(game.read(14), PIT, 1, HOME, game.read(16), 1)
    game.close()
    (seed, inside, window, loot, missing, entries, cost), = game.maps()
    assert (seed, inside, loot, missing, entries, cost) == (7, 8, 6, 0, 2, 0.5)
    assert window == 12  # 4 + 3 + 1 in Hideout + 2 closed + 1 + 1: exclude the jump


@pytest.mark.parametrize("jump", JUMPS, ids=IDS)
def test_reopening_twice_keeps_the_map(game, jump):
    game.play(game.read(10), PIT, 4, jump, 1, HOME, game.read(14))
    for _ in range(2):
        game.close()
        game.wait(minutes=1)
        game.open()
        game.play(game.read(14))
    game.play(PIT, 1, HOME, game.read(15))
    game.close()
    (seed, inside, _, loot, missing, entries, cost), = game.maps()
    assert (seed, inside, loot, missing, entries, cost) == (7, 6, 5, 0, 2, 0.5)


@pytest.mark.parametrize("jump", JUMPS, ids=IDS)
def test_app_reopened_with_the_player_inside_the_map_is_one_map_and_marked(game, jump):
    game.play(game.read(10), PIT, 4, jump, 1)
    game.close()
    game.wait(minutes=1)
    game.open()
    game.play(2, HOME, game.read(14))
    game.close()
    (seed, inside, window, loot, missing, entries, cost), = game.maps()
    assert (seed, inside, loot, missing, entries, cost) == (7, 7, 0, 1, 1, 0.5) and window == 8  # 4 + 1, 1 closed, 2


@pytest.mark.parametrize("jump", JUMPS, ids=IDS)
def test_engine_that_died_after_the_jump_still_knows_the_map(game, jump):
    game.play(game.read(10), PIT, 4, jump, 1, HOME, game.read(14))
    game.engine.tracker.runs[-1].missing_segments = 0
    game.crash()
    game.wait(minutes=1)
    game.open()
    game.play(game.read(14), PIT, 1, HOME, game.read(15))
    game.close()
    (seed, _, window, _, _, entries, cost), = game.maps()
    assert (seed, entries, cost) == (7, 2, 0.5) and window <= 9


@pytest.mark.parametrize("jump", JUMPS, ids=IDS)
def test_map_of_an_engine_that_died_stays_open_for_as_long_as_without_the_jump(game, jump):
    """The jump does not count as time with the engine closed. If counted, the map would close (or never close) on restart."""
    game.play(game.read(10), PIT, 4, jump, 1, HOME, game.read(14))
    game.crash()
    game.wait(minutes=engine_quality.OPEN_RUN_KEPT.total_seconds() / 60 - 4, poll=False)
    game.open()
    assert game.engine.tracker.current is not None
    game.crash()
    game.wait(minutes=10, poll=False)
    game.open()
    assert game.engine.tracker.current is None


@pytest.mark.parametrize("jump", JUMPS, ids=IDS)
def test_app_that_closes_as_soon_as_it_reopens_ends_the_map_in_its_own_hour(game, jump):
    game.play(game.read(10), PIT, 4, jump, 1, HOME, game.read(14))
    game.crash()
    game.wait(minutes=1)
    game.open()
    game.close()  # before the loop reads the log
    assert game.maps()[0][2] <= 7


@pytest.mark.parametrize("jump", JUMPS, ids=IDS)
def test_hour_of_a_read_after_the_jump_does_not_stretch_the_map_that_is_closed_at_the_opening(game, jump):
    game.play(game.read(10), PIT, 4, jump, 1, HOME, game.read(14))
    game.engine.quality.add_read(game.wall, "volta", game.engine.session_id, {"chaos": Stack(14, 1.0)})
    game.crash()
    game.wait(minutes=engine_quality.OPEN_RUN_KEPT.total_seconds() / 60 + 30, poll=False)
    game.open()
    (_, _, window, _, _, _, _), = game.maps()
    assert game.engine.tracker.current is None and window == 5  # 4 + 1 inside the map


@pytest.mark.parametrize("ended", ["close", "crash"])
@pytest.mark.parametrize("jump", JUMPS, ids=IDS)
def test_another_map_after_reopening_starts_in_the_new_hour_and_forgets_the_jump(game, jump, ended):
    game.play(game.read(10), PIT, 4, jump, 1, HOME, game.read(14))
    getattr(game, ended)()
    game.wait(minutes=1)
    game.open()
    assert json.loads(game.setting())[1:] == [7, jump.total_seconds()]
    game.play(game.read(14))
    before = game.wall
    game.play(CRYPT, 3, HOME, game.read(17), 1)
    assert game.setting() is None and not game.tail.times.shift and not game.engine.tracker.clock_shift
    assert game.engine.tracker.runs[-1].started_at == before
    game.close()
    first, second = game.maps()
    assert (first[0], second[0]) == (7, 8) and second[1:] == (3, 4, 3, 0, 1, 0.5) and first[2] <= 8


def test_entry_in_another_map_with_the_app_closed_does_not_reopen_the_first(game):
    game.play(game.read(10), PIT, 4, timedelta(hours=3), 1, HOME, game.read(14))
    game.close()
    game.wait(minutes=1)
    game.go(CRYPT, poll=False)
    game.wait(minutes=1)
    game.go(HOME, poll=False)
    game.open()
    game.play(game.read(14), PIT, 1, HOME, game.read(15))
    assert [row[0] for row in game.maps()] == [7, 7]  # the instance changed owners: it is a different map with its own cost


def test_map_left_too_long_ago_is_another_map_even_with_the_jump(game):
    game.play(game.read(10), PIT, 4, timedelta(hours=3), 1, HOME, game.read(14))
    game.close()
    game.wait(minutes=engine_quality.OPEN_RUN_KEPT.total_seconds() / 60 + 5, poll=False)
    game.open()
    game.play(game.read(14), PIT, 1, HOME, game.read(15))
    assert len(game.maps()) == 2 and game.setting() is None


# What is saved
def test_map_without_a_jump_writes_nothing(game):
    game.play(game.read(10), PIT, 4, HOME, game.read(14), 1)
    assert game.setting() is None
    game.close()
    game.open()
    assert game.setting() is None and not game.tail.times.shift


def test_next_map_of_the_same_opening_cleans_what_the_jump_wrote_and_it_is_written_once(game):
    real, written = game.engine.store.set_setting, []
    game.engine.store.set_setting = lambda key, value: (written.append(value) if key == SHIFT_SETTING else None, real(key, value))
    game.play(game.read(10), PIT, 2, timedelta(hours=3), 2, HOME, game.read(14), 1, game.read(15))
    assert json.loads(game.setting())[1:] == [7, 10800.0] and len(written) == 1
    game.play(CRYPT, 1, HOME)
    assert game.setting() is None and written[1:] == [None]


def test_jump_below_the_limit_writes_nothing(game):
    game.play(game.read(10), PIT, 2, JUMP - timedelta(seconds=1), 1, HOME)
    assert game.setting() is None


@pytest.mark.parametrize("value", ["", "x", "null", "[]", "[1]", "{}", '["a", 7, "x"]', '["a", 7, 1e400]', '["a", 7, NaN]',
                                   '["2020-01-01T00:00:00+00:00", 7, 7200]'])
def test_value_that_is_not_of_this_map_is_ignored_and_cleaned(game, value):
    game.play(game.read(10), PIT, 4, HOME, game.read(14))
    game.close()
    db = sqlite3.connect(game.folder / "truediv.db")
    db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (SHIFT_SETTING, value))
    db.commit()
    db.close()
    game.open()
    assert not game.tail.times.shift and game.engine.tracker.clock_shift == timedelta(0)
    game.play(game.read(14), PIT, 1, HOME, game.read(15))
    game.close()
    assert [(row[0], row[5], row[6]) for row in game.maps()] == [(7, 2, 0.5)]
    game.open()
    assert game.setting() is None


def test_database_that_is_locked_at_the_jump_gets_it_later(game):
    real, locked = game.engine.store.set_setting, [True]

    def setting(key, value):
        if key == SHIFT_SETTING and locked[0]:
            raise sqlite3.OperationalError("database is locked")
        return real(key, value)

    game.play(game.read(10), PIT, 4)
    game.engine.store.set_setting = setting
    game.play(timedelta(hours=3), 1, HOME)
    assert game.setting() is None and game.engine._write_failed and game.engine._unsaved
    locked[0] = False
    game.engine._db_quiet_until = 0.0
    game.engine._next_write = 0.0
    game.engine._retry_writes()
    assert json.loads(game.setting())[1:] == [7, 10800.0] and not game.engine._unsaved


def test_trouble_that_is_not_a_lock_does_not_stop_the_maps_from_being_saved(game):
    def setting(key, value):
        raise sqlite3.DatabaseError("database disk image is malformed")

    game.play(game.read(10), PIT, 4)
    game.engine.store.set_setting = setting
    game.play(timedelta(hours=3), 1, HOME, game.read(14))
    assert game.maps()[0][3] == 4 and not game.engine._unsaved


# The components
def test_hour_of_the_history_follows_the_map_and_comes_back_with_the_new_one():
    wall = datetime(2026, 11, 28, 20, 0).astimezone()
    clock = LogClock(lambda: wall, lambda: 0.0)
    clock.history(wall)
    clock.resume(timedelta(hours=3))
    assert clock.now() == wall - timedelta(hours=3) and clock._floor == wall - timedelta(hours=3)
    assert clock.release() == timedelta(hours=3) and clock._floor == wall and clock.now() == wall
    assert clock.release() == timedelta(0) and clock._floor == wall


@pytest.mark.parametrize(("shift", "times", "last", "now", "kept"), [
    (60, [1, 70, 75], 80, 20, [-59, 10, 15]),  # clock moved forward: earlier entries move further back
    (-60, [100, 45, 50], 55, 120, [105, 110]),  # clock moved back: the earlier entry (timestamp greater than the next line's) drops out
    (-60, [52, 45, 50], 55, 200, [105, 110]),  # the earlier entry falls among the later ones: the log order tells them apart
    (-60, [100, 101], 45, 200, []), (-60, [100], None, 200, [160]),
    (-60, [100], 100, 120, []), (-60, [100, 59, 60], 60, 120, [119, 120])])  # would fall in the future: it predates the jump
def test_entries_of_the_history_are_put_in_the_timeline_of_the_map(shift, times, last, now, kept):
    start = datetime(2026, 11, 28, 20, 0).astimezone()
    watcher = AreaWatcher()
    watcher.entries.extend((start + timedelta(minutes=minute), "MapPit", 7) for minute in times)
    watcher.last_at = None if last is None else start + timedelta(minutes=last)
    found = watcher.entries_in(timedelta(minutes=shift), start + timedelta(minutes=now))
    assert [(at - start).total_seconds() / 60 for at, _, _ in found] == kept
