from pathlib import Path

import cv2
import numpy as np
import pytest

from truediv.capture import Capture, Outcome, capture_grid
from truediv.log_watcher import ClientTail, HideoutArrival

PREFIX = "2026/11/23 05:08:09 123794375 2caa22f9 [DEBUG Client 34116] "
MAP = [
    'Generating level 79 area "MapPit" with seed 240446755',
    "[SCENE] Set Source [Pit]",
    "[LOADING SCREEN] (Pit) Duration = 9.65118 seconds",
]
HIDEOUT = [
    'Generating level 65 area "HideoutRemidusMonastery_" with seed 1',
    "[SCENE] Set Source [Saints End Monastery Hideout]",
    "[LOADING SCREEN] (Saints End Monastery Hideout) Duration = 2.50205 seconds",
]
ARRIVAL = HideoutArrival(34116, "MapPit", 240446755)


def _append(path, *lines):
    with path.open("a", encoding="utf-8") as stream:
        stream.writelines(f"{PREFIX}{line}\n" for line in lines)


def test_tail_waits_for_matching_loading_end(tmp_path):
    path = tmp_path / "Client.txt"
    _append(path, *MAP)
    tail = ClientTail(path)
    _append(path, *HIDEOUT[:2], MAP[-1])
    assert tail.poll() is None
    with path.open("a", encoding="utf-8") as stream:
        stream.write(PREFIX + HIDEOUT[-1][:27])
    assert tail.poll() is None
    with path.open("a", encoding="utf-8") as stream:
        stream.write(HIDEOUT[-1][27:] + "\n")
    arrival = tail.poll()
    assert arrival == ARRIVAL
    _append(path, HIDEOUT[-1])
    assert tail.poll() is arrival
    _append(path, MAP[0])
    assert tail.poll() is None


def test_tail_does_not_replay_history_or_capture_on_login(tmp_path):
    path = tmp_path / "Client.txt"
    _append(path, *MAP, *HIDEOUT)
    assert ClientTail(path).poll() is None
    path.write_text("", encoding="utf-8")
    tail = ClientTail(path)
    _append(path, *HIDEOUT)
    assert tail.poll() is None


# ---- fake desktop: the game responds to the key after a delay and icons arrive over time ----

W, H = 630, 262
CLOSED = np.full((H, W, 3), 30, np.uint8)  # bright, still Hideout with the inventory closed
DARK = np.zeros((H, W, 3), np.uint8)
MOVING = [np.full((H, W, 3), 30, np.uint8), np.full((H, W, 3), 60, np.uint8)]  # loading fade


def _inventory(art=(), digits=(), seed=0):
    """Grid with a blue occupied-cell background. `art`: cells with icons. `digits`: stack count only."""
    frame = np.full((H, W, 3), (45, 16, 10), np.uint8)
    for col in range(1, 12):
        frame[:, round(col * W / 12)] = 150
    for row in range(1, 5):
        frame[round(row * H / 5), :] = 150
    rng = np.random.default_rng(seed)
    for r, c in art:
        y, x = round(r * H / 5) + 14, round(c * W / 12) + 14
        frame[y:y + 24, x:x + 24] = rng.integers(70, 140, (24, 24, 3))
    for r, c in digits:
        y, x = round(r * H / 5) + 5, round(c * W / 12) + 7
        frame[y:y + 10, x:x + 3] = 235
    return frame


ALL = [(r, c) for r in range(5) for c in range(12)]
FULL = _inventory(ALL)
# 18 of 60 cells (30%) with only a stack count: the old test accepted up to 40% without artwork.
PARTIAL = _inventory(ALL[18:], ALL[:18])
NO_ART = _inventory((), ALL)


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class Game:
    def __init__(self, clock, *, key_delays=(0.08,), loading=((0.0, FULL),), focus=None, dark_until=0.0,
                 moving_until=0.0, is_open=False):
        self.clock = clock
        self.open = is_open
        self.opened_at = clock() if is_open else None
        self.pending = []
        self.keys = []  # (time, inventory open at the moment the key is pressed)
        self.key_delays = list(key_delays)  # None means the game ignores the key press. The final delay is reused for subsequent presses.
        self.loading = loading  # (seconds since opening, frame)
        self.focus = focus or (lambda t: True)
        self.dark_until, self.moving_until = dark_until, moving_until

    def _advance(self):
        now = self.clock()
        for t in sorted(p for p in self.pending if p <= now):
            self.open = not self.open
            self.opened_at = t if self.open else None
        self.pending = [p for p in self.pending if p > now]

    def focused_window(self, pid):
        return 1 if pid == ARRIVAL.pid and self.focus(self.clock()) else None

    def grab_grid(self, window):
        self._advance()
        now = self.clock()
        if now < self.dark_until:
            return DARK
        if not self.open:
            return MOVING[int(now * 20) % 2] if now < self.moving_until else CLOSED
        elapsed = now - self.opened_at
        return [frame for t, frame in self.loading if t <= elapsed][-1]

    def toggle(self, pid, window):
        self._advance()
        self.keys.append((self.clock(), self.open))
        delay = self.key_delays[min(len(self.keys), len(self.key_delays)) - 1]
        if delay is not None:
            self.pending.append(self.clock() + delay)
        return True


