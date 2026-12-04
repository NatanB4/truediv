"""Close when saving fails: the sentence says how many maps are actually missing and does not appear if none are."""

from datetime import timedelta
from types import SimpleNamespace

import pytest

from test_db_locked import ARRIVAL, Lock, capture_ready, errors, unknown_frame, watched
from test_engine_capture import HIDEOUT, T0
from test_late_read import open_engine
from truediv.engine_late import LateRead
from truediv.messages import MESSAGES
from truediv.engine_screen import DB_RETRY_SECONDS
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.runs import Stack


QUIT_UNSAVED = MESSAGES["engine.error.quit_unsaved"]

BASE = {"chaos": Stack(10, 0.1)}
LOCKS = pytest.mark.parametrize("kind", ["EXCLUSIVE", "IMMEDIATE", "READER"])


class Game:
    def __init__(self, folder):
        self.folder, self.minute, self.lock = folder, 0, None
        self.open()

    def open(self):
        self.engine = watched(open_engine(self.folder))

    def area(self, area, seed):
        at = T0 + timedelta(minutes=self.minute)
        self.minute += 5
        self.engine.tail.events = [AreaGenerated(at, area, seed), AreaLoaded(at, area, seed)]
        self.engine._feed_log()

    def map(self, seed):
        self.area("MapPit", seed)

    def hideout(self):
        self.area(HIDEOUT, 1)

    def locked(self, kind="EXCLUSIVE"):
        self.lock = Lock(self.folder, kind)

    def quit(self):
        """Close the engine and return how many maps the sentence says are missing (None if silent), and how many really
        are: those whose rows would change if saved now, and those with their return waiting for the database."""
        engine = self.engine
        engine.sent.clear()
        engine.commands.put({"cmd": "quit"})
        assert engine._handle_commands() is True
        if self.lock is not None:
            self.lock.release()
        engine.store.db.rollback()
        before = engine.store.db.execute("SELECT * FROM runs").fetchall()
        runs = {(run.started_at, run.seed): run for run, _ in engine._unsaved.values()}
        runs.update({(run.started_at, run.seed): run for run in engine.tracker.runs})
        returns = {(late.back.run.started_at, late.back.run.seed) for late in engine._late_reads if late.back is not None}
        missing = len(returns)
        for key, run in runs.items():
            if key not in returns:
                engine.store.save(run)
                after = engine.store.db.execute("SELECT * FROM runs").fetchall()
                missing += after != before
                before = after
        said = [text for text in errors(engine) if text.startswith(QUIT_UNSAVED.split("{")[0])]
        engine.store.close()
        assert len(said) <= 1
        return next((n for n in range(9) if said == [QUIT_UNSAVED.format(maps=n)]), None), missing

    def logged(self):
        path = self.folder / "truediv.log"
        return [line for line in path.read_text(encoding="utf-8").splitlines() if "sem gravar no banco" in line]


@pytest.fixture
def game(tmp_path):
    return Game(tmp_path)


def reopened(game, turn=True):
    """The app closed and reopened, with both maps read from the database. With `turn`, the loop ran once."""
    game.engine.commands.put({"cmd": "quit"})
    assert game.engine._handle_commands() is True
    game.engine.store.close()
    game.open()
    assert len(game.engine.tracker.runs) == 2 and game.engine.tracker.current is None
    if turn:
        game.engine._feed_log()


@LOCKS
def test_map_already_saved_is_not_counted_with_the_one_that_is_missing(game, kind):
    game.map(1)
    game.map(2)
    game.locked(kind)
    assert game.quit() == (1, 1)
    assert "1 mapa(s)" in game.logged()[-1]


@LOCKS
def test_maps_that_changed_during_the_lock_are_all_counted(game, kind):
    game.map(1)
    game.locked(kind)
    game.map(2)
    game.map(3)
    assert game.quit() == (3, 3)


@LOCKS
def test_session_with_every_map_saved_says_nothing(game, kind):
    game.map(1)
    game.map(2)
    reopened(game)
    game.locked(kind)
    assert game.quit() == (None, 0) and game.logged() == []


