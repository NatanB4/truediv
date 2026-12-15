"""Opens, captures, and closes the inventory when returning from a map to the Hideout.

Order of an attempt (up to MAX_TRIES while the game stays in the Hideout and in focus. After
a keypress with no grid at all, no further keypress is sent to avoid typing in open chat):
1. Wait for the Hideout to become playable: game in focus, screen bright and still for PLAYABLE_SECONDS.
2. If the grid is already open, skip the keypress. Otherwise, check again that it is closed,
   send the keypress, and wait for the grid (a delayed opening from the previous keypress counts as ours).
3. Wait for the image to settle for STABLE_SECONDS and check the art in the confirmation frame.
   If any sign of loading remains, recapture with the grid open and pass the last frame to the reader.
4. Close the inventory only if TrueDiv opened it and it is still visible.
"""

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import Enum
import json
from pathlib import Path
import time
from typing import Callable, Protocol

import cv2
from mss.exception import ScreenShotError
import numpy as np

from truediv.messages import MESSAGES
from truediv.atomic_file import write_atomic
from truediv.capture_art import MAX_BLANK, ArtReport, art_report, blank_ratio, icons_ready
from truediv.capture_diagnostics import CloseReason, GridDiagnostics
from truediv.capture_tooltip import tooltip_cells
from truediv.contracts import GridRect, SnapshotResult
from truediv.layout import inventory_is_open
from truediv.log_watcher import HideoutArrival
from truediv.vision import InventoryReader

__all__ = ["MAX_BLANK", "STABLE_DELTA", "Capture", "Outcome", "blank_ratio", "capture_grid", "cell_delta",
           "icons_ready", "same_picture", "save_capture", "signature", "stack_delta"]

READY_POLL_SECONDS = 0.05
# The game can lose focus during loading (Alt+Tab), and the fade darkens the screen. If focus is still
# lost afterward, capture returns NO_FOCUS and the engine waits indefinitely for focus to return (engine_focus.py).
READY_TIMEOUT = 3.0
# A keypress right at the end of loading was dropped or arrived late. Wait for the Hideout
# to be bright and still before pressing it. A continuous Hideout animation does not block capture.
PLAYABLE_SECONDS = 0.5
PLAYABLE_MAX = 1.5
PLAYABLE_DELTA = 4.0  # Mean thumbnail difference between stationary Hideout frames.
GRID_POLL_SECONDS = 0.025
# Wait for the grid after each keypress. If no grid appears, the next attempt only waits for a
# delayed opening (which counts as TrueDiv's) without sending another keypress.
GRID_TIMEOUT = 1.2
STABLE_POLL_SECONDS = 0.04
# Unchanged image for 300 ms overall, with the art checked in the final frame.
STABLE_SECONDS = 0.15
CONFIRM_SECONDS = 0.15
ART_RECAPTURE_SECONDS = 0.10
# Three intervals between new captures cover the 300 ms pause between loading stages.
LOADING_QUIET_SECONDS = 3 * ART_RECAPTURE_SECONDS
WEAK_ART_RETRIES = 2
# Across the 2,249 development frames, the largest unexplained fraction without art was 1/3.
# The three-cell minimum keeps one or two plain corners from triggering the longer wait.
STRONG_ART_MIN_CELLS = 3
ICONS_TIMEOUT = 2.5
CLOSE_TIMEOUT = 0.5
MAX_TRIES = 3
RETRY_GAP = 0.3
# Largest mean difference per cell (12x5). Noise stays at or below 0.3, and a new icon exceeds 30.
STABLE_DELTA = 2.0
_DARK_LEVEL = 8


def _strong_art_signal(report: ArtReport) -> bool:
    missing = len(report.missing)
    return bool(report.stack_missing) or (missing >= STRONG_ART_MIN_CELLS and 2 * missing >= report.busy)


