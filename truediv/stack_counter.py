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


def contrast_counter(
    cell: np.ndarray, count: int, read: Callable, *, faint_tail: bool = False, prefix_only: bool = False,
) -> tuple[CounterReading | None, np.ndarray | None]:
    """Read bright counter ink and flag visible strokes that contradict the candidate."""
    h, w = cell.shape[:2]
    band = cell[:round(h * 0.45), :round(w * 0.73)].astype(np.int16)
    ink = np.where(np.ptp(band, axis=2) <= 35, band.min(axis=2), 0)
    leading = ink[:, :round(w * 0.24)]
    if np.count_nonzero(leading >= 35) < 8:
        return None, None
    cutoff = max(35, round(float(np.percentile(leading, 95)) * 0.95))
    tint = band[:, :, :2] - band[:, :, 2:]
    leading_tint = tint[:, :leading.shape[1]][leading >= cutoff]
    if leading_tint.size == 0:
        return None, None
    tint_distance = np.abs(tint - np.median(leading_tint, axis=0)).max(axis=2)
    # The standard OCR crop can cut through a glyph in a small cell. Pad the
    # view to keep its full baseline without interpolating the original ink.
    mask = (ink >= cutoff) & (tint_distance <= 3)
    if prefix_only and len(_stroke_spans(mask)) < 2:
        return None, None
    isolated = counter_view(cell, blank=True)
    isolated[:band.shape[0], :band.shape[1]] = mask[:, :, None] * np.uint8(255)
    observed = CounterReading(*read(isolated))
    observed = observed if observed.confirmed else None
    if prefix_only:
        return observed, None
    conflict = _conflicting_counter_ink(mask, count, isolated, read if observed is None else None)
    if conflict is None and faint_tail and 1 < count < 10 and observed and observed.count == count:
        spans = _stroke_spans(mask)
        if len(spans) == 1:
            right = spans[0, 1]
            # A faded digit blends with the artwork and acquires some of its tint.
            # Widen the mask only after the bright leading digit.
            mask[:, right + 1:] |= (
                (ink[:, right + 1:] >= max(35, round(cutoff * 0.55))) & (tint_distance[:, right + 1:] <= 21)
            )
            conflict = _conflicting_counter_ink(mask, count, isolated, None)
    return observed, conflict


def counter_view(cell: np.ndarray, *, blank: bool = False) -> np.ndarray:
    """Keep the full counter baseline in the OCR crop without scaling the glyphs."""
    h, w = cell.shape[:2]
    view = np.zeros((round(h * 1.15), w, 3), dtype=np.uint8)
    if not blank:
        view[:h] = cell
    return view


def _stroke_spans(mask: np.ndarray) -> np.ndarray:
    # A single stray pixel can join two glyphs in connected-component OCR.
    return np.flatnonzero(np.diff(np.r_[False, mask.sum(axis=0) >= 2, False])).reshape(-1, 2)


def _conflicting_counter_ink(
    mask: np.ndarray, count: int, isolated: np.ndarray, read: Callable | None,
) -> np.ndarray | None:
    spans = _stroke_spans(mask)
    if not len(spans):
        return None
    left, right = spans[0]
    if left > round(mask.shape[1] * 0.20) or right - left < 2:
        return None
    rows = np.flatnonzero(mask[:, left:right].any(axis=1))
    top, bottom = rows[0], rows[-1] + 1
    height = bottom - top
    if top > mask.shape[0] // 2 or not round(mask.shape[0] * 0.20) <= height <= round(mask.shape[0] * 0.56):
        return None

    # Read only strokes sharing the first glyph's baseline. A highlight above
    # a later digit can join it to the artwork and defeat the full-band OCR.
    band = mask[top:bottom]
    aligned = []
    last = left
    for left, right in _stroke_spans(band):
        if left - last > max(3, round(mask.shape[1] * 0.10)):
            break
        rows = np.flatnonzero(band[:, left:right].any(axis=1))
        if right - left >= 2 and rows[0] <= 1 and rows[-1] >= height - 2:
            aligned.append((left, right))
            last = right
    digits = str(count)
    if not aligned:
        return None
    conflicting = len(aligned) > len(digits)
    if len(aligned) == len(digits):
        conflicting = any(digit == "1" and right - left >= height * 0.54
                          for digit, (left, right) in zip(digits, aligned))
    elif len(aligned) < len(digits):
        # Fused ink can hide the boundary with a supposed trailing stem.
        conflicting = digits.endswith("1") and aligned[-1][1] - aligned[-1][0] > 1.5 * height
    reread = read is not None and not conflicting and len(aligned) == len(digits)
    if not conflicting and not reread:
        return None
    isolated.fill(0)
    for left, right in aligned:
        isolated[top:bottom, left:right] = band[:, left:right, None] * np.uint8(255)
    if reread:
        observed = CounterReading(*read(isolated))
        conflicting = observed.confirmed and observed.count != count and len(str(observed.count)) == len(digits)
    return isolated[:mask.shape[0], :mask.shape[1], 0] != 0 if conflicting else None


def counter_ink_covered(ink: np.ndarray, glyphs: list[Glyph]) -> bool:
    """A full original read can explain bright fragments belonging to one glyph."""
    remaining = ink.copy()
    height, width = ink.shape
    for glyph in glyphs:
        bottom, right = min(height, glyph.bottom), min(width, glyph.right)
        if bottom > glyph.y and right > glyph.x:
            remaining[glyph.y:bottom, glyph.x:right] &= ~glyph.mask[:bottom - glyph.y, :right - glyph.x]
    return not np.any(remaining.sum(axis=0) >= 2)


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