def _run(clock, game, still=lambda: True):
    return capture_grid(game, ARRIVAL, still, clock=clock, sleep=clock.sleep)


def test_capture_opens_waits_for_icons_and_closes():
    clock = Clock()
    game = Game(clock, loading=((0.0, NO_ART), (0.2, PARTIAL), (0.45, FULL)))
    result = _run(clock, game)
    assert result.outcome is Outcome.CAPTURED and result.frame is FULL and result.reason is None
    assert [opened for _, opened in game.keys] == [False, True]  # opened and closed the inventory it had opened
    assert not game.open and result.attempts == 2 and result.tries == 1 and result.blank_cells == 0
    assert set(result.timings) == {"playable", "grid", "stable", "total"}


def test_normal_capture_takes_under_one_and_a_half_seconds():
    clock = Clock()
    game = Game(clock, loading=((0.0, NO_ART), (0.1, FULL)))
    result = _run(clock, game)
    assert result.outcome is Outcome.CAPTURED
    assert result.timings["total"] <= 1500 and result.timings["playable"] >= 500


def test_key_waits_until_hideout_is_bright_and_still():
    clock = Clock()
    game = Game(clock, dark_until=0.3, moving_until=0.8)
    result = _run(clock, game)
    assert result.outcome is Outcome.CAPTURED
    assert game.keys[0][0] >= 0.8 + 0.5  # bright and still screen for 500 ms before the key press


def test_area_change_while_waiting_sends_no_key():
    clock = Clock()
    game = Game(clock, moving_until=1.0)
    result = _run(clock, game, still=lambda: clock() < 0.4)
    assert result.outcome is Outcome.LEFT_HIDEOUT and result.reason == "left_hideout"
    assert game.keys == [] and result.attempts == 0


def test_late_open_is_never_closed_by_a_second_key():
    clock = Clock()
    game = Game(clock, key_delays=(1.35, 0.08))  # the first key press opens it only 1.35 s later
    result = _run(clock, game)
    assert result.outcome is Outcome.CAPTURED and result.frame is FULL
    assert [opened for _, opened in game.keys] == [False, True]  # the next key press only closed it
    assert not game.open and result.tries == 2


def test_already_open_inventory_gets_no_key_and_waits_for_icons():
    clock = Clock()
    game = Game(clock, is_open=True, loading=((0.0, PARTIAL), (0.5, FULL)))
    result = _run(clock, game)
    assert result.outcome is Outcome.CAPTURED_OPEN and result.frame is FULL
    assert game.keys == [] and game.open and result.attempts == 0


def test_focus_lost_while_icons_load_reports_no_focus():
    clock = Clock()
    game = Game(clock, loading=((0.0, PARTIAL),), focus=lambda t: t < 0.75)
    result = _run(clock, game)
    assert result.outcome is Outcome.NO_FOCUS and result.reason == "no_focus" and result.frame is None
    assert len(game.keys) == 1  # no closing without focus (the key would go to another window)


def test_partial_grid_is_forwarded_after_quick_retries_with_one_open_and_close():
    weak = _inventory(ALL[18:])  # corners without artwork or counts, a weak signal
    clock = Clock()
    game = Game(clock, loading=((0.0, weak),))
    result = _run(clock, game)
    assert result.outcome is Outcome.CAPTURED and result.reason is None and result.frame is weak
    assert result.blank_cells == 18 and result.tries == 1
    assert result.timings["stable"] == pytest.approx(510)
    assert [opened for _, opened in game.keys] == [False, True]
    assert not game.open


def test_grid_that_never_opens_gets_a_single_key():
    clock = Clock()
    game = Game(clock, key_delays=(None,))  # chat open: the key types a letter and the grid stays closed
    result = _run(clock, game)
    assert result.outcome is Outcome.GRID_TIMEOUT and result.reason == "grid_timeout"
    assert len(game.keys) == 1 and result.attempts == 1 and result.tries == 2  # the second only waited


