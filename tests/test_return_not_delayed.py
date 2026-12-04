"""A locked database does not delay return capture, and a capture delayed anyway never becomes firm loot.

The real loop (`Engine.run`) uses a test-controlled clock. Each lock wait costs 1 s (the `busy_timeout`).
The player reaches the Hideout, opens the inventory, and takes items from the stash while the engine would have stalled.
"""

import sqlite3
from threading import Event, current_thread
from types import SimpleNamespace

import numpy as np
import pytest

from test_late_read import IN_HIDEOUT, IN_MAP, PREFIX, open_engine
from truediv import capture as capture_module, db_backup, engine as engine_module, engine_capture, engine_focus, engine_proof
from truediv.contracts import SnapshotResult
from truediv.engine_loop import BACKUP_WAITS
from truediv.engine_proof import DB_LATE
from truediv.engine_screen import DB_BUSY_MS
from truediv.read_quality import Assessment, Quality
from truediv.runs import Stack

BAG, TAKEN = {"chaos": Stack(14, 0.1)}, {"chaos": Stack(14, 0.1), "divine": Stack(20, 1.0)}
WIDTH, HEIGHT = 630, 262


def grid(opened, taken=False):
    frame = np.full((HEIGHT, WIDTH, 3), 30, np.uint8)
    if opened:
        frame[:] = 40
        for col in range(1, 12):
            frame[:, round(col * WIDTH / 12)] = 150
        for row in range(1, 5):
            frame[round(row * HEIGHT / 5), :] = 150
        if taken:
            frame[120:146, 220:246] = 100
    return frame


class World:
    """The engine, game screen, and other program, on one clock."""

    def __init__(self, tmp_path, monkeypatch):
        self.now, self.start = 1000.0, None
        self.focus = True
        self.screen = lambda t: (False, False)  # (inventory open, stash items in inventory) at `t` s after return
        self.engine = engine = open_engine(tmp_path, *IN_HIDEOUT)
        engine.store.db.execute("PRAGMA busy_timeout = 0")
        engine.mono = lambda: self.now
        engine.out = tmp_path / "live"
        engine._backup_job.next_check = float("inf")
        engine._read_grid = lambda frame: (SnapshotResult(), TAKEN if frame[130, 230, 0] > 70 else BAG, 1.0)
        engine._assess = lambda frame, result: Assessment(Quality.COMPLETE)
        engine._prune_captures = lambda: None
        self.sent = []
        engine.emit = self.sent.append
        monkeypatch.setattr(engine_capture, "save_capture", lambda *args, **kwargs: None)
        fake = SimpleNamespace(monotonic=lambda: self.now, perf_counter=lambda: self.now, sleep=self.sleep)
        for module in (engine_module, engine_capture, engine_focus, engine_proof):
            if hasattr(module, "time"):
                monkeypatch.setattr(module, "time", fake)
        real = capture_module.capture_grid
        monkeypatch.setattr(engine_capture, "capture_grid", lambda desktop, arrival, alive, ours=False: real(
            desktop, arrival, alive, ours, clock=lambda: self.now, sleep=self.sleep))
        self.other = sqlite3.connect(tmp_path / "truediv.db", isolation_level=None, timeout=0, check_same_thread=False)
        self.waits, self.steps, self.seconds, self.timeout = [], [], 0.0, DB_BUSY_MS
        self.slow()

    def slow(self):
        """Each query hitting the lock costs the requested `busy_timeout` (1 s) on the test clock."""
        world, db = self, self.engine.store.db

        class Waiting:
            def __getattr__(self, name):
                value = getattr(db, name)
                if name not in ("execute", "executemany", "commit"):
                    return value

                def call(*args):
                    if args and str(args[0]).startswith("PRAGMA busy_timeout"):
                        world.timeout = int(args[0].partition("=")[2] or world.timeout)
                        return db.execute(f"SELECT {world.timeout}")
                    try:
                        return value(*args)
                    except sqlite3.OperationalError as error:
                        if "locked" in str(error) and world.timeout:
                            world.waits.append(round(world.now - (world.start or world.now), 2))
                            world.now += world.timeout / 1000
                        raise
                return call

            def __enter__(self):
                return db.__enter__()

            def __exit__(self, *args):
                return db.__exit__(*args)

        proxy = Waiting()
        for owner in (self.engine.store, self.engine.quality, self.engine.notices):
            owner.db = proxy

    # The screen
    def focused_window(self, pid):
        return 1 if self.focus else None

    def grab_grid(self, window):
        return grid(*self.screen(self.now - self.start if self.start is not None else -1.0))

    def game_alive(self, pid):
        return True

    def set_key(self, name):
        return False

    key_ready = False

    def toggle(self, pid, window):
        raise AssertionError("nenhuma tecla")

    # Time
    def sleep(self, seconds):
        self.now += seconds
        for at, action in list(self.steps):
            if self.now >= at:
                self.steps.remove((at, action))
                action()
        if self.now >= self.seconds:
            raise StopLoop

    def play(self, seconds):
        self.seconds = self.now + seconds
        try:
            self.engine.run(self)
        except StopLoop:
            pass

    def after(self, seconds, action):
        self.steps.append((self.now + seconds, action))

    def write(self, *lines):
        with self.engine.tail.path.open("a", encoding="utf-8") as stream:
            stream.write("".join(f"{PREFIX}{line}\n" for line in lines))

    def back(self):
        self.start = self.now
        self.write(*IN_HIDEOUT)

    def lock(self):
        self.other.execute("BEGIN EXCLUSIVE")

    def stall(self, seconds):
        """The database blocks the loop. Use one `play` call: restarting the loop would restart capture."""
        with self.engine._db_time():
            self.now += seconds

    @property
    def run(self):
        return self.engine.tracker.runs[-1]

    @property
    def loot(self):
        return {key: stack.quantity for key, stack in self.run.loot.items()}


