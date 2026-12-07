"""Read a counter again after suppressing brighter artwork around its strokes."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, NamedTuple

import numpy as np

if TYPE_CHECKING:
    from .stack_glyphs import Glyph
    from .vision import DigitMatch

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
    require_corroboration: bool = False,
) -> int | None:
    """Use agreeing reads. A lone strong vote needs the original when corroboration is required."""
    votes = Counter(ink.count for ink in readings if ink and ink.confirmed)
    if not votes:
        return None
    (count, support), *others = votes.most_common()
    if support >= 2 and (not others or support > others[0][1]):
        return count
    if not others and (original == count or (original is None and not require_corroboration)):
        for index, ink in enumerate(readings):
            if ink and ink.confirmed and ink.score >= STRONG_COUNTER and (validate is None or validate(index)):
                return count
    return None


def counter_digits_agree(quantity: int, glyphs: list[Glyph],
                         matches: dict[tuple[tuple[int, ...], bytes], DigitMatch], cell_height: int, *,
                         narrow: Callable[[np.ndarray], DigitMatch | None] | None = None) -> bool:
    """Check the shape and classification of every digit in the counter."""
    digits = str(quantity)
    if len(glyphs) != len(digits):
        return False
    min_height, max_height = round(cell_height * 0.10), round(cell_height * 0.23)
    for digit, glyph in zip(digits, glyphs):
        height, width = glyph.pixels.shape
        wide = width > height * (0.55 if digit == "1" else 1.0)
        if not min_height <= height <= max_height:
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


def corroborate_counter(cell: np.ndarray, count: int | None,
                        read: Callable[[np.ndarray], tuple[int, bool, float]], *,
                        crowded: bool = False, require_corroboration: bool = False,
                        original_score: float = 0.0) -> int | None:
    """Count only glyphs supported in the top-left stack band."""
    short, wide = counter_crops(cell, read)
    if count in (None, 1) and short and wide and short.count == wide.count == 1 and (short.confirmed or wide.confirmed):
        return 1
    proposed = agreed_counter((short, wide), original=count, require_corroboration=require_corroboration)
    if proposed is None and original_score >= STRONG_COUNTER:
        strong = {ink.count for ink in (short, wide) if ink and (ink.confirmed or ink.score >= STRONG_COUNTER)}
        if strong == {count}:
            return count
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


def counter_prefix(cell: np.ndarray, read: Callable) -> CounterReading | None:
    """Read the leftmost strokes without artwork joined to later digits."""
    h, w = cell.shape[:2]
    return _read_ink(cell, round(h * 0.42), round(w * 0.34), read)


def contrast_counter(cell: np.ndarray, read: Callable) -> CounterReading | None:
    """Check the entire counter band for ink as bright as its leading strokes."""
    h, w = cell.shape[:2]
    band = cell[:round(h * 0.45), :round(w * 0.73)].astype(np.int16)
    ink = np.where(np.ptp(band, axis=2) <= 35, band.min(axis=2), 0)
    leading = ink[:, :round(w * 0.24)]
    if np.count_nonzero(leading >= 35) < 8:
        return None
    cutoff = max(35, round(float(np.percentile(leading, 95)) * 0.95))
    tint = band[:, :, :2] - band[:, :, 2:]
    leading_tint = tint[:, :leading.shape[1]][leading >= cutoff]
    if leading_tint.size == 0:
        return None
    same_tint = (np.abs(tint - np.median(leading_tint, axis=0)) <= 3).all(axis=2)
    # The standard OCR crop can cut through a glyph in a small cell. Pad the
    # view to keep its full baseline without interpolating the original ink.
    isolated = np.zeros((round(h * 1.15), w, 3), dtype=np.uint8)
    isolated[:band.shape[0], :band.shape[1]] = ((ink >= cutoff) & same_tint)[:, :, None] * np.uint8(255)
    count, confirmed, score = read(isolated)
    return CounterReading(count, confirmed, score) if confirmed else None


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
