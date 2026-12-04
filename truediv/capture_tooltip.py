"""Tooltip evidence for passing a grid with weak signs of missing art to the reader."""

import cv2
import numpy as np

from truediv.capture_art import _reference
from truediv.covered_read import COLS, ROWS, is_box
from truediv.layout import _visible_dividers
from truediv.unique_match import text_mask, tooltip_mask


def tooltip_cells(frame: np.ndarray) -> set[tuple[int, int]]:
    """Tooltip evidence from shortcut keys or from text covering a divider."""
    return _tooltip_cells(frame, occluding=False)


def covered_tooltip_cells(frame: np.ndarray) -> frozenset[tuple[int, int]]:
    """Cells where a tooltip box hides the grid after capture."""
    return frozenset(_tooltip_cells(frame, occluding=True))


def _tooltip_cells(frame: np.ndarray, *, occluding: bool) -> set[tuple[int, int]]:
    grid = _reference(frame)
    h, w = grid.shape[:2]
    ys = [round(r * h / ROWS) for r in range(ROWS + 1)]
    xs = [round(c * w / COLS) for c in range(COLS + 1)]
    keys = tooltip_mask(grid)
    text = text_mask(grid)
    covered, boxes = set(), set()
    for r in range(ROWS):
        for c in range(COLS):
            cell = np.s_[ys[r]:ys[r + 1], xs[c]:xs[c + 1]]
            has_keys = keys[cell].any()
            if has_keys and not occluding:
                covered.add((r, c))
            elif (has_keys or text[cell].any()) and is_box(grid, (r, c)) and (
                    not occluding or _box_surface(grid[cell], text[cell] | keys[cell])):
                boxes.add((r, c))
    if len(boxes) < 2:
        return covered
    gray = cv2.cvtColor(grid, cv2.COLOR_BGR2GRAY).astype(np.int16)
    for r, c in boxes:
        for dr, dc in ((0, 1), (1, 0)):
            if (r + dr, c + dc) not in boxes:
                continue
            pair = gray[ys[r]:ys[r + dr + 1], xs[c]:xs[c + dc + 1]]
            pair = pair if dc else pair.T
            if occluding:
                crossing = pair[:, pair.shape[1] // 2 - 3:pair.shape[1] // 2 + 4]
                if np.mean(np.max(crossing, axis=1) <= 55) < 0.43:
                    continue  # Art or border visible between the two cells.
            if not _visible_dividers(pair, 2, 4, 3, 12, 0.45):
                covered.update(((r, c), (r + dr, c + dc)))
    return covered


def _box_surface(cell: np.ndarray, evidence: np.ndarray) -> bool:
    """Requires the box's dark background in the cell and preserves any orange outlines that are still visible."""
    if evidence[4:-4, 4:-4].mean() < 0.04:
        return False
    blue, green, red = cell.astype(np.int16).transpose(2, 0, 1)
    orange = (red >= 100) & (red - green >= 15) & (green - blue >= 12)
    for edge in (orange[:8, :], orange[-8:, :], orange[:, :8].T, orange[:, -8:].T):
        if edge.mean(axis=1).max() >= 0.48:
            return False
    core = cell[4:-4, 4:-4].astype(np.int16)
    dark = (core.max(axis=2) <= 55) & (np.ptp(core, axis=2) <= 12)
    return bool(dark.mean() >= 0.55)