class StopLoop(Exception):
    pass


@pytest.fixture
def world(tmp_path, monkeypatch):
    """In the map with baseline read (10 chaos), still awaiting return."""
    monkeypatch.setattr("test_late_read.CACHE", tmp_path / "cache")
    made = World(tmp_path, monkeypatch)
    made.engine._snapshot(SnapshotResult(), "passiva", {}, 1.0, grid(True), Assessment(Quality.COMPLETE),
                          inventory={"chaos": Stack(10, 0.1)})
    made.write(*IN_MAP)
    made.play(5)
    assert made.run.missing_segments == 0 and made.engine.tracker.current is made.run
    yield made
    made.other.close()
    made.engine.store.close()


def opens(at, take):
    """Open inventory at `at` s and take stash items at `take` s (both measured from return)."""
    return lambda t: (at <= t < 12, t >= take)


@pytest.mark.parametrize("take", [1.2, 1.6, 2.2])
@pytest.mark.parametrize("kind", ["BEGIN EXCLUSIVE", None])
def test_capture_of_the_return_comes_before_anything_that_waits_for_the_database(world, take, kind):
    world.screen = opens(0.5, take)
    world.after(1.0, lambda: (world.other.execute(kind) if kind else None, world.back()))
    world.play(8)
    assert world.loot == {"chaos": 4} and world.run.missing_segments == 0  # what left the stash later is no loot
    if kind:
        assert world.waits and world.waits[0] > 0.5  # the lock was discovered only after the return was read
    assert "done" in [m["capture"]["phase"] for m in world.sent if m["type"] == "state" and m["capture"]]


@pytest.mark.parametrize("take", [0.3, 0.6, 0.9])
def test_return_that_comes_while_the_loop_waits_for_the_database_is_never_firm_loot(world, take):
    """The lock arrived first. The loop is blocked on the UI while the player returns, opens inventory, and takes items."""
    world.screen = opens(0.05, take)
    real = world.engine._state

    def state(now):
        if world.start is None and world.now >= late:
            world.start = world.now
            world.write(*IN_HIDEOUT)  # the return happens now, with the engine waiting for the database
            world.other.execute("BEGIN EXCLUSIVE")
        return real(now)

    late = world.now + 1.0
    world.engine._state = state
    world.play(8)
    assert world.waits[0] < 0.5 and world.loot == {} and world.run.missing_segments == 1
    reasons = world.engine.capture_log_path.read_text(encoding="utf-8")
    assert '"db_late"' in reasons and world.engine.capture_status["reason"] == "return_unproven"


