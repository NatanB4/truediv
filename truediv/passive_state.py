"""What passive Hideout reading (engine_capture.py) keeps from one check to the next."""

from dataclasses import dataclass, field

import numpy as np


@dataclass
class _Passive:
    next_check: float = 0.0
    last_read: float = 0.0
    signature: np.ndarray | None = None  # From the raw frame of the most recent reading.
    read_signature: np.ndarray | None = None  # From the last reading, with covered cells recovered.
    previous: np.ndarray | None = None  # From the previous check, to require a stable image.
    previous_flat: frozenset = frozenset()  # Cells without art in the previous check (icons still loading).
    partial: np.ndarray | None = None  # Grid of the last partial reading. Reread once when still.
    steady: np.ndarray | None = None  # Last still grid seen while open (for detecting a change).
    steady_flat: frozenset = frozenset()
    last_frame: np.ndarray | None = None  # Last open frame differing from the reading, still unread.
    last_stable: bool = False  # Two identical checks confirmed this frame.
    quiet_until: float = 0.0  # Closure of the inventory TrueDiv opened.
    fade_since: float | None = None  # First dimmed frame in this sequence.
    unready: np.ndarray | None = None  # Last still frame that failed the icon test.
    # Grid before a jump between two checks with the same cells lacking art (item moved, taken from the
    # stash, or tooltip appeared). With a pending return, the jump is confirmed as a change
    # on the next still grid unless the difference remains only under cells without art.
    jump_from: np.ndarray | None = None
    jump_hidden: frozenset = frozenset()  # Cells under the tooltip in the frame before the jump.
    hand_jump: bool = False  # Local jump (a few cells) since the last still grid.
    last_sig: np.ndarray | None = None  # Thumbnail of `last_frame`.
    # Occupied (tinted) cells in the last reading. Only those may be carried from under a tooltip. A cell
    # that was empty and now appears without art is a new item covered by a tooltip, rather than just the tooltip.
    read_busy: frozenset = frozenset()
    read_art: dict[tuple[int, int], tuple[int, bool, bool]] = field(default_factory=dict)
    unready_hidden: tuple = ()  # Artless cells in the last still frame that did not pass.
    touched: frozenset = frozenset()  # Cells actually changed since the last reading.
    previous_frame: np.ndarray | None = None  # Frame from the previous check (tooltip box at the jump).
    read_pieces: list | None = None  # Pieces with positions from the last complete reading.
    last_wait: float = 0.0  # Last `event=wait` line in capture_log.
    wait_reason: str | None = None
    equal_tries: int = 0  # Rereads of a grid that still matches the last reading while the baseline is dirty.
    # Still grid seen on this opening without a full read (tooltip, loading icons, or partial read). With a
    # pending return and no image, closing like this ends recovery and leaves the entry unread.
    unread_sight: bool = False
    first_frame: np.ndarray | None = None  # First view of the grid since the return or last complete reading.
    blind: int = 0  # Consecutive checks without a screenshot.
    watched: float = 0.0  # Last check that saw the screen or found the game unfocused.