class Outcome(Enum):
    def __new__(cls, code: str):
        member = object.__new__(cls)
        member._value_ = MESSAGES[code].removesuffix(" ({elapsed} ms)")
        member.code = code
        return member

    CAPTURED = 'engine.capture.captured'
    CAPTURED_OPEN = 'engine.capture.captured_open'
    CAPTURED_LEFT_OPEN = 'engine.capture.captured_left_open'
    NO_FOCUS = 'engine.capture.no_focus'
    LEFT_HIDEOUT = 'engine.capture.left_hideout'
    DARK_SCREEN = 'engine.capture.dark_screen'
    KEY_BLOCKED = 'engine.capture.key_blocked'
    NO_KEY = 'engine.capture.no_key'
    GRID_TIMEOUT = 'engine.capture.grid_timeout'
    NO_ICONS = 'engine.capture.no_icons'  # Compatibility with older records.


REASONS = {
    Outcome.NO_FOCUS: "no_focus", Outcome.LEFT_HIDEOUT: "left_hideout", Outcome.DARK_SCREEN: "dark_screen",
    Outcome.KEY_BLOCKED: "key_blocked", Outcome.GRID_TIMEOUT: "grid_timeout", Outcome.NO_ICONS: "no_icons",
    Outcome.NO_KEY: "no_key",
}
_FINAL = {Outcome.NO_FOCUS, Outcome.LEFT_HIDEOUT, Outcome.DARK_SCREEN, Outcome.NO_KEY}


@dataclass(frozen=True)
class Capture:
    outcome: Outcome
    frame: np.ndarray | None = None
    attempts: int = 0  # Keypresses sent (open and close) across all attempts.
    tries: int = 0  # Attempts made (at most MAX_TRIES).
    timings: dict[str, float] = field(default_factory=dict)  # ms: playable, grid, stable, total
    blank_cells: int | None = None  # Occupied cells without art at the last check.
    reason: str | None = None  # Failure code (REASONS). None when a capture succeeds.
    # The grid appeared open in a frame from this return. Without `frame`, the inventory was
    # visible without a confirmed frame. A later reading cannot prove what was present on arrival.
    seen_open: bool = False
    # The grid opened by TrueDiv may have stayed open if focus was lost before closing. When resuming
    # capture, pass this as `ours` so only a grid opened by TrueDiv gets closed.
    left_open: bool = False
    timeout_diagnostics: dict[str, int | bool | str] = field(default_factory=dict)

    def __post_init__(self):
        if self.reason is None:
            object.__setattr__(self, "reason", REASONS.get(self.outcome))
        if self.frame is not None or self.outcome is Outcome.NO_ICONS:  # Present only when the grid is visible.
            object.__setattr__(self, "seen_open", True)

    def record(self) -> dict:
        """Attempt fields for capture_log (without the image)."""
        return {"outcome": self.outcome.name, "reason": self.reason, "attempts": self.attempts,
                "tries": self.tries, "timings": dict(self.timings), "blank_cells": self.blank_cells,
                "seen_open": self.seen_open, **self.timeout_diagnostics}


class InventoryWindow(Protocol):
    def focused_window(self, pid: int) -> int | None: ...
    def grab_grid(self, window: int) -> np.ndarray: ...
    def toggle(self, pid: int, window: int) -> bool: ...


class CaptureInterrupted(OSError):
    """A capture error carrying the input and visibility observed before the interruption."""

    def __init__(self, error: Exception, attempts: int, seen_open: bool) -> None:
        super().__init__(str(error))
        self.attempts = attempts
        self.seen_open = seen_open


class _Failure(Exception):
    def __init__(self, outcome: Outcome):
        self.outcome = outcome