@pytest.mark.parametrize("step", ["publish", "write", "probe"])
@pytest.mark.parametrize(("seconds", "firm"), [(DB_LATE - 0.01, True), (DB_LATE + 0.01, False)])
def test_only_a_wait_longer_than_the_limit_takes_the_proof_away(world, step, seconds, firm):
    """Include a successful wait: the database responded late without any error."""
    engine = world.engine
    owner, name = {"publish": (engine, "_state"), "write": (engine, "_write_waiting"), "probe": (engine.tail, "poll")}[step]
    real = getattr(owner, name)
    at = world.now + 1.0

    def slow(*args, **kwargs):
        if world.start is None and world.now >= at:
            world.back()
            world.screen = lambda t: (t >= 0.2, False)
            if step == "probe":
                with engine._db_time():
                    world.now += seconds
            else:
                world.now += seconds
        return real(*args, **kwargs)

    setattr(owner, name, slow)
    if step == "write":
        world.after(1.0, lambda: (engine.tracker.runs[-1], engine._write_pending()))
    world.play(8)
    assert (world.loot == {"chaos": 4}) is firm and world.run.missing_segments == (0 if firm else 1)


def test_time_inside_another_wait_counts_once(world):
    engine, before = world.engine, world.engine._db_spent
    with engine._db_time():
        world.now += 0.2
        with engine._db_time():
            world.now += 0.2
    assert round(engine._db_spent - before, 6) == 0.4 and engine._db_timing is False
    with pytest.raises(ValueError):
        with engine._db_time():
            world.now += 0.1
            raise ValueError("a medida termina mesmo com erro")
    assert round(engine._db_spent - before, 6) == 0.5 and engine._db_timing is False


@pytest.mark.parametrize(("back_at", "firm"), [(3.05, True), (2.0, False)])
def test_wait_with_the_game_out_of_focus_does_not_count(world, back_at, firm):
    """With the game out of focus, the player does not change inventory: a lock while waiting for focus does not cost
    the return. If focus came back in the middle of the wait (from 2 to 3 s), the engine did not see what happened afterward."""
    world.focus = False
    world.screen = lambda t: (t > 3.2, False)
    world.after(0.5, world.back)
    world.after(2.5, lambda: world.stall(1.0))
    world.after(back_at + 0.5, lambda: setattr(world, "focus", True))
    world.play(9)
    assert (world.loot == {"chaos": 4}) is firm and world.run.missing_segments == (0 if firm else 1)


def test_wait_that_ended_before_a_return_out_of_focus_does_not_count(world):
    """The lock predates seeing the unfocused return. Without focus, the player has not changed anything yet."""
    world.focus = False
    world.screen = lambda t: (t > 1.3, False)
    world.after(0.5, lambda: (world.stall(1.0), world.back()))
    world.after(1.55, lambda: setattr(world, "focus", True))
    world.play(8)
    assert world.loot == {"chaos": 4} and world.run.missing_segments == 0


def test_wait_before_the_return_does_not_count(world):
    """The lock from within the map is already gone when the player returns."""
    world.screen = lambda t: (0.3 <= t < 6, False)
    world.after(0.5, lambda: world.stall(3.0))
    world.after(4.5, world.back)
    world.play(10)
    assert world.loot == {"chaos": 4} and world.run.missing_segments == 0


@pytest.mark.parametrize(("stalled", "loot", "missing"), [(True, {}, 1), (False, {"chaos": 4}, 0)])
def test_return_that_could_not_be_captured_is_not_proved_by_a_read_after_a_stall(world, stalled, loot, missing):
    """Capture failed. The database blocks the loop and, when released, the inventory already has the stash items."""
    phases = []
    world.after(0.5, world.back)
    world.after(6.5, lambda: phases.append((world.engine.capture_status["phase"], world.engine.tracker.return_provable)))
    if stalled:
        world.after(6.6, lambda: world.stall(1.0))
    world.screen = lambda t: (t > 6.5, stalled)
    world.play(12)
    assert phases == [("failed", True)]
    assert world.loot == loot and world.run.missing_segments == missing


