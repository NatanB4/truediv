"""Read a counter again after suppressing brighter artwork around its strokes."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from .stack_glyphs import Glyph
    from .vision import DigitMatch

RECHECK_ART = frozenset({
    "Chaos Orb", "Exalted Orb", "Vaal Orb", "Scroll of Wisdom", "Orb of Annulment",
    "Glassblower's Bauble", "Fenumus' Rune of Agony",
})


@dataclass(frozen=True, slots=True)
class _InkReading:
    count: int
    confirmed: bool
    score: float


def counter_digits_agree(quantity: int, glyphs: list[Glyph],
                         matches: dict[tuple[tuple[int, ...], bytes], DigitMatch], cell_height: int, *,
                         crowded_only: bool = False) -> bool:
    """Check every isolated glyph, or the crowded positions in the original artwork crop."""
    digits = str(quantity)
    if len(glyphs) != len(digits):
        return False
    min_height, max_height = round(cell_height * 0.10), round(cell_height * 0.23)
    for digit, glyph in zip(digits, glyphs):
        height, width = glyph.pixels.shape
        wide = width > height * (0.55 if digit == "1" else 1.0)
        if crowded_only and height < max_height and not wide:
            continue
        if not crowded_only and (not min_height <= height <= max_height or wide):
            return False
        template, correlation, neighbor, similarity = matches[(glyph.pixels.shape, glyph.pixels.tobytes())]
        if template != int(digit) or template != neighbor or correlation < 0.60 or similarity < 0.65:
            return False
    return True


def corroborate_counter(cell: np.ndarray, count: int | None,
                        read: Callable[[np.ndarray], tuple[int, bool, float]], *,
                        crowded: bool = False) -> int | None:
    """Count only glyphs supported in the top-left stack band."""
    h, w = cell.shape[:2]
    short = _read_ink(cell, round(h * 0.35), round(w * 0.44), read)
    if short and short.confirmed and (short.count == count or count is None and short.count < 10):
        return short.count
    wide = _read_ink(cell, round(h * 0.42), round(w * 0.45), read)
    if crowded:
        # Changing a count from the original crop requires both isolated crops to read the same number.
        if short and wide and short.confirmed and wide.confirmed and short.count == wide.count >= 10:
            return wide.count
        return count
    if short and wide and min(short.count, wide.count) >= 10 and short.count != wide.count:
        return count if count is not None and count in (short.count, wide.count) else None
    if short and short.confirmed and count is None:
        return short.count
    if wide and wide.confirmed and wide.count >= 10:
        agrees = short and short.confirmed and short.count == wide.count
        if count == 1 and agrees:
            return wide.count
        if wide.score >= 0.82 and (short is None or short.count == wide.count or wide.score >= short.score + 0.10):
            return wide.count
    if count == 1 and any(ink is not None and ink.count >= 10 for ink in (short, wide)):
        return None
    return count


def _read_ink(cell: np.ndarray, h: int, w: int,
              read: Callable[[np.ndarray], tuple[int, bool, float]]) -> _InkReading | None:
    corner = cell[:h, :w]
    ink = np.where(np.ptp(corner, axis=2) <= 35, corner.min(axis=2), 0)
    visible = ink[ink >= 20]
    if visible.size < 8:
        return None
    peak = float(np.percentile(visible, 95))
    if peak < 35:
        return None
    isolated = np.zeros_like(cell)
    isolated[:h, :w] = np.minimum(ink * (255.0 / peak), 255).astype(np.uint8)[:, :, None]
    count, confirmed, score = read(isolated)
    return _InkReading(count, confirmed, score) if confirmed or count >= 10 and score >= 0.64 else None
