"""Engine QA M2: an absurd Client.txt timestamp or a clock jump must not corrupt map time or Div/h."""

from datetime import datetime, timedelta
import logging

import pytest

from test_late_read import open_engine
from truediv.coverage import stored_figures, totals
from truediv.log_clock import FUTURE, JUMP, LATE
from truediv.log_watcher import MAX_LOADING_SECONDS, AreaGenerated, AreaLoaded, ClientTail
from truediv.runs import Stack

START = datetime(2026, 11, 28, 20, 0, 0).astimezone()
PIT = ("MapPit", 7, "Pit")
CRYPT = ("MapCrypt", 8, "Crypt")
HOME = ("HideoutRemidusMonastery_", 1, "Saints End Monastery Hideout")


class World:
    """Windows clock, monotonic clock, and a Client.txt in which the game writes Windows time."""

    def __init__(self, tmp_path, *history, live=False):
        self.wall, self.mono = START, 1000.0
        self.path = tmp_path / "Client.txt"
        self.path.write_text("".join(history), encoding="utf-8")
        self.tail = ClientTail(self.path, clock=lambda: self.wall, mono=lambda: self.mono, live=live)

    def wait(self, *, seconds=0.0, minutes=0.0, poll=True):
        """Time passes. With `poll`, the engine continues reading the log every 10 s."""
        left = seconds + 60 * minutes
        while left > 0:
            step = min(left, 10.0) if poll else left
            self.wall += timedelta(seconds=step)
            self.mono += step
            left -= step
            if poll:
                self.tail.poll()

    def jump(self, **delta):
        """Only the Windows clock changes (internet sync, daylight saving, motherboard battery)."""
        self.wall += timedelta(**delta)

    def line(self, text, at=None):
        return f"{at or self.wall:%Y/%m/%d %H:%M:%S} 123 2caa22f9 [DEBUG Client 34116] {text}\n"

    def area(self, place, at=None, level=79, loading="2.5"):
        area, seed, scene = place
        return (self.line(f'Generating level {level} area "{area}" with seed {seed}', at)
                + self.line(f"[SCENE] Set Source [{scene}]", at)
                + self.line(f"[LOADING SCREEN] ({scene}) Duration = {loading} seconds", at))

    def go(self, place, at=None, poll=True, **options):
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(self.area(place, at, **options))
        if poll:
            self.tail.poll()


def _engine(tmp_path):
    (tmp_path / "data").mkdir()
    return open_engine(tmp_path / "data")


@pytest.fixture
def game(tmp_path):
    """The real engine on a temporary database reading simulated Client.txt, already caught up with history."""
    world = World(tmp_path, f"{START - timedelta(hours=2):%Y/%m/%d %H:%M:%S} 123 2caa22f9 [DEBUG Client 34116] Olá\n", live=True)
    engine = _engine(tmp_path)
    world.engine = engine
    engine.tail = world.tail
    engine.health.tail = world.tail
    real_poll = world.tail.poll

    def poll(**options):
        arrival = real_poll(**options)
        engine._feed_log()
        return arrival

    world.tail.poll = poll
    yield world
    engine.store.close()


def read_loot(world, quantity):
    world.engine.tracker.snapshot({"chaos": Stack(quantity, 1.0)}, world.wall)
    world.engine._persist()


def rows(world):
    return world.engine.store.db.execute(
        "SELECT area, started_at, ended_at, map_seconds, hideout_seconds FROM runs ORDER BY rowid").fetchall()


def minutes(seconds):
    return pytest.approx(60 * seconds, abs=3)


