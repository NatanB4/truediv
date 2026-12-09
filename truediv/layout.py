"""Geometry and detection of the PoE 2 12x5 inventory grid."""

from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from truediv.contracts import GridRect

INVENTORY_RECT = GridRect(1272, 591, 630, 262)
_REFERENCE_WIDTH = 1920
_REFERENCE_HEIGHT = 1080
_RIGHT_GAP = _REFERENCE_WIDTH - INVENTORY_RECT.left - INVENTORY_RECT.width
_DIVIDER_SEARCH = 4  # Pixels at the reference 1080p grid size.
_DIVIDER_CONTRAST = 12
_DIVIDER_COVERAGE = 0.40
_MIN_COL_DIVIDERS = 8
_MIN_ROW_DIVIDERS = 2
_VALIDATED_GRID_SIZES = ((630, 262), (840, 349), (1260, 524))


def stack_counts_validated(frame: np.ndarray) -> bool:
    """Whether the capture dimensions match a grid size checked with native game art."""
    height, width = frame.shape[:2]
    for known_width, known_height in _VALIDATED_GRID_SIZES:
        tolerance = round(_DIVIDER_SEARCH * known_width / INVENTORY_RECT.width)
        if abs(width - known_width) <= tolerance and abs(height - known_height) <= tolerance:
            return True
    return False


def grid_rect_for(width: int, height: int) -> GridRect:
    """Scales by capture height and measures position from the right edge."""
    scale = height / _REFERENCE_HEIGHT
    grid_width = round(INVENTORY_RECT.width * scale)
    grid_height = round(INVENTORY_RECT.height * scale)
    left = width - round(_RIGHT_GAP * scale) - grid_width
    if left < 0 or grid_width < INVENTORY_RECT.cols or grid_height < INVENTORY_RECT.rows:
        raise ValueError(f"A grade de inventário não cabe na resolução {width}x{height}.")
    return GridRect(left, round(INVENTORY_RECT.top * scale), grid_width, grid_height)


def grid_rect_for_image(path: str | Path, *, align: bool = False) -> GridRect:
    """Calculates the grid from the header. With align, also checks the dividers in the image pixels."""
    with Image.open(path) as image:
        rect = grid_rect_for(*image.size)
        if not align:
            return rect
        margin = grid_horizontal_margin(rect, image.width)
        if not margin:
            return rect
        bounds = (rect.left - margin, rect.top, rect.left + rect.width + margin, rect.top + rect.height)
        frame = np.asarray(image.crop(bounds).convert("RGB"))[:, :, ::-1]
        return replace(rect, left=rect.left + inventory_horizontal_shift(frame, margin))


def grid_horizontal_margin(rect: GridRect, frame_width: int) -> int:
    """Up to 1/8 of a cell of extra space on each side, within the window."""
    return min(round(rect.width / (8 * rect.cols)), rect.left, frame_width - rect.left - rect.width)


def _divider_coverage(gray: np.ndarray, offsets: np.ndarray, flank: int, contrast: int) -> np.ndarray:
    sides = np.maximum(gray[:, offsets - flank], gray[:, offsets + flank])
    return (gray[:, offsets] - sides >= contrast).mean(axis=0)


def _visible_dividers(
    gray: np.ndarray, count: int, search: int, flank: int, contrast: int, coverage: float,
) -> int:
    visible = 0
    width = gray.shape[1]
    for index in range(1, count):
        edge = round(index * width / count)
        # The divider is brighter than the pixels on either side. The search
        # tolerates cell rounding and small offsets in the capture.
        offsets = np.arange(max(flank, edge - search), min(width - flank, edge + search + 1))
        if np.any(_divider_coverage(gray, offsets, flank, contrast) >= coverage):
            visible += 1
    return visible


def inventory_horizontal_shift(frame_bgr: np.ndarray, margin: int) -> int:
    """Offset supported by the dividers in the grid with extra space on either side."""
    if not margin:
        return 0
    width = frame_bgr.shape[1] - 2 * margin
    scale = width / INVENTORY_RECT.width
    gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY).astype(np.int16)
    offsets = np.arange(-margin, margin + 1)
    edges = margin + np.rint(np.arange(1, INVENTORY_RECT.cols) * width / INVENTORY_RECT.cols).astype(int)
    flank = max(1, round(3 * scale))
    # With 346 icons rendered at 1080p, all retain NCC >= 0.83 at ±3 px. At ±4 px, 79 to 92 fall below it.
    coverage = _divider_coverage(gray, edges[:, None] + offsets, flank, _DIVIDER_CONTRAST)
    nominal = (coverage[:, np.abs(offsets) <= flank] >= _DIVIDER_COVERAGE).any(axis=1)
    strong = coverage.max(axis=1) >= _DIVIDER_COVERAGE
    if nominal.sum() >= _MIN_COL_DIVIDERS or strong.sum() < _MIN_COL_DIVIDERS:
        return 0

    peaks = offsets[coverage[strong].argmax(axis=1)]
    shift = round(float(np.median(peaks)))
    agree = np.abs(peaks - shift) <= max(1, round(scale))
    # Up to two strong dividers can disagree. Hidden dividers do not vote.
    min_agree = max(_MIN_COL_DIVIDERS, len(peaks) - 2)
    if abs(shift) <= flank or agree.sum() < min_agree:
        return 0
    left = margin + shift
    rows = _visible_dividers(
        gray[:, left : left + width].T, INVENTORY_RECT.rows, round(_DIVIDER_SEARCH * scale), flank,
        _DIVIDER_CONTRAST, _DIVIDER_COVERAGE,
    )
    return shift if rows >= _MIN_ROW_DIVIDERS else 0


def inventory_is_open(grid_bgr: np.ndarray, *, thumbnail: bool = False) -> bool:
    """Confirms dividers on both axes of the crop returned by grid_rect_for."""
    gray = cv2.cvtColor(grid_bgr, cv2.COLOR_BGR2GRAY)
    if thumbnail:
        # Downscaling and JPEG reduce divider contrast and thickness.
        search, flank, contrast, coverage = 1, 2, 4, 0.24
        min_cols, min_rows = 6, 2
    else:
        size = INVENTORY_RECT.width, INVENTORY_RECT.height
        if gray.shape[::-1] != size:
            method = cv2.INTER_AREA if gray.shape[1] > size[0] else cv2.INTER_LINEAR
            gray = cv2.resize(gray, size, interpolation=method)
        search, flank, contrast, coverage = _DIVIDER_SEARCH, 3, _DIVIDER_CONTRAST, _DIVIDER_COVERAGE
        min_cols, min_rows = _MIN_COL_DIVIDERS, _MIN_ROW_DIVIDERS
    gray = gray.astype(np.int16)
    return (
        _visible_dividers(gray, INVENTORY_RECT.cols, search, flank, contrast, coverage) >= min_cols
        and _visible_dividers(gray.T, INVENTORY_RECT.rows, search, flank, contrast, coverage) >= min_rows
    )
