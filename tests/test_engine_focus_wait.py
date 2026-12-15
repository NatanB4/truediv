"""Return with the game out of focus: wait indefinitely without pressing a key, and cancel only for agreed reasons."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pytest

from truediv import engine_capture, engine_focus
from truediv.capture import Capture, Outcome
from truediv.engine_capture import CaptureMixin, _Passive
from truediv.log_watcher import AreaGenerated, AreaLoaded, HideoutArrival
from truediv.read_quality import Assessment, Quality
from truediv.runs import RunTracker, Stack

T0 = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)
ARRIVAL = HideoutArrival(42, "MapIceCave", 7)
BASE, BACK = np.full((50, 120, 3), 10, np.uint8), np.full((50, 120, 3), 200, np.uint8)
INVENTORIES = {10: {"chaos": Stack(10, 0.1)}, 200: {"chaos": Stack(25, 0.1)}}


class _Clock:
    now = 100.0

    def __call__(self):
        return self.now


class _Desktop:
    """Fake game: focus, live process, and inventory opened by the player. No key presses here."""

    def __init__(self):
        self.focus, self.alive, self.open = False, True, False
        self.frame = BASE

    def focused_window(self, pid):
        return 1 if self.focus and pid == ARRIVAL.pid else None

    def grab_grid(self, window):
        return self.frame

    def game_alive(self, pid):
        return self.alive

    def foreground_exe(self):
        return "PathOfExile.exe" if self.focus else "example.exe"

    def toggle(self, pid, window):
        raise AssertionError("nenhuma tecla durante a espera pelo foco")


class _Tail:
    watcher = SimpleNamespace(pid=ARRIVAL.pid)

    def __init__(self):
        self.arrival = ARRIVAL

    def poll(self):
        return self.arrival


class FakeEngine(CaptureMixin):
    def __init__(self):
        self.tracker = RunTracker()
        self.tail = _Tail()
        self._passive = _Passive()
        self.reader = self.out = None
        self.states, self.logs = [], []

    def log(self, message, *, show=True):
        self.logs.append(message)

    def _read_grid(self, frame):
        return None, INVENTORIES[int(frame[0, 0, 0])], 1.0

    def _snapshot(self, result, source, extras, ms, frame=None, quality=None, capture=None):
        self.tracker.snapshot(extras, T0, complete=True)

    def _assess(self, frame, result):
        return Assessment(Quality.COMPLETE)

    def publish(self, *, force=False):
        self.states.append(self.capture_status)


@pytest.fixture
def engine(monkeypatch):
    clock = _Clock()
    for module in (engine_capture, engine_focus):
        monkeypatch.setattr(module.time, "monotonic", clock)
    monkeypatch.setattr(engine_capture, "save_capture", lambda *args, **kwargs: None)
    monkeypatch.setattr(engine_capture, "art_report", lambda frame: SimpleNamespace(ready=True, missing=()))
    open_grid = lambda frame: engine.desktop.open  # noqa: E731
    monkeypatch.setattr(engine_capture, "inventory_is_open", lambda frame: open_grid(frame))
    monkeypatch.setattr(engine_focus, "inventory_is_open", lambda frame: open_grid(frame))
    engine = FakeEngine()
    engine.clock, engine.desktop, engine.captures = clock, _Desktop(), []

    def fake_capture(desktop, arrival, still, ours=False):
        engine.captures.append(ours)
        return Capture(Outcome.CAPTURED, BACK, attempts=2)

    monkeypatch.setattr(engine_capture, "capture_grid", fake_capture)
    # Baseline read before the map, then return to the Hideout (the tracker awaits the return).
    engine.tracker.snapshot(INVENTORIES[10], T0)
    engine.tracker.feed(AreaGenerated(T0, "MapIceCave", 7))
    engine.tracker.feed(AreaLoaded(T0, "MapIceCave", 7))
    engine.tracker.feed(AreaGenerated(T0 + timedelta(minutes=5), "HideoutRemidusMonastery_", 1))
    engine.tracker.feed(AreaLoaded(T0 + timedelta(minutes=5), "HideoutRemidusMonastery_", 1))
    return engine


def _wait(engine, seconds, step=0.05):
    """Run the engine loop for `seconds` (clock advances as in `Engine.run`)."""
    for _ in range(int(seconds / step)):
        if engine._focus_wait is None:
            return
        engine.clock.now += step
        engine._focus_tick(engine.desktop)


@pytest.mark.parametrize("seconds", [10, 120])
def test_unfocused_return_waits_without_limit_and_reads_when_focus_comes_back(engine, seconds):
    engine._on_arrival(ARRIVAL, engine.desktop)
    assert engine.capture_status["phase"] == "waiting" and engine.capture_status["reason"] == "game_unfocused"
    _wait(engine, seconds)
    assert engine._focus_wait is not None and engine.captures == []  # no key press, no giving up
    engine.desktop.focus = True
    _wait(engine, 1)
    assert engine.captures == [False] and engine._focus_wait is None
    assert engine.tracker.runs[-1].loot == {"chaos": Stack(15, 0.1)} and not engine.tracker.pending


def test_closed_game_cancels_the_wait_without_a_key(engine):
    engine._on_arrival(ARRIVAL, engine.desktop)
    _wait(engine, 3)
    engine.desktop.alive = False
    _wait(engine, 2)
    assert engine._focus_wait is None and engine.captures == []
    assert engine.capture_status["phase"] == "failed" and engine.capture_status["reason"] == "game_closed"


def test_leaving_the_hideout_cancels_the_wait(engine):
    engine._on_arrival(ARRIVAL, engine.desktop)
    _wait(engine, 3)
    engine.tail.arrival = None  # new area in Client.txt
    _wait(engine, 1)
    assert engine._focus_wait is None and engine.captures == []
    assert engine.capture_status["phase"] == "failed" and engine.capture_status["reason"] == "left_hideout"


def test_player_opening_the_inventory_is_read_by_the_passive(engine):
    engine._on_arrival(ARRIVAL, engine.desktop)
    _wait(engine, 5)
    engine.desktop.focus, engine.desktop.open, engine.desktop.frame = True, True, BACK  # player opened it
    _wait(engine, 5)
    assert engine._focus_wait is None and engine.captures == []  # passive capture read it; no return capture
    assert engine.tracker.runs[-1].loot == {"chaos": Stack(15, 0.1)} and not engine.tracker.pending


def test_focus_lost_mid_capture_waits_and_resumes_owning_the_open_grid(engine, monkeypatch):
    engine.desktop.focus = True
    results = iter([Capture(Outcome.NO_FOCUS, None, attempts=1, left_open=True), Capture(Outcome.CAPTURED, BACK, 1)])

    def capture(desktop, arrival, still, ours=False):
        engine.captures.append(ours)
        return next(results)

    monkeypatch.setattr(engine_capture, "capture_grid", capture)
    engine._on_arrival(ARRIVAL, engine.desktop)
    assert engine.capture_status["phase"] == "waiting" and engine._focus_wait.ours
    engine.desktop.focus = False
    _wait(engine, 30)
    engine.desktop.focus = True
    _wait(engine, 1)
    assert engine.captures == [False, True]  # resuming closes the grid TrueDiv opened
    assert not engine.tracker.pending


def test_wait_is_logged_as_an_event_not_as_a_failed_return(engine, tmp_path):
    from truediv.capture_health import read_records, summarize

    engine.capture_log_path = tmp_path / "capture_log.jsonl"
    engine._on_arrival(ARRIVAL, engine.desktop)
    engine.desktop.focus = True
    _wait(engine, 1)
    records = list(read_records(engine.capture_log_path))
    assert (records[0]["event"], records[0]["reason"], records[0].get("foreground_exe")) == (
        "wait", "game_unfocused", "example.exe",
    )
    assert [(record["event"], record.get("foreground_exe")) for record in records if record.get("event") == "wait_end"] == [
        ("wait_end", "PathOfExile.exe"),
    ]
    assert summarize(records)["returns"] == len([r for r in records if not r.get("event")])


def test_wait_end_uses_the_same_utc_format_as_wait_start(engine, tmp_path, monkeypatch):
    from truediv.capture_health import read_records

    local_zone = timezone(timedelta(hours=-3))

    class Clock(datetime):
        instant = T0

        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(cls.instant.timestamp(), tz or local_zone)

        def astimezone(self, tz=None):
            return super().astimezone(tz or local_zone)

    monkeypatch.setattr(engine_focus, "datetime", Clock)
    engine.capture_log_path = tmp_path / "capture_log.jsonl"
    engine._wait_focus(ARRIVAL, engine.desktop)
    Clock.instant += timedelta(seconds=4)
    engine._finish_focus_wait()

    start, end = read_records(engine.capture_log_path)
    assert (start["event"], start["at"]) == ("wait", T0.isoformat())
    assert (end["event"], end["at"]) == ("wait_end", Clock.instant.isoformat())


def test_focused_return_does_not_query_or_log_the_foreground_executable(engine, tmp_path, monkeypatch):
    from truediv.capture_health import read_records

    def unexpected_query():
        pytest.fail("A focused return has no focus wait to diagnose")

    monkeypatch.setattr(engine.desktop, "foreground_exe", unexpected_query)
    engine.capture_log_path = tmp_path / "capture_log.jsonl"
    engine.desktop.focus = True
    engine._on_arrival(ARRIVAL, engine.desktop)
    assert all("foreground_exe" not in record for record in read_records(engine.capture_log_path))


def test_executable_lookup_keeps_only_basename_and_closes_query_handle():
    from truediv.game_access import process_exe_basename

    closed = []
    system = SimpleNamespace(open=lambda pid: (12, 0),
                             image_path=lambda handle: r"C:\Synthetic\Tools\example.exe", close=closed.append)
    assert process_exe_basename(42, system) == "example.exe"
    assert closed == [12]


def test_grid_seen_before_focus_loss_is_not_proof_for_a_later_read(engine, monkeypatch):
    """L2 rule: capture saw the grid without certifying a frame. A read after focus returns does not become loot."""
    engine.desktop.focus = True
    results = iter([Capture(Outcome.NO_FOCUS, None, attempts=1, left_open=True, seen_open=True),
                    Capture(Outcome.CAPTURED, BACK, 1)])
    monkeypatch.setattr(engine_capture, "capture_grid", lambda *args: next(results))
    engine._on_arrival(ARRIVAL, engine.desktop)
    engine.desktop.focus = False
    _wait(engine, 5)
    engine.desktop.focus = True
    _wait(engine, 1)
    run = engine.tracker.runs[-1]
    assert run.loot == {} and run.missing_segments == 1 and not engine.tracker.pending


def test_capture_health_counts_unfocused_with_no_focus():
    from truediv.capture_health import summarize

    at = T0.isoformat()
    records = [{"logged_at": at, "trigger": "return", "reason": "no_focus"},
               {"logged_at": at, "trigger": "return", "reason": "game_unfocused"}]
    assert summarize(records)["reasons"][0]["code"] == "no_focus" and summarize(records)["reasons"][0]["count"] == 2


def test_grid_the_truediv_left_open_is_closed_by_the_resume_not_read_by_the_passive(engine, monkeypatch):
    engine.desktop.focus = True
    results = iter([Capture(Outcome.NO_FOCUS, None, attempts=1, left_open=True), Capture(Outcome.CAPTURED, BACK, 1)])

    def capture(desktop, arrival, still, ours=False):
        engine.captures.append(ours)
        result = next(results)
        if result.frame is not None:
            desktop.open = False  # resuming closes the grid with one key press
        return result

    monkeypatch.setattr(engine_capture, "capture_grid", capture)
    engine._on_arrival(ARRIVAL, engine.desktop)
    engine.desktop.focus, engine.desktop.open, engine.desktop.frame = False, True, BACK  # the grid stayed open
    _wait(engine, 10)
    engine.desktop.focus = True
    _wait(engine, 1)
    assert engine.captures == [False, True] and not engine.desktop.open
    assert engine.tracker.runs[-1].loot == {"chaos": Stack(15, 0.1)} and not engine.tracker.pending


@pytest.mark.parametrize(("error", "alive"), [(5, True), (87, False), (31, True)])  # 31: another error, wait if uncertain
def test_game_alive_only_reports_closed_for_a_missing_process(monkeypatch, error, alive):
    from truediv import game_access, windows_capture

    desktop = object.__new__(windows_capture.WindowsInventory)
    monkeypatch.setattr(game_access, "_windows", lambda: SimpleNamespace(open=lambda pid: (None, error)))
    assert desktop.game_alive(1234) is alive  # 5 = access denied (elevated game): keep waiting