def test_absurd_hours_of_the_report_do_not_become_years_of_map(game):
    """Scenario a02: entry in 2020, correct return, and a map in 2099."""
    game.go(HOME)
    read_loot(game, 10)
    game.wait(minutes=5)
    game.go(PIT, at=datetime(2020, 1, 1))
    game.wait(minutes=10)
    game.go(HOME)
    read_loot(game, 14)
    game.wait(minutes=2)
    game.go(CRYPT, at=datetime(2099, 1, 1))
    game.wait(minutes=4)
    game.go(HOME)
    read_loot(game, 15)
    game.engine.tracker.close_session(game.wall)
    game.engine._persist()
    (_, pit_in, pit_out, pit_seconds, _), (_, crypt_in, crypt_out, crypt_seconds, _) = rows(game)
    assert pit_seconds == minutes(10) and crypt_seconds == minutes(4)  # previously: 218,017,427 s (6.9 years)
    assert datetime.fromisoformat(pit_in) == START + timedelta(minutes=5)
    assert datetime.fromisoformat(pit_out) == datetime.fromisoformat(crypt_in) == START + timedelta(minutes=17)
    assert datetime.fromisoformat(crypt_out) == START + timedelta(minutes=21)
    found = totals(stored_figures(game.engine.store.db)[game.engine.session_id])
    assert found["rate_map"] == pytest.approx(5 / (14 / 60), rel=0.02)  # previously: 0.00015 div/h forever
    assert game.tail.times.fixed > 0 and game.engine.health.payload()["log"]["times_fixed"] == game.tail.times.fixed


@pytest.mark.parametrize("jump", [{"days": 366}, {"hours": -3}, {"hours": 1}, {"minutes": 2}, {"seconds": -40}])
def test_clock_that_jumps_in_the_middle_of_a_map_does_not_change_its_time(game, jump):
    game.go(HOME)
    read_loot(game, 10)
    game.go(PIT)
    game.wait(minutes=6)
    game.jump(**jump)
    game.wait(minutes=4)
    stats = game.engine.tracker.session_stats(game.wall)  # live, with the clock already different
    assert stats["map_seconds"] == minutes(10) and stats["session_seconds"] == minutes(10)
    game.go(HOME)
    read_loot(game, 20)
    game.wait(minutes=2)
    assert game.engine.tracker.hideout_stretch(game.wall) == minutes(2)
    game.go(CRYPT)  # the new map starts at the new time; the previous one closes on the timeline it started on
    crypt_at = game.wall
    game.wait(minutes=3)
    game.go(HOME)
    game.engine.tracker.close_session(game.wall)
    game.engine._persist()
    (_, pit_in, pit_out, pit_seconds, pit_hideout), (_, crypt_in, crypt_out, crypt_seconds, _) = rows(game)
    assert pit_seconds == minutes(10) and pit_hideout == minutes(2) and crypt_seconds == minutes(3)
    assert datetime.fromisoformat(pit_out) - datetime.fromisoformat(pit_in) == timedelta(minutes=12)
    assert datetime.fromisoformat(crypt_in) == crypt_at.replace(microsecond=0)
    assert datetime.fromisoformat(crypt_out) - datetime.fromisoformat(crypt_in) == timedelta(minutes=3)
    assert game.tail.times.jumps == 1 and game.tail.times.shift == timedelta(0)


def test_session_closed_after_a_jump_keeps_the_window_of_the_open_map(game):
    game.go(HOME)
    game.go(PIT)
    game.wait(minutes=5)
    game.jump(days=-400)
    game.wait(minutes=5)
    game.engine.commands.put({"cmd": "quit"})
    game.engine.tracker.close_session(game.wall)
    game.engine._persist()
    _, started, ended, seconds, _ = rows(game)[0]
    assert seconds == minutes(10)
    assert datetime.fromisoformat(ended) - datetime.fromisoformat(started) == timedelta(minutes=10)


def test_jump_with_no_map_open_only_changes_the_hour_from_then_on(game):
    game.go(HOME)
    game.jump(hours=-2)
    game.tail.poll()
    assert game.tail.times.shift == timedelta(0)  # with no map open, the new time applies immediately
    game.jump(days=3)
    game.go(PIT)  # clock jump and entry in the same log read
    assert game.engine.tracker.current.started_at == game.wall.replace(microsecond=0)
    game.wait(minutes=1)
    assert game.engine.tracker.map_seconds_now(game.wall) == minutes(1)