@LOCKS
def test_session_with_every_map_saved_says_nothing_before_the_first_turn_of_the_loop(game, kind):
    game.map(1)
    game.map(2)
    reopened(game, turn=False)
    game.locked(kind)
    assert game.quit() == (None, 0)


@LOCKS
def test_area_event_that_changes_no_map_is_not_a_map_to_save(game, kind):
    game.map(1)
    game.map(2)
    reopened(game)
    game.locked(kind)
    game.hideout()
    game.engine._retry_writes()
    assert len(game.engine._unsaved) == 2  # `_persist` queues the last two, changed or unchanged
    assert game.quit() == (None, 0)


@LOCKS
def test_only_a_passive_read_waiting_is_not_zero_maps(game, kind):
    game.hideout()
    game.locked(kind)
    frame, result = unknown_frame()
    assert isinstance(game.engine._record_read(frame, result, BASE, "passiva", T0), LateRead)
    assert game.quit() == (None, 0)
    assert "0 mapa(s) e 1 leitura(s)" in game.logged()[-1]


@pytest.mark.parametrize("chaos", [10, 14], ids=["nothing_gained", "gained"])
def test_map_whose_return_waits_for_the_database_is_counted_once(game, monkeypatch, chaos):
    game.engine.tracker.snapshot(BASE, T0)
    game.map(240446755)
    game.hideout()
    capture_ready(game.engine, monkeypatch, chaos)
    game.locked()
    game.engine._capture_return(ARRIVAL, SimpleNamespace())
    late, = [late for late in game.engine._late_reads if late.back is not None]
    assert late.back.run is game.engine.tracker.runs[-1]
    waiting, game.engine._unsaved = game.engine._unsaved, {}
    assert game.engine._missing_maps() == 1  # the zero-gain return leaves the map identical to the saved one, but is still pending
    game.engine._unsaved = waiting
    assert game.quit() == (1, 1)


def test_map_saved_by_another_command_is_not_counted(game):
    """Manually corrected cost and loot are saved through another path."""
    game.map(1)
    game.map(2)
    run = game.engine.tracker.runs[0]
    run.deaths = 4
    game.engine.store.save(run, game.engine.session_id)
    game.engine.tracker.version += 1
    game.engine._feed_log()
    game.locked()
    game.hideout()
    assert game.quit() == (1, 1)


@LOCKS
def test_session_changed_during_the_lock_counts_only_the_open_map(game, kind):
    game.map(1)
    game.map(2)
    game.engine._feed_log()
    game.locked(kind)
    game.engine.tracker.close_session(T0 + timedelta(hours=1))
    game.engine._persist()
    game.engine.tracker = game.engine._fresh_tracker()
    assert game.quit() == (1, 1)


def test_map_that_never_saves_is_the_only_one_counted(game):
    game.map(1)
    game.map(2)
    game.engine.tracker.runs[0].deaths = 2**70  # SQLite does not store it
    game.engine._persist()
    game.engine.commands.put({"cmd": "quit"})
    assert game.engine._handle_commands() is True
    assert errors(game.engine)[-1] == QUIT_UNSAVED.format(maps=1)
    game.engine.store.close()


def test_lock_that_ended_before_the_quit_leaves_nothing_to_say(game):
    game.map(1)
    game.locked()
    game.map(2)
    game.lock.release()
    game.lock = None
    game.engine.now += DB_RETRY_SECONDS + 1
    game.engine._retry_writes()
    assert game.quit() == (None, 0) and game.logged() == []


@LOCKS
@pytest.mark.parametrize("busy", [False, True], ids=["seen", "unseen"])
def test_return_saved_before_the_capture_is_not_counted_again(game, kind, busy):
    """Return saved before capture: only the map left open has anything to save."""
    game.map(1)
    at = T0 + timedelta(minutes=30)
    game.engine.tail.events = [AreaGenerated(at, "MapPit", 2), AreaLoaded(at, "MapPit", 2),
                               AreaGenerated(at + timedelta(minutes=5), HIDEOUT, 1),
                               AreaLoaded(at + timedelta(minutes=5), HIDEOUT, 1)]
    game.engine._feed_log(save=False)
    game.locked(kind)
    if busy:
        game.engine._persist()
    assert game.quit() == (1, 1)