def test_return_is_saved_by_the_loop_even_when_its_capture_fails(world):
    """Save the return event before capture and again afterward, even if capture reads nothing."""
    saved, real = [], world.engine.store.save
    world.engine.store.save = lambda run, *args: (saved.append((world.engine.capture_status or {}).get("phase")), real(run, *args))
    world.after(0.5, world.back)
    world.play(7)
    assert saved == ["base", "failed"] and not world.engine._unsaved and world.timeout == DB_BUSY_MS


def test_daily_copy_waits_for_the_return_to_be_read_but_not_forever(world, monkeypatch):
    """A player who never opens inventory in the Hideout always has a pending return. Without a limit, they would get no backup."""
    ticks, started = [], []
    world.engine._make_daily_backup = lambda busy: ticks.append((world.now - (started or [world.now])[0], busy))
    world.focus = False
    world.after(1.0, lambda: (started.append(world.now), world.back()))
    monkeypatch.setattr(engine_module, "POLL_SECONDS", 1.0)  # one loop iteration per second
    world.play(BACKUP_WAITS + 20)
    waiting = [busy for after, busy in ticks if 1.0 < after < BACKUP_WAITS - 2]
    late = [busy for after, busy in ticks if after > BACKUP_WAITS + 2]
    assert waiting and all(waiting) and late and not any(late) and world.engine.tracker.pending


def test_second_return_makes_the_copy_wait_again(world):
    engine = world.engine
    engine.tracker._awaiting_return = True
    assert engine._return_first() is True
    world.now += BACKUP_WAITS
    assert engine._return_first() is False
    engine.tracker._awaiting_return = False
    assert engine._return_first() is False
    engine.tracker._awaiting_return = True
    assert engine._return_first() is True


def test_copy_that_holds_the_loop_counts_against_the_proof(world):
    def slow(busy):
        world.now += 1.0

    before = world.engine._db_spent
    world.engine._make_daily_backup = slow
    world.engine._daily_backup(False)
    assert round(world.engine._db_spent - before, 6) == 1.0


def test_listing_backups_keeps_the_loop_reading_and_capturing(world, monkeypatch):
    engine = world.engine
    folder = db_backup.folder_for(engine.store.path)
    copies = {db_backup.backup(engine.store.db, folder, "manual").name for _ in range(6)}
    check = db_backup._check
    loop_thread = current_thread()
    started, release = Event(), Event()
    completed = []

    def slow_check(path):
        started.set()
        if current_thread() is loop_thread:
            world.now += 2.0  # six checks would take 12 s if handled in the loop
        else:
            assert release.wait(5)
        schema = check(path)
        completed.append(path.name)
        return schema

    monkeypatch.setattr(db_backup, "_check", slow_check)
    world.screen = opens(0.1, 1.2)
    world.back()
    engine.commands.put({"cmd": "backups"})
    try:
        world.play(2)
        assert started.wait(2)
        assert not completed and not any(msg["type"] == "backups" for msg in world.sent)
        assert world.loot == {"chaos": 4} and world.run.missing_segments == 0
        engine.commands.put({"cmd": "backups"})  # reopen the page while the first check is pending
        world.play(0.1)
    finally:
        release.set()

    sleep = world.sleep
    yield_to_check = Event()

    def allow_other_thread(seconds):
        if any(msg["type"] == "backups" for msg in world.sent):
            raise StopLoop
        yield_to_check.wait(0.01)
        sleep(seconds)

    monkeypatch.setattr(engine_module.time, "sleep", allow_other_thread)
    world.play(10)
    listing, = (msg for msg in world.sent if msg["type"] == "backups")
    assert {item["name"] for item in listing["items"] if item["restorable"]} == copies
    assert sorted(completed) == sorted(copies)