def test_next_map_and_what_follows_it_in_the_same_read_are_in_the_new_hour(game):
    game.go(HOME)
    game.go(PIT)
    game.wait(minutes=5)
    game.jump(hours=5)
    game.wait(seconds=30)
    game.go(CRYPT, poll=False)
    game.go(HOME)  # entry and return read together
    pit, crypt = game.engine.tracker.runs
    assert pit.ended_at - pit.started_at == timedelta(minutes=5, seconds=30)
    assert crypt.started_at == game.wall.replace(microsecond=0)
    game.engine.tracker.close_session(game.wall)
    assert crypt.ended_at - crypt.started_at == timedelta(0)


def test_line_written_before_the_jump_and_read_after_it_has_the_right_time(game):
    game.go(HOME)
    game.go(PIT)
    game.wait(minutes=5)
    game.go(HOME, poll=False)  # the game wrote using the old time...
    game.jump(hours=2)  # ...and the clock changed before the engine read it
    game.tail.poll()
    assert game.engine.tracker.runs[0].map_seconds == minutes(5)


def test_first_line_ever_with_an_absurd_hour_keeps_the_elapsed_map_time(tmp_path):
    world = World(tmp_path, live=True)  # newly created Client.txt: no history to compare
    engine = _engine(tmp_path)
    engine.tail = world.tail
    world.go(HOME, at=datetime(2020, 1, 1))
    world.go(PIT, at=datetime(2020, 1, 1))
    engine._feed_log()
    world.wait(minutes=10)
    world.go(HOME)
    engine._feed_log()
    assert engine.tracker.runs[0].map_seconds == minutes(10)
    world.wait(minutes=1)
    world.go(CRYPT)
    engine._feed_log()
    pit, crypt = engine.tracker.runs
    assert pit.ended_at - pit.started_at == timedelta(minutes=11) and crypt.started_at == world.wall
    engine.store.close()


def test_out_of_range_first_map_is_current_in_the_overlay_and_every_recent_history(tmp_path, monkeypatch):
    world = World(tmp_path)
    monkeypatch.setattr("truediv.engine.ClientTail",
                        lambda path, **options: ClientTail(path, lambda: world.wall, lambda: world.mono, **options))
    engine = _engine(tmp_path)
    world.path, world.tail = engine.tail.path, engine.tail
    emitted = []
    engine.emit = emitted.append

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return world.wall.astimezone(tz)

    monkeypatch.setattr("truediv.engine_commands.datetime", Clock)
    try:
        world.go(PIT, at=START - timedelta(days=400))
        engine._feed_log()
        world.wait(minutes=5)
        world.go(HOME, at=START + timedelta(days=30))
        engine._feed_log()
        engine._persist()
        engine.publish(force=True)
        current = next(reply["current"] for reply in reversed(emitted) if reply["type"] == "state")
        for period in ("today", "week", "month", "all"):
            engine.commands.put({"cmd": "history", "session": "all", "range": period})
            engine._handle_commands()
            history = next(reply for reply in reversed(emitted) if reply["type"] == "history")
            run, = history["runs"]
            assert run["started_at"] == current["started_at"] == START.isoformat()
    finally:
        engine.store.close()


@pytest.mark.parametrize("history", [True, False])
@pytest.mark.parametrize("hour", [datetime(2020, 1, 1), datetime(2099, 1, 1)])
def test_first_live_line_with_an_absurd_hour_is_the_hour_of_the_engine(tmp_path, history, hour):
    """The live window also applies to the first append to an empty file."""
    world = World(tmp_path)
    world.path.write_text(world.area(HOME, at=START - timedelta(hours=1)) if history else "", encoding="utf-8")
    world.tail = ClientTail(world.path, clock=lambda: world.wall, mono=lambda: world.mono, live=True)
    world.wait(minutes=3)
    world.go(PIT, at=hour)
    assert {event.at for event in world.tail.drain()} == {world.wall} and world.tail.times.fixed == 2


def test_stale_hour_after_the_last_line_is_not_accepted_in_a_log_that_is_live(game):
    game.go(HOME)
    game.wait(minutes=30)
    game.go(PIT, at=game.wall - timedelta(minutes=10))  # after the last line, and still old
    assert game.engine.tracker.current.started_at == game.wall


