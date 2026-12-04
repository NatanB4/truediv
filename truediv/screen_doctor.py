"""Why TrueDiv cannot see the game: D3 from the 28/11 audit. Queries only, without guessing.

False alarms are defects too. Report a reason only when both the fact and the effect were observed.
- `black_screen`: the game is focused and the player is in the Hideout **for this game process** (the caller ensures its
  Hideout entry line came from that process), and capture is **entirely** black (each pixel across the whole window
  is zero, verified at the end) for `BLACK_SECONDS` straight. A dark screen, fade, or loading has at least a lit pixel or lasts less time.
- `exclusive_fullscreen`: same conditions, and Windows reports a program in exclusive fullscreen.

The notice clears when the image returns, the game closes or changes process, or black has not been observed for
`STALE_SECONDS` (player outside the Hideout or in another window). After that it is shown only if seen again.

No notice for cases we cannot safely distinguish: HDR (no reading fails for this alone,
since an unknown item gives the same "unread"), game running as administrator (would require querying the game process token),
or exclusive fullscreen returning a **frozen** image instead of black.
"""

from enum import StrEnum
import time
from typing import Callable

import numpy as np

from truediv.messages import EMPTY_MESSAGE, message_text
BLACK_SECONDS = 5.0
BLACK_GAP = 1.0  # If the screen has not been seen for longer than this (game unfocused), restart the count.
STALE_SECONDS = 120.0


class Problem(StrEnum):
    EXCLUSIVE = "exclusive_fullscreen"
    BLACK = "black_screen"


PROBLEMS = {
    Problem.EXCLUSIVE: message_text("engine.screen.exclusive"),
    Problem.BLACK: message_text("engine.screen.black"),
}


def is_black(frame: np.ndarray) -> bool:
    """Entirely zero. Sampling 1 in 64 pixels covers the normal case without scanning the image."""
    return not frame[::8, ::8].any() and not frame.any()


class ScreenDoctor:
    """`state.health.screen`. `desktop` (windows_capture.py) handles queries, with missing answers treated as unknown.
    `notify` displays the reason to the player. `retract` removes that text when the reason clears."""

    def __init__(self, notify: Callable[[str], None] = lambda text: None, mono: Callable[[], float] = time.monotonic,
                 retract: Callable[[str], None] = lambda text: None) -> None:
        self.notify, self.mono, self.retract = notify, mono, retract
        self.problem: Problem | None = None
        self._black_since: float | None = None
        self._black_seen = 0.0
        self._pid: int | None = None
        self._told: set[Problem] = set()

    def _over(self) -> None:
        self._black_since = None
        if self.problem is not None:
            text, self.problem = PROBLEMS[self.problem], None
            self.retract(text)

    def frame(self, desktop, window: int, frame: np.ndarray) -> None:
        """Frame grabbed with the game focused in the Hideout (passive reading every 0.1 s)."""
        now = self.mono()
        if not is_black(frame):
            self._over()
            return
        if self._black_since is None or now - self._black_seen > BLACK_GAP:
            self._black_since = now
        self._black_seen = now
        if now - self._black_since < BLACK_SECONDS or self.problem is not None:
            return
        if getattr(desktop, "window_black", lambda window: None)(window) is not True:
            self._black_since = None  # Only the grid region is black. This comes from the scene instead of the capture.
            return
        exclusive = getattr(desktop, "exclusive_fullscreen", lambda: None)()
        self.problem = Problem.EXCLUSIVE if exclusive else Problem.BLACK
        if self.problem not in self._told:  # If it flickers, report once. After that it stays in the state.
            self._told.add(self.problem)
            self.notify(PROBLEMS[self.problem])

    def check(self, pid: int | None, running: bool | None) -> None:
        """Loop iteration: the reason clears if the game closes, the process changes, or it stops being observed."""
        gone = pid != self._pid or running is False
        if gone or (self.problem is not None and self.mono() - self._black_seen > STALE_SECONDS):
            self._pid = pid
            self._told.clear()
            self._over()

    def payload(self) -> dict:
        return {"problem": self.problem.value if self.problem else None,
                **(PROBLEMS[self.problem].fields if self.problem else EMPTY_MESSAGE)}