class _Run:
    """State of a return: keypresses sent, whether TrueDiv owns the open grid, and timings."""

    def __init__(self, desktop: InventoryWindow, arrival: HideoutArrival, still_in_hideout: Callable[[], bool],
                 clock: Callable[[], float], sleep: Callable[[float], None], ours: bool = False):
        self.desktop, self.pid, self.still, self.clock, self.sleep = desktop, arrival.pid, still_in_hideout, clock, sleep
        self.started = clock()
        self.keys = 0
        self.ours = ours  # TrueDiv sent the open keypress and did not see the inventory close.
        # A keypress with no grid at all (open chat, another game window) would turn another keypress
        # into a letter in chat. The next attempt only waits for a delayed opening, without a keypress.
        self.unanswered = ours
        self.watched = False
        self.seen = False  # A frame from this return showed the grid open.
        self.diagnostics = GridDiagnostics()
        self.timings: dict[str, float] = {}
        self.blank: int | None = None

    def _ms(self, since: float) -> float:
        return round((self.clock() - since) * 1000, 1)

    def _open(self, frame: np.ndarray) -> bool:
        """`inventory_is_open`, also recording whether this return has shown the grid already (`Capture.seen_open`)."""
        visible = inventory_is_open(frame)
        self.seen = self.seen or visible
        self.diagnostics.observe(frame, visible, tooltip_cells)
        return visible

    def _check(self, window: int) -> None:
        """Fail with the correct reason if the area changed or the game lost focus."""
        if not self.still():
            raise _Failure(Outcome.LEFT_HIDEOUT)
        if self.desktop.focused_window(self.pid) != window:
            raise _Failure(Outcome.NO_FOCUS)

    def capture(self) -> Capture:
        outcome, frame, tries = Outcome.GRID_TIMEOUT, None, 0
        for tries in range(1, MAX_TRIES + 1):
            self.timings = {}
            try:
                outcome, frame = self._try()
                break
            except _Failure as failure:
                outcome = failure.outcome
            if outcome in _FINAL or tries == MAX_TRIES or (outcome is Outcome.GRID_TIMEOUT and (self.watched or self.seen)):
                break
            self.diagnostics = GridDiagnostics()
            self.sleep(RETRY_GAP)
        self.timings["total"] = self._ms(self.started)
        diagnostics = self.diagnostics.record() if outcome is Outcome.GRID_TIMEOUT else {}
        return Capture(outcome, frame, self.keys, tries, dict(self.timings), self.blank,
                       seen_open=self.seen, left_open=self.ours, timeout_diagnostics=diagnostics)

    def _try(self) -> tuple[Outcome, np.ndarray]:
        begin = self.clock()
        window, frame, visible = self._wait_playable()
        self.timings["playable"] = self._ms(begin)
        if not visible:
            self._check(window)
            frame = self.desktop.grab_grid(window)  # Check that it is closed right before sending the keypress.
            visible = self._open(frame)
        if not visible:
            if self.unanswered:
                self.watched = True
                raise _Failure(Outcome.GRID_TIMEOUT)
            if not getattr(self.desktop, "key_ready", True):  # The player has not confirmed the key. Nothing is sent.
                raise _Failure(Outcome.NO_KEY)
            if not self.desktop.toggle(self.pid, window):
                self._check(window)
                raise _Failure(Outcome.KEY_BLOCKED)
            self.keys += 1
            self.ours = True
            pressed = self.clock()
            frame = self._wait_grid(window)
            self.timings["grid"] = self._ms(pressed)
        else:
            self.timings["grid"] = 0.0
        opened = self.clock()
        try:
            frame = self._settle(window, frame)
        finally:
            self.timings["stable"] = self._ms(opened)
            closed = self._close(window)
        if closed is None:
            return Outcome.CAPTURED_OPEN, frame
        return (Outcome.CAPTURED if closed else Outcome.CAPTURED_LEFT_OPEN), frame

    def _wait_playable(self) -> tuple[int, np.ndarray, bool]:
        deadline = self.clock() + READY_TIMEOUT
        bright_since = still_since = previous = None
        while True:
            if not self.still():
                raise _Failure(Outcome.LEFT_HIDEOUT)
            window = self.desktop.focused_window(self.pid)
            frame = self.desktop.grab_grid(window) if window else None
            now = self.clock()
            if frame is not None and self._open(frame):
                return window, frame, True  # Opened by the user or opened late by the previous keypress.
            if frame is not None and frame.mean() > _DARK_LEVEL:
                current = signature(frame)
                if previous is None or float(np.abs(current - previous).mean()) > PLAYABLE_DELTA:
                    still_since = now
                bright_since = bright_since if bright_since is not None else now
                previous = current
                if now - still_since >= PLAYABLE_SECONDS or now - bright_since >= PLAYABLE_MAX:
                    return window, frame, False
            else:
                bright_since = still_since = previous = None
                if now >= deadline:
                    raise _Failure(Outcome.DARK_SCREEN if window else Outcome.NO_FOCUS)
            self.sleep(READY_POLL_SECONDS)

    def _wait_grid(self, window: int) -> np.ndarray:
        deadline = self.clock() + GRID_TIMEOUT
        while self.clock() < deadline:
            self._check(window)
            frame = self.desktop.grab_grid(window)
            if self._open(frame):
                return frame
            self.sleep(GRID_POLL_SECONDS)
        self.unanswered = True
        raise _Failure(Outcome.GRID_TIMEOUT)

    def _settle(self, window: int, frame: np.ndarray) -> np.ndarray:
        """Confirms a steady frame and gives the game time to draw item art."""
        started = self.clock()
        deadline = started + ICONS_TIMEOUT
        previous, still_since = frame, started
        while (remaining := deadline - self.clock()) > 0:
            self.sleep(min(STABLE_POLL_SECONDS, remaining))
            self._check(window)
            current = self.desktop.grab_grid(window)
            now = self.clock()
            visible = self._open(current)
            if not visible:  # Transition frame. Restart the timer.
                previous = None
                continue
            if previous is None or not same_picture(current, previous):
                still_since = now
            previous = current
            if now - still_since < STABLE_SECONDS:
                continue
            self.sleep(max(0.0, min(CONFIRM_SECONDS, deadline - self.clock())))
            self._check(window)
            again = self.desktop.grab_grid(window)
            visible = self._open(again)
            if visible and same_picture(again, current):
                settled = self._retry_art(window, again, deadline)
                if settled is not None:
                    return settled
                visible = False
            previous, still_since = again if visible else None, self.clock()
        raise _Failure(Outcome.GRID_TIMEOUT)  # No open grid stayed stable for capture.

    def _retry_art(self, window: int, frame: np.ndarray, deadline: float) -> np.ndarray | None:
        grabbed = self.clock()
        weak_deadline = min(deadline, grabbed + WEAK_ART_RETRIES * ART_RECAPTURE_SECONDS)
        quiet_since = grabbed
        previous_missing = None
        loading = False
        retries = 0
        while True:
            report = art_report(frame)
            self.blank = len(report.missing)
            strong = _strong_art_signal(report)
            loading = loading or strong
            if strong or (previous_missing is not None and self.blank < previous_missing):
                quiet_since = grabbed  # Wait while there is strong evidence or new icons keep appearing.
            previous_missing = self.blank
            cutoff = min(deadline, quiet_since + LOADING_QUIET_SECONDS) if loading else weak_deadline
            if report.ready or grabbed >= cutoff:
                return frame
            if not loading and tooltip_cells(frame):
                return frame  # The reader decides how to handle covered cells.
            next_grab = min(grabbed + ART_RECAPTURE_SECONDS, cutoff)
            self.sleep(max(0.0, next_grab - self.clock()))
            self._check(window)
            frame = self.desktop.grab_grid(window)
            grabbed = self.clock()
            if not self._open(frame):
                return None
            retries += 1
            if not loading and (retries >= WEAK_ART_RETRIES or grabbed >= cutoff):
                return frame  # At the limit, the reader can already evaluate the last frame.

    def _close(self, window: int) -> bool | None:
        """Closes the inventory TrueDiv opened. None means the grid was not opened by TrueDiv."""
        if not self.ours:
            self.diagnostics.close_reason = CloseReason.NOT_OWNED
            return None
        if not self.still():
            self.diagnostics.close_reason = CloseReason.LEFT_HIDEOUT
            return False
        if self.desktop.focused_window(self.pid) != window:
            self.diagnostics.close_reason = CloseReason.NO_FOCUS
            return False
        if not self._open(self.desktop.grab_grid(window)):
            self.diagnostics.close_reason = CloseReason.GRID_CLOSED
            return False  # It closed on its own. A keypress now would reopen it.
        if not self.desktop.toggle(self.pid, window):
            self.diagnostics.close_reason = CloseReason.KEY_BLOCKED
            return False
        self.keys += 1
        self.diagnostics.close_reason = CloseReason.KEY_SENT
        deadline = self.clock() + CLOSE_TIMEOUT
        while self.clock() < deadline:
            self.sleep(GRID_POLL_SECONDS)
            if not self._open(self.desktop.grab_grid(window)):
                self.ours = False
                return True
        return False  # The keypress was ignored. The grid is still open and still belongs to TrueDiv.


