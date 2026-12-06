"""Segmentation of digits in the cell corner."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Iterator

import cv2
import numpy as np

from truediv.stack_tint import MAX_TINT_SPREAD, MAX_WARM_TINT, warm_tint

# Strip at the top of the cell that never has a number. In correct readings from development sets
# (2000+ stack cells), the top of the number lies at >= 0.038 of cell height (2 px in 52) and never
# touches the edge. External text (tooltip or item name from the row above) reaches down to ~0.058 (3 rows
# in 52 px. Scroll of Wisdom "40" read as 4 in the measurement sample, with the 0 joined to text). Cutoff at 0.06.
TOP_OVERLAY_FRAC = 0.06
MIN_HEIGHT_RATIO = 0.76  # Glyph after the first (_same_number).
MIN_WIDTH_RATIO = 0.15  # Glyph width / height (_same_number).

if TYPE_CHECKING:
    from truediv.vision import VisionConfig


def _gray_and_spread(corner: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    blue, green, red = cv2.split(corner)
    spread = cv2.subtract(cv2.max(cv2.max(blue, green), red), cv2.min(cv2.min(blue, green), red))
    return cv2.cvtColor(corner, cv2.COLOR_BGR2GRAY), spread


class CornerPlanes:
    """Corner grayscale and saturation, computed once and cropped for each _read_stack threshold attempt
    (previously each attempt recomputed both within its own crop). These are per-pixel operations, so a crop from the
    whole corner matches the calculation on the smaller crop and the result is identical."""

    def __init__(self, cell_bgr: np.ndarray) -> None:
        self.cell = cell_bgr
        self.gray = self.sat = None

    def get(self, roi_h: int, roi_w: int) -> tuple[np.ndarray, np.ndarray]:
        if self.gray is None or roi_h > self.gray.shape[0] or roi_w > self.gray.shape[1]:
            ch, cw = self.cell.shape[:2]  # Compute the largest corner that any attempt needs at once (up to 0.5 x 0.95).
            h, w = max(roi_h, round(ch * 0.5)), max(roi_w, round(cw * 0.95))
            corner = np.ascontiguousarray(self.cell[:h, :w])
            self.gray, self.sat = _gray_and_spread(corner)
        return self.gray[:roi_h, :roi_w], self.sat[:roi_h, :roi_w]


def _digit_slices(
    comp_mask: np.ndarray,
    n_parts: int,
) -> list[tuple[slice, slice]]:
    """Splits a component into exactly n_parts chunks at its N-1 deepest valleys."""
    if n_parts <= 1:
        return [(slice(None), slice(None))]
    _, cw = comp_mask.shape
    if cw < n_parts:
        return []

    col_counts = comp_mask.sum(axis=0).astype(np.int32)
    targets = [round(i * cw / n_parts) for i in range(1, n_parts)]
    min_sep = max(1, cw // (n_parts * 2))

    candidates = sorted(
        range(min_sep, cw - min_sep + 1),
        key=lambda c: (int(col_counts[c]), min(abs(c - t) for t in targets)),
    )
    chosen: list[int] = []
    for c in candidates:
        if all(abs(c - prev) >= min_sep for prev in chosen):
            chosen.append(c)
            if len(chosen) == n_parts - 1:
                break

    cuts = sorted(chosen) if len(chosen) == n_parts - 1 else targets
    splits = [0, *cuts, cw]
    parts = []
    for s0, s1 in zip(splits, splits[1:]):
        ys, xs = np.nonzero(comp_mask[:, s0:s1])
        if len(ys) > 0:
            rows = slice(int(ys.min()), int(ys.max()) + 1)
            cols = slice(s0 + int(xs.min()), s0 + int(xs.max()) + 1)
            parts.append((rows, cols))
        else:
            parts.append((slice(None), slice(s0, s1)))
    return parts


def _split_into_n_parts(comp_gray: np.ndarray, comp_mask: np.ndarray, n_parts: int) -> list[np.ndarray]:
    return [comp_gray[patch] for patch in _digit_slices(comp_mask, n_parts)]


@dataclass(frozen=True, slots=True)
class Glyph:
    x: int
    y: int
    pixels: np.ndarray
    mask: np.ndarray
    tint: float = 0.0  # Mean (R - B) of the component (stack_tint.py).

    @property
    def right(self) -> int:
        return self.x + self.pixels.shape[1]

    @property
    def bottom(self) -> int:
        return self.y + self.pixels.shape[0]


def _split_wide_component(
    glyph: Glyph,
    min_h: int,
    ref_digit_width: float | None = None,
    ref_digit_height: float | None = None,
) -> list[Glyph]:
    """Splits wide components (touching digits) using mean template width."""
    ch, cw = glyph.pixels.shape
    if ref_digit_width is not None and ref_digit_width > 0:
        scale = (ch / ref_digit_height) if (ref_digit_height and ref_digit_height > 0) else 1.0
        ref_w = ref_digit_width * scale
    else:
        ref_w = ch * 0.72

    if cw <= ref_w * 1.50:
        return [glyph]
    if cw > ref_w * 5.2:
        return []

    n_parts = max(2, min(5, round(cw / max(1.0, ref_w))))
    parts = []
    for ys, xs in _digit_slices(glyph.mask, n_parts):
        pixels = glyph.pixels[ys, xs]
        if pixels.shape[0] >= min_h and pixels.shape[1] >= 2:
            x, y = glyph.x + (xs.start or 0), glyph.y + (ys.start or 0)
            parts.append(Glyph(x, y, pixels, glyph.mask[ys, xs]))
    return parts


def _cut_top_overlay(binary: np.ndarray, labels: np.ndarray, cell_h: int) -> tuple[int, np.ndarray, np.ndarray]:
    """Removes the top strip (TOP_OVERLAY_FRAC) from components touching the top edge, then labels again.
    The number never touches the edge. External text does, and the digit attached to it is freed."""
    cut = max(1, round(cell_h * TOP_OVERLAY_FRAC))
    touching = np.zeros(int(labels.max()) + 1, bool)  # Lookup by label, cheaper than np.isin (~15 µs).
    touching[labels[0]] = True
    touching[0] = False
    binary[:cut][touching[labels[:cut]]] = 0
    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(binary, connectivity=8)
    return num_labels, labels, stats


def _same_number(glyph: Glyph, first: Glyph) -> bool:
    """Does the aligned glyph after the first belong to the same number? In ~991 correct readings of 2+ digits
    from development sets (measurement samples):
    - Color: (R - B) within -15.2..+10.5 of the first (Tul's Catalyst art read as "1": -45) -> MAX_TINT_SPREAD.
    - Height: >= 0.818 of the first (art stroke after a "1" in the measurement sample: 0.70) -> cutoff 0.76.
    - Width: valid "1" at least 0.167 of glyph height (Tul's Catalyst art stroke: 0.13) -> cutoff 0.15."""
    h, w = glyph.pixels.shape
    return (
        abs(glyph.tint - first.tint) < MAX_TINT_SPREAD
        and h >= MIN_HEIGHT_RATIO * first.pixels.shape[0]
        and w >= MIN_WIDTH_RATIO * h
    )


def _extract_glyphs(
    cell_bgr: np.ndarray,
    config: VisionConfig,
    *,
    threshold: int | None = None,
    height_fraction: float | None = None,
    width_fraction: float | None = None,
    planes: CornerPlanes | None = None,
) -> tuple[list[Glyph], int, tuple[int, int]]:
    """Returns aligned components, minimum height, and crop dimensions.
    `planes`: precomputed grayscale and saturation for this cell's corner (CornerPlanes)."""
    h, w = cell_bgr.shape[:2]
    default_roi_h = max(4, round(h * config.stack_roi_height_frac))
    roi_h = default_roi_h if height_fraction is None else max(4, round(h * height_fraction))
    roi_w = max(4, round(w * (config.stack_roi_width_frac if width_fraction is None else width_fraction)))
    if planes is None:
        roi_bgr = np.ascontiguousarray(cell_bgr[:roi_h, :roi_w])
        roi_gray, roi_sat = _gray_and_spread(roi_bgr)
    else:
        roi_gray, roi_sat = planes.get(roi_h, roi_w)
    cutoff = config.digit_threshold if threshold is None else threshold
    binary = ((roi_gray >= cutoff) & (roi_sat <= config.digit_max_saturation)).astype(np.uint8)

    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(binary, connectivity=8)
    if labels[0].any():  # External text attached to the number along the top edge (_cut_top_overlay).
        num_labels, labels, stats = _cut_top_overlay(binary, labels, h)
    min_h = max(4, round(default_roi_h * config.digit_min_height_frac))
    max_h = max(min_h, round(roi_h * config.digit_max_height_frac))

    roi_shape = roi_gray.shape
    raw_blobs = []
    for idx in range(1, num_labels):
        x, y, cw, ch, area = (int(v) for v in stats[idx])
        if y > round(h * 0.22) or not (min_h <= ch <= max_h) or cw < max(2, round(ch * 0.15)):
            continue
        if area < max(4, round(cw * ch * 0.15)):
            continue
        comp_mask = labels[y : y + ch, x : x + cw] == idx
        tint = warm_tint(cell_bgr, x, y, comp_mask)
        if tint >= MAX_WARM_TINT:  # Golden highlight from the art rather than a white number.
            continue
        comp_gray = np.where(comp_mask, roi_gray[y : y + ch, x : x + cw], 0)
        raw_blobs.append(Glyph(x, y, comp_gray, comp_mask, tint))

    if not raw_blobs:
        return [], min_h, roi_shape
    raw_blobs.sort(key=lambda glyph: glyph.x)
    first = raw_blobs[0]
    if first.x > round(w * 0.20):
        return [], min_h, roi_shape
    # The stack number starts at the corner and shares a baseline.
    # Isolated highlights in the icon can pass the white threshold.
    tolerance = max(2, round(h * 0.045))
    max_gap = max(3, round(w * 0.09))
    right = first.x
    aligned = []
    for glyph in raw_blobs:
        if glyph.x - right > max_gap:
            break
        if abs(glyph.y - first.y) <= tolerance and abs(glyph.bottom - first.bottom) <= tolerance:
            if glyph is not first and not _same_number(glyph, first):  # Color or shape consistent with art rather than a digit.
                continue
            aligned.append(glyph)
            right = glyph.right
    return aligned, min_h, roi_shape


def _extract_digit_components(
    cell_bgr: np.ndarray,
    config: VisionConfig,
    ref_digit_width: float | None = None,
    ref_digit_height: float | None = None,
    *,
    threshold: int | None = None,
    height_fraction: float | None = None,
) -> list[np.ndarray]:
    """Extracts digits left to right, splitting wide components while reading."""
    blobs, min_h, _ = _extract_glyphs(cell_bgr, config, threshold=threshold, height_fraction=height_fraction)
    digits: list[np.ndarray] = []
    for blob in blobs:
        parts = _split_wide_component(blob, min_h, ref_digit_width, ref_digit_height)
        if not parts:
            return []
        digits.extend(part.pixels for part in parts)
    return digits


def _join_arcs(left: Glyph, right: Glyph) -> Glyph | None:
    height = max(left.bottom, right.bottom) - min(left.y, right.y)
    gap = right.x - left.right
    width = right.right - left.x
    if (
        not 0 <= gap <= min(2, round(height * 0.18))
        or max(left.pixels.shape[1], right.pixels.shape[1]) > height * 0.46
        or abs(left.y - right.y) > 1
        or abs(left.bottom - right.bottom) > 1
        or not 0.50 <= width / height <= 0.95
    ):
        return None
    y = min(left.y, right.y)
    pixels = np.zeros((height, width), np.uint8)
    for arc in (left, right):
        pixels[arc.y - y : arc.bottom - y, arc.x - left.x : arc.right - left.x] = arc.pixels
    return Glyph(left.x, y, pixels, pixels > 0)


def digit_candidates(
    cell: np.ndarray,
    config: VisionConfig,
    ref_width: float | None,
    ref_height: float | None,
    threshold: int,
    height_fraction: float,
    planes: CornerPlanes | None = None,
) -> Iterator[tuple[list[Glyph], float]]:
    """Generates segmentations and penalizes cuts from cropping or splitting."""
    blobs, min_h, (roi_h, roi_w) = _extract_glyphs(
        cell, config, threshold=threshold, height_fraction=height_fraction, planes=planes,
    )
    # Long stack counters can extend past the default corner width.
    if blobs and blobs[-1].right == roi_w and roi_w < round(cell.shape[1] * 0.90):
        blobs, min_h, (roi_h, roi_w) = _extract_glyphs(
            cell, config, threshold=threshold, height_fraction=height_fraction, width_fraction=0.90, planes=planes,
        )
    parts = [_split_wide_component(blob, min_h, ref_width, ref_height) for blob in blobs]
    if not parts or not all(parts):
        return
    split = [glyph for group in parts for glyph in group]
    edge_penalty = 0.13 * sum(glyph.bottom == roi_h or glyph.right == roi_w for glyph in blobs)
    can_keep_whole = len(split) > len(blobs) and all(blob.pixels.shape[1] <= blob.pixels.shape[0] for blob in blobs)
    yield split, edge_penalty + (0.10 if can_keep_whole else 0.0)

    # A wide zero can cross the divider limit even with both halves connected.
    if can_keep_whole:
        yield blobs, edge_penalty
    for i, (left, right) in enumerate(zip(blobs, blobs[1:])):
        arc = _join_arcs(left, right)
        if arc is not None:
            before = [glyph for group in parts[:i] for glyph in group]
            after = [glyph for group in parts[i + 2 :] for glyph in group]
            yield [*before, arc, *after], edge_penalty