def test_recreated_log_keeps_the_hours_that_come_after_the_last_line(game):
    game.go(HOME)
    game.go(PIT)
    game.wait(minutes=10)
    game.path.write_text(game.area(HOME, at=game.wall - timedelta(minutes=5)), encoding="utf-8")
    game.tail.poll()
    assert game.engine.tracker.runs[0].map_seconds == minutes(5)  # reread from the start: accept the line from 5 min ago


def test_line_a_little_older_than_the_last_one_does_not_take_the_time_back(game):
    game.go(HOME)
    game.wait(minutes=5)
    game.go(PIT)
    game.go(HOME, at=game.wall - timedelta(seconds=40))  # within tolerance but before entry
    assert game.engine.tracker.since == game.wall and game.tail.times.fixed == 0


def test_limits_are_the_ones_agreed():
    assert (JUMP, LATE, FUTURE) == (timedelta(seconds=20), timedelta(minutes=2), timedelta(minutes=2))


def test_repeated_hour_of_the_end_of_daylight_saving_does_not_lose_the_map(game):
    """At the end of daylight saving, local time repeats. The second pass reads as an hour earlier."""
    game.go(HOME)
    game.go(PIT)
    game.wait(minutes=10)
    game.go(HOME, at=game.wall - timedelta(hours=1))
    assert game.engine.tracker.runs[0].map_seconds == minutes(10)


def test_line_of_before_the_computer_slept_keeps_its_hour(game):
    game.go(HOME)
    game.go(PIT)
    game.wait(minutes=3)
    game.go(HOME, poll=False)
    left = game.wall
    game.wait(minutes=480, poll=False)  # the PC goes to sleep before the engine reads the line
    game.tail.poll()
    assert game.engine.tracker.runs[0].map_seconds == minutes(3)
    assert game.engine.tracker.since == left and game.tail.times.fixed == 0


def test_lines_read_late_because_the_log_was_blocked_keep_their_hour(game, monkeypatch):
    game.go(HOME)
    game.go(PIT)
    real = type(game.path).open

    def denied(self, *args, **kwargs):
        if self == game.path and args and args[0] == "rb":
            raise PermissionError("bloqueado pelo antivírus")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(type(game.path), "open", denied)
    game.wait(minutes=2)
    game.go(HOME, poll=False)
    game.wait(minutes=10)
    monkeypatch.setattr(type(game.path), "open", real)
    game.tail.poll()
    assert game.engine.tracker.runs[0].map_seconds == minutes(2) and game.tail.times.fixed == 0


def test_recreated_log_read_from_the_start_never_takes_the_time_back(game):
    game.go(HOME)
    game.go(PIT)
    game.wait(minutes=10)
    old = game.area(CRYPT, at=datetime(2026, 11, 1, 10)) + game.area(HOME, at=datetime(2026, 11, 1, 10, 30))
    game.path.write_text(old, encoding="utf-8")  # the game recreated the file, smaller, with old lines
    game.tail.poll()
    pit, crypt = game.engine.tracker.runs
    assert pit.ended_at >= pit.started_at and pit.map_seconds == minutes(10)
    assert timedelta(0) <= crypt.started_at - pit.started_at <= timedelta(minutes=11)


def test_small_corrections_of_the_clock_are_not_a_jump(game):
    game.go(HOME)
    game.go(PIT)
    for _ in range(6):
        game.jump(seconds=JUMP.total_seconds() - 2)
        game.wait(minutes=1)
        game.jump(seconds=-(JUMP.total_seconds() - 2))
        game.wait(minutes=1)
    assert game.tail.times.jumps == 0 and game.tail.times.shift == timedelta(0)
    assert game.engine.tracker.map_seconds_now(game.wall) == minutes(12)


@pytest.mark.parametrize(("error", "fixed"), [(-(LATE - timedelta(seconds=5)), 0), (FUTURE - timedelta(seconds=5), 0),
                                              (-(LATE + timedelta(seconds=30)), 2), (FUTURE + timedelta(seconds=30), 2)])