def capture_grid(
    desktop: InventoryWindow,
    arrival: HideoutArrival,
    still_in_hideout: Callable[[], bool],
    ours: bool = False,
    *,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> Capture:
    """`ours`: resuming a capture that left the grid opened by TrueDiv open (`Capture.left_open`)."""
    run = _Run(desktop, arrival, still_in_hideout, clock, sleep, ours)
    try:
        return run.capture()
    except (ScreenShotError, ValueError, OSError) as error:
        raise CaptureInterrupted(error, run.keys, run.seen) from error


def signature(frame: np.ndarray) -> np.ndarray:
    """Grayscale thumbnail for low-cost frame comparisons."""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    return cv2.resize(gray, (48, 20), interpolation=cv2.INTER_AREA).astype(np.float32)


def cell_delta(a: np.ndarray, b: np.ndarray) -> float:
    """Largest mean change across the 60 cells (12x5) of two `signature` thumbnails."""
    return float(np.abs(a - b).reshape(5, 4, 12, 4).mean(axis=(1, 3)).max())


def stack_delta(a: np.ndarray, b: np.ndarray) -> float:
    """Largest change in the top-left quadrant (stack) across the 60 cells."""
    return float(np.abs(a - b).reshape(5, 4, 12, 4)[:, :2, :, :2].max())


def same_picture(a: np.ndarray, b: np.ndarray, delta: float = STABLE_DELTA) -> bool:
    return cell_delta(signature(a), signature(b)) <= delta


def save_capture(
    frame: np.ndarray, arrival: HideoutArrival, reader: InventoryReader, output: Path,
    result: SnapshotResult | None = None,
) -> tuple[SnapshotResult, Path]:
    """Saves a PNG and JSON for the return. `result` is an existing reading (otherwise reads the entire grid)."""
    height, width = frame.shape[:2]
    result = result or reader.read(frame, GridRect(0, 0, width, height))
    now = datetime.now(UTC)
    stem = output / f"{now:%Y%m%dT%H%M%S_%fZ}_{arrival.map_seed}"
    ok, png = cv2.imencode(".png", frame)
    if not ok:
        raise OSError("Falha ao codificar a captura do inventário.")
    write_atomic(stem.with_suffix(".png"), png.tobytes())
    data = {"captured_at": now.isoformat(), **asdict(arrival), "inventory": asdict(result)}
    path = stem.with_suffix(".json")
    write_atomic(path, (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode())
    return result, path


if __name__ == "__main__":
    # Compatibility with the old command. The loop now lives in truediv.engine.
    from truediv.engine import main

    raise SystemExit(main())