def test_no_icons_reaches_the_settling_cap_and_forwards_the_grid():
    clock = Clock()
    game = Game(clock, loading=((0.0, NO_ART),))
    result = _run(clock, game)
    assert result.outcome is Outcome.CAPTURED and result.tries == 1 and result.frame is NO_ART
    assert result.timings["stable"] == pytest.approx(2500)
    assert len(game.keys) == 2 and not game.open


def test_player_closed_the_grid_during_settling_and_it_is_never_reopened():
    clock = Clock()
    game = Game(clock, is_open=True)
    game.pending.append(0.2)  # only the player closed the inventory
    result = _run(clock, game)
    assert result.outcome is Outcome.GRID_TIMEOUT and result.frame is None and result.seen_open
    assert game.keys == [] and not game.open and result.tries == 1


def test_capture_waits_for_a_second_matching_frame():
    clock = Clock()
    other = _inventory(ALL, seed=1)  # an icon changed during the 150 ms check
    game = Game(clock, loading=((0.0, FULL), (0.2, other)))
    result = _run(clock, game)
    assert result.outcome is Outcome.CAPTURED and result.frame is other


def test_key_blocked_no_focus_and_dark_screen_have_their_own_reasons():
    clock = Clock()
    game = Game(clock)
    game.toggle = lambda pid, window: False  # modifier held down
    result = _run(clock, game)
    assert result.outcome is Outcome.KEY_BLOCKED and result.reason == "key_blocked" and result.tries == 3
    clock = Clock()
    game = Game(clock, focus=lambda t: False)
    result = _run(clock, game)
    assert result.outcome is Outcome.NO_FOCUS and game.keys == []
    clock = Clock()
    game = Game(clock, dark_until=99)
    result = _run(clock, game)
    assert result.outcome is Outcome.DARK_SCREEN and result.reason == "dark_screen" and game.keys == []


def test_capture_record_and_reason_from_outcome():
    assert Capture(Outcome.NO_ICONS).reason == "no_icons"
    assert Capture(Outcome.CAPTURED, FULL).reason is None
    record = Capture(Outcome.GRID_TIMEOUT, None, 3, 3, {"total": 5000.0}).record()
    assert record == {"outcome": "GRID_TIMEOUT", "reason": "grid_timeout", "attempts": 3, "tries": 3,
                      "timings": {"total": 5000.0}, "blank_cells": None, "seen_open": False}


def test_failed_capture_says_whether_the_grid_was_ever_in_sight():
    """Without a frame, `seen_open` says whether capture saw the inventory. This determines whether a subsequent
    read still verifies the arrival (tests/test_late_read.py)."""
    clock = Clock()
    result = _run(clock, Game(clock, loading=((0.0, PARTIAL),), focus=lambda t: t < 0.75))  # out of focus with the grid open
    assert result.outcome is Outcome.NO_FOCUS and result.seen_open
    clock = Clock()
    result = _run(clock, Game(clock, key_delays=(None,)))  # the key did not open anything
    assert result.outcome is Outcome.GRID_TIMEOUT and not result.seen_open and result.record()["seen_open"] is False
    clock = Clock()
    result = _run(clock, Game(clock, focus=lambda t: False))  # never had focus
    assert result.outcome is Outcome.NO_FOCUS and not result.seen_open
    clock = Clock()
    result = _run(clock, Game(clock, moving_until=1.0), still=lambda: clock() < 0.4)
    assert result.outcome is Outcome.LEFT_HIDEOUT and not result.seen_open
    clock = Clock()
    assert _run(clock, Game(clock)).seen_open  # capture with a frame: the grid was visible


def test_stash_open_with_items_moving_on_arrival_gives_no_frame_and_reports_the_grid():
    """The player opened the stash on arrival and keeps taking items out. The image never stays the same for 300 ms."""
    clock = Clock()
    other = FULL.copy()
    other[14:38, 14:38] = 230  # another item in cell (0,0): the thumbnail changes by much more than the noise
    frames = tuple((round(0.2 * i, 1), FULL if i % 2 == 0 else other) for i in range(60))
    game = Game(clock, is_open=True, loading=frames)
    result = _run(clock, game)
    assert result.outcome is Outcome.GRID_TIMEOUT and result.frame is None and result.seen_open
    assert game.keys == [] and game.open and result.tries == 1  # no key press: the player opened the inventory


LIVE = Path("data/experiment/flow_audit/live_0300")