def test_tolerance_around_the_clock_of_the_engine(game, error, fixed):
    game.go(HOME)
    game.wait(minutes=30)
    before = game.tail.times.fixed
    game.go(PIT, at=game.wall + error)
    assert game.tail.times.fixed - before == fixed  # generation and loading: two lines with events


def test_dates_of_a_log_that_is_not_live_are_left_alone(tmp_path):
    """Log from another day (tests, a copy): use its timestamp without correction."""
    world = World(tmp_path)
    world.go(HOME, at=datetime(2025, 3, 1, 10, 0))
    world.go(PIT, at=datetime(2025, 3, 1, 10, 5))
    world.go(HOME, at=datetime(2025, 3, 1, 10, 25))
    times = [event.at for event in world.tail.drain() if isinstance(event, AreaLoaded)]
    assert [f"{at:%Y-%m-%d %H:%M}" for at in times] == ["2025-03-01 10:00", "2025-03-01 10:05", "2025-03-01 10:25"]
    assert world.tail.times.fixed == 0


def test_dates_from_a_recreated_log_are_left_alone(tmp_path):
    """A replaced file can replay historical lines without stamping them with the current time."""
    world = World(tmp_path)
    world.go(HOME, at=datetime(2025, 3, 1, 9, 0), poll=False)
    world.tail = ClientTail(world.path, clock=lambda: world.wall, mono=lambda: world.mono)
    world.path.write_text(
        world.area(HOME, at=datetime(2025, 3, 1, 10, 0))
        + world.area(PIT, at=datetime(2025, 3, 1, 10, 5))
        + world.area(HOME, at=datetime(2025, 3, 1, 10, 25)),
        encoding="utf-8",
    )
    world.tail.poll()
    times = [event.at for event in world.tail.drain() if isinstance(event, AreaLoaded)]
    assert [f"{at:%Y-%m-%d %H:%M}" for at in times] == ["2025-03-01 10:00", "2025-03-01 10:05", "2025-03-01 10:25"]
    assert world.tail.times.fixed == 0


def test_absurd_hours_are_logged_once_and_then_counted(game, caplog):
    game.go(HOME)
    with caplog.at_level(logging.WARNING, logger="truediv.log_clock"):
        for _ in range(60):
            game.go(PIT, at=datetime(2099, 1, 1))
    lines = [r.getMessage() for r in caplog.records if r.name == "truediv.log_clock"]
    assert len(lines) == 2 and "2099" in lines[0] and "100 até agora" in lines[1]


@pytest.mark.parametrize("loading", ["999999999", "9" * 400, f"{MAX_LOADING_SECONDS + 1}"])
def test_absurd_loading_time_is_left_unmeasured(game, loading):
    game.go(HOME)
    game.go(PIT)
    game.go(HOME, loading=loading)
    assert game.engine.tracker.runs[0].loading_seconds == 0.0
    game.engine._persist()
    assert rows(game)  # previously, `inf` went into the database


def test_seed_that_does_not_fit_the_database_is_a_broken_line(game):
    game.go(HOME)
    game.go(("MapPit", 2**70, "Pit"))
    game.go(PIT)
    assert [run.seed for run in game.engine.tracker.runs] == [7]  # previously, the map stopped other maps from being saved
    game.engine._persist()
    assert len(rows(game)) == 1


def test_history_read_on_opening_makes_no_events_and_does_not_count_as_absurd(tmp_path):
    world = World(tmp_path)
    old = world.area(HOME, at=datetime(2019, 1, 1)) + world.area(PIT, at=datetime(2019, 1, 1, 1))
    world.path.write_text(old, encoding="utf-8")
    tail = ClientTail(world.path, clock=lambda: world.wall, mono=lambda: world.mono)
    assert tail.drain() == [] and tail.times.fixed == 0 and tail.watcher.area == ("MapPit", 7)
    world.tail = tail
    world.go(HOME)
    assert [type(event) for event in tail.drain()] == [AreaGenerated, AreaLoaded]
