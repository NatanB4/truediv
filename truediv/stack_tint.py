"""Stack glyph color: the number is white. Golden highlights in the art do not count as digits.

The corner's white threshold (high grayscale and per-pixel saturation <= `digit_max_saturation`) admits bright
reflections from golden icons (e.g. Exalted Orb), which become an extra digit ("20" read as
204) or a lone digit on a non-stacked item. Numbers have R ~ B across all pixels. Gold has
red well above blue. Mean (R - B) in the component separates them.

Threshold basis (labeled samples):
- 1492 glyphs from correctly read stacks >= 2: mean (R - B) up to 7.6 (p99.9 7.5).
- Highest value on any correct reading: 21.4 (isolated glyph read as "1" in a stack-1 cell).
- Golden reflections misread as digits: 28.2 to 32.3.
The cutoff sits midway between 21.4 and 28.2 so no correct reading changes.
"""

from __future__ import annotations

import cv2
import numpy as np

MAX_WARM_TINT = 25.0
# Digits in the same number share a color. Difference in (R - B) from the first glyph on the line across
# 991 correct readings of 2+ digits (measurement samples): -15.2 to +10.5.
# Blue-green Tul's Catalyst art read as "1" following "10" (measurement sample): -45. Midpoint cutoff: 30.
MAX_TINT_SPREAD = 30.0


def warm_tint(cell_bgr: np.ndarray, x: int, y: int, mask: np.ndarray) -> float:
    """Mean (R - B) over component pixels (`mask` with origin at x, y in the cell crop)."""
    h, w = mask.shape
    blue, _, red, _ = cv2.mean(cell_bgr[y : y + h, x : x + w], mask.view(np.uint8))  # ~1.5 µs per component.
    return red - blue