def test_tooltip_keyboard_hints_over_visible_items_do_not_block_capture():
    from truediv.capture_tooltip import covered_tooltip_cells, tooltip_cells

    frame = FULL.copy()
    y0 = round(H / 5)
    for y in (y0 + 10, y0 + 30):
        frame[y - 4:y + 2, 7:30] = (90, 120, 150)
        cv2.putText(frame, "Inspect item", (36, y + 2), cv2.FONT_HERSHEY_SIMPLEX, 0.32, (180,) * 3, 1)
    assert tooltip_cells(frame)
    clock = Clock()
    result = _run(clock, Game(clock, is_open=True, loading=((0, frame),)))
    assert result.outcome is Outcome.CAPTURED_OPEN
    assert result.frame is frame
    assert not covered_tooltip_cells(frame)


def _erase_icon(frame, row, col):
    """Erase the icon from a real cell and keep the background, borders, and text (stack count/tier)."""
    from truediv.capture_art import _ZONES, _disk, _glyphs

    i16 = frame.astype(np.int16)
    text = _glyphs((i16[..., 2] > 140) & (i16[..., 2] - np.maximum(i16[..., 0], i16[..., 1]) > 90))
    text |= _glyphs((i16.min(axis=2) > 150) & _ZONES)
    text = cv2.dilate(text.astype(np.uint8), _disk(1)) > 0
    out = frame.copy()
    y0, y1, x0, x1 = round(row * H / 5), round((row + 1) * H / 5), round(col * W / 12), round((col + 1) * W / 12)
    cell = out[y0:y1, x0:x1]
    corners = np.concatenate([cell[3:10, 3:10].reshape(-1, 3), cell[-10:-3, -10:-3].reshape(-1, 3)])
    inner = np.zeros(cell.shape[:2], bool)
    inner[3:-3, 3:-3] = True
    cell[inner & ~text[y0:y1, x0:x1]] = np.median(corners, axis=0).astype(np.uint8)
    return out


@pytest.mark.skipif(not LIVE.is_dir(), reason="capturas reais ficam fora do git")
def test_real_capture_waits_for_the_icon_behind_a_visible_counter():
    full = cv2.imread(str(next(LIVE.glob("20261126T090410_*.png"))))
    partial = _erase_icon(full, 1, 3)  # the "40" stack count without the icon, as in 090349
    for icon_at in (0.45, 0.60, 1.10):
        clock = Clock()
        game = Game(clock, loading=((0.0, partial), (icon_at, full)))
        result = _run(clock, game)
        assert result.outcome is Outcome.CAPTURED, f"icon_at={icon_at:.2f}s: {result.outcome.name}"
        assert result.frame is full, f"icon_at={icon_at:.2f}s: expected the fully drawn frame"


def test_unconfirmed_key_gives_its_own_reason_and_sends_nothing():
    """L1: with no confirmed key, a return with closed inventory is no_key (not key_blocked), with no key press or retry."""
    clock = Clock()
    game = Game(clock)
    game.key_ready = False
    result = _run(clock, game)
    assert result.outcome is Outcome.NO_KEY and result.reason == "no_key"
    assert game.keys == [] and result.attempts == 0 and result.tries == 1
    assert result.record()["reason"] == "no_key"  # same reason in capture_log
    clock = Clock()
    game = Game(clock, is_open=True)  # the player opened it: read without pressing the key
    game.key_ready = False
    assert _run(clock, game).outcome is Outcome.CAPTURED_OPEN


def test_confirmed_key_with_modifier_is_still_key_blocked():
    clock = Clock()
    game = Game(clock)
    game.key_ready = True
    game.toggle = lambda pid, window: False
    assert _run(clock, game).outcome is Outcome.KEY_BLOCKED


def test_focus_lost_after_opening_reports_the_grid_left_open():
    clock = Clock()
    game = Game(clock, loading=((0.0, PARTIAL),), focus=lambda t: t < 0.75)
    result = _run(clock, game)
    assert result.outcome is Outcome.NO_FOCUS and result.left_open  # opened it and could not close it


def test_resumed_capture_closes_the_grid_the_truediv_left_open():
    clock = Clock()
    game = Game(clock, is_open=True)
    result = capture_grid(game, ARRIVAL, lambda: True, True, clock=clock, sleep=clock.sleep)
    assert result.outcome is Outcome.CAPTURED and not game.open  # only close it: the opening key had already been sent
    assert [opened for _, opened in game.keys] == [True] and not result.left_open


def test_resumed_capture_with_no_visible_grid_times_out_without_sending_keys():
    clock = Clock()
    game = Game(clock)
    result = capture_grid(game, ARRIVAL, lambda: True, True, clock=clock, sleep=clock.sleep)
    assert result.outcome is Outcome.GRID_TIMEOUT
    assert game.keys == [] and result.attempts == 0
