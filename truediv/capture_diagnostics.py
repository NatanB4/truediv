"""Track grid visibility and tooltip evidence for one capture attempt."""

from collections.abc import Callable
from enum import StrEnum

import numpy as np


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
        self._examined = 0
        self._visible = 0
        self._tooltip_seen = False
        self._last_visible = False
        self.close_reason = CloseReason.NOT_ATTEMPTED

    def observe(self, frame: np.ndarray, visible: bool,
                tooltip_cells: Callable[[np.ndarray], set[tuple[int, int]]]) -> None:
        self._examined += 1
        self._visible += int(visible)
        self._tooltip_seen = self._tooltip_seen or bool(tooltip_cells(frame))
        self._last_visible = bool(visible)

    def record(self) -> dict[str, int | bool | str]:
        return {"frames_examined": self._examined, "frames_grid_visible": self._visible,
                "tooltip_seen": self._tooltip_seen,
                "last_frame_grid_visible": self._last_visible, "close_reason": self.close_reason.value}
