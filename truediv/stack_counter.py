"""Read a counter again after suppressing brighter artwork around its strokes."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, NamedTuple

import cv2
import numpy as np

from .stack_glyphs import _extract_glyphs

if TYPE_CHECKING:
    from .stack_glyphs import Glyph
    from .vision import DigitMatch, VisionConfig

RECHECK_ART = frozenset({
    "Chaos Orb", "Exalted Orb", "Vaal Orb", "Scroll of Wisdom", "Orb of Annulment",
    "Glassblower's Bauble", "Fenumus' Rune of Agony",
})
STRONG_COUNTER = 0.85


class CounterReading(NamedTuple):
    count: int
    confirmed: bool
    score: float


def agreed_counter(
    readings: Sequence[CounterReading | None], *, original: int | None = None,
    validate: Callable[[int], bool] | None = None,
) -> int | None:
    """A lone strong vote can confirm an existing count or fill in a missing count."""
    votes = Counter(ink.count for ink in readings if ink and ink.confirmed)
    if not votes:
        return None
    (count, support), *others = votes.most_common()
    if support >= 2 and (not others or support > others[0][1]):
        return count
    if not others and original in (None, count):
        for index, ink in enumerate(readings):
            if ink and ink.confirmed and ink.score >= STRONG_COUNTER and (validate is None or validate(index)):
                return count
    return None


def counter_digits_agree(quantity: int, glyphs: list[Glyph],
                         matches: dict[tuple[tuple[int, ...], bytes], DigitMatch], cell_height: int, *,
                         crowded_only: bool = False,
                         narrow: Callable[[np.ndarray], DigitMatch | None] | None = None) -> bool:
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
        if not crowded_only and not min_height <= height <= max_height:
            return False
        match = matches[(glyph.pixels.shape, glyph.pixels.tobytes())]
        if wide or not _agrees(int(digit), match):
            reduced = narrow(glyph.pixels) if narrow is not None else None
            if reduced is None or not _agrees(int(digit), reduced):
                return False
    return True


def _agrees(digit: int, match: DigitMatch) -> bool:
    template, correlation, neighbor, similarity = match
    if template == neighbor == digit and correlation >= 0.60 and similarity >= 0.65:
        return True
    # At high capture resolutions the local exemplars can be decisive even when the template is soft.
    return neighbor == digit and similarity >= 0.90 and similarity - correlation >= 0.20


def closed_eight(cell: np.ndarray, config: VisionConfig) -> int | None:
    """A wide eight can match zero when OCR loses its thin middle stroke."""
    h, w = cell.shape[:2]
    y, x = round(h * 0.4), round(w * 0.45)
    corner = cell[:y, :x]
    ink = np.zeros_like(cell)
    ink[:y, :x] = np.where(np.ptp(corner, axis=2) <= 35, corner.min(axis=2), 0)[:, :, None]
    first = None
    for cutoff in (config.digit_threshold - 40, config.digit_threshold - 20):
        glyphs, _, _ = _extract_glyphs(ink, config, threshold=cutoff)
        if len(glyphs) != 1:
            return None
        glyph = glyphs[0]
        h, w = glyph.mask.shape
        if glyph.right == x or not (0.13 <= h / cell.shape[0] <= 0.23 and 0.60 <= w / h <= 1.0):
            return None
        inverse = np.pad(~glyph.mask, 1, constant_values=True).astype(np.uint8)
        n, labels, stats, centers = cv2.connectedComponentsWithStats(inverse, connectivity=4)
        holes = [i for i in range(1, n) if i != labels[0, 0] and stats[i, cv2.CC_STAT_AREA] >= 3]
        if len(holes) != 2:
            return None
        upper, lower = sorted(centers[holes], key=lambda center: center[1])
        if lower[1] - upper[1] < h * 0.30 or abs(lower[0] - upper[0]) > w * 0.25:
            return None
        if first is not None and (abs(first.x - glyph.x) > 1 or abs(first.y - glyph.y) > 1):
            return None
        first = glyph
    return 8


def corroborate_counter(cell: np.ndarray, count: int | None,
                        read: Callable[[np.ndarray], tuple[int, bool, float]], *,
                        crowded: bool = False) -> int | None:
    """Count only glyphs supported in the top-left stack band."""
    short, wide = counter_crops(cell, read)
    if count in (None, 1) and short and wide and short.count == wide.count == 1 and (short.confirmed or wide.confirmed):
        return 1
    proposed = agreed_counter((short, wide), original=count)
    if crowded or proposed is not None or any(ink and ink.confirmed and ink.count != count for ink in (short, wide)):
        return proposed
    if count == 1 and any(ink is not None and ink.count >= 10 for ink in (short, wide)):
        return None
    return count


def counter_crops(
    cell: np.ndarray, read: Callable, *, require_strong_first: bool = False,
) -> tuple[CounterReading | None, CounterReading | None]:
    h, w = cell.shape[:2]
    short = _read_ink(cell, round(h * 0.35), round(w * 0.44), read)
    if require_strong_first and (short is None or not short.confirmed or short.count < 10 or short.score < STRONG_COUNTER):
        return short, None
    return short, _read_ink(cell, round(h * 0.42), round(w * 0.45), read)


def _read_ink(cell: np.ndarray, h: int, w: int,
              read: Callable[[np.ndarray], tuple[int, bool, float]]) -> CounterReading | None:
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
    return CounterReading(count, confirmed, score) if confirmed or score >= (0.50 if count == 1 else 0.64) else None
