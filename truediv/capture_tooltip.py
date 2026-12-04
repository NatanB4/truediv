"""Evidência de tooltip para encaminhar ao leitor uma grade com sinal fraco de arte ausente."""

import cv2
import numpy as np

from truediv.capture_art import _reference
from truediv.covered_read import COLS, ROWS, is_box
from truediv.layout import _visible_dividers
from truediv.unique_match import text_mask, tooltip_mask


def tooltip_cells(frame: np.ndarray) -> set[tuple[int, int]]:
    """Evidência de tooltip pelas teclas de atalho ou pelo texto que cobre uma divisória."""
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
            if keys[cell].any():
                covered.add((r, c))
            elif text[cell].any() and is_box(grid, (r, c)):
                boxes.add((r, c))
    if len(boxes) < 2:
        return covered
    gray = cv2.cvtColor(grid, cv2.COLOR_BGR2GRAY).astype(np.int16)
    for r, c in boxes:
        for dr, dc in ((0, 1), (1, 0)):
            if (r + dr, c + dc) not in boxes:
                continue
            pair = gray[ys[r]:ys[r + dr + 1], xs[c]:xs[c + dc + 1]]
            if not _visible_dividers(pair if dc else pair.T, 2, 4, 3, 12, 0.45):
                covered.update(((r, c), (r + dr, c + dc)))
    return covered
