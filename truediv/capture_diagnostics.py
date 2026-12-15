"""Evidence retained until a capture ends, with only counts and codes serialized."""

from collections.abc import Callable
from enum import StrEnum

import numpy as np

from truediv.capture_art import _reference


class CloseReason(StrEnum):
    NOT_ATTEMPTED = "not_attempted"
    NOT_OWNED = "not_owned"
    LEFT_HIDEOUT = "left_hideout"
    NO_FOCUS = "no_focus"
    GRID_CLOSED = "grid_closed"
    KEY_BLOCKED = "key_blocked"
    KEY_SENT = "key_sent"


class GridDiagnostics:
    def __init__(self) -> None:
        self._frames: list[np.ndarray] = []
        self._visible = 0
        self._last_visible = False
        self.close_reason = CloseReason.NOT_ATTEMPTED

    def observe(self, frame: np.ndarray, visible: bool) -> None:
        # Only keep the tooltip detector's reference resolution during the bounded capture.
        # Evaluate tooltips after timeout, outside the settling and closing loops.
        self._frames.append(_reference(frame))
        self._visible += int(visible)
        self._last_visible = visible

    def record(self, tooltip_cells: Callable[[np.ndarray], set[tuple[int, int]]]) -> dict[str, int | bool | str]:
        return {"frames_examined": len(self._frames), "frames_grid_visible": self._visible,
                "tooltip_seen": any(tooltip_cells(frame) for frame in self._frames),
                "last_frame_grid_visible": self._last_visible, "close_reason": self.close_reason.value}
