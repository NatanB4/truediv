"""What to look for in a 1x1 cell before accepting a currency reading from it: an occupied background without art
(a plain cell), a tooltip key drawn over an empty cell, or an occupied background visible in a corner
(what a piece covered by a tooltip must show to qualify for rereading, split_pieces.py).

Plain cell. The currency reader's NCC combines all three channels into one vector. An occupied cell without art
(only the tinted blue background, identical at every pixel) still "matches" any icon with a similar dominant color
because differences between channels count as image detail. The plain part of a large item that the outline left
on its own (the empty corner of a 2x4 crossbow) was read as Splinter of Esh with a score of 0.67. A tinted background
with no variation within any channel has no art, so the cell is skipped. Among the 1,284 development screenshots,
1,111 cells fit this description. Raw NCC reads 368 as currency (367 as Splinter of Esh, 0.65–0.69).

Tooltip key. The "ALT Inspect / SHIFT Compare / CTRL Quick Move" box appears beside the hovered item,
often over empty cells. The beige key resembles bone art in color and size. An empty cell
with the key was read as Preserved Cranium, Idol of Sirrius, Chaos Shard, and so on. A cell with the key,
no tinted background in any corner, and an empty-cell background (dark and colorless) in at least two corners
is UI. In the 1,284 development screenshots, this rule applies to 227 cells. Raw NCC reads 35 of them as currency
(0.60–0.72), and 9 reached the reader's output (1 in one sample and 8 in another).
"""

import cv2
import numpy as np

# Tinted occupied-cell background: dark and saturated (blue ~45/16/10 in native captures, ~27/3/3 in JPEGs,
# red ~4/4/44, green ~4/30/7, dimmed by the search filter ~20/3/3). Art and text are brighter or
# have no dominant color. Empty cells and anything underneath a panel are gray or black.
TINT_GAP, TINT_MAX, TINT_RATIO = 10, 80, 0.6
# Standard deviation of the most varied channel at the center of a tinted cell (reference grid). In the development sets
# (baseline 270b958/207867e), the 5 plain cells read as Splinter of Esh score
# 1.6–2.5 (measurement samples), while correct currency readings in tinted cells score 7.6 or above
# (3,622 in the measurement samples, minimum 10.1. One dark Lineage gem in the measurement sample scored 7.6). Without the tinted
# background, the rule does not apply. A nearly obscured rune under a dark panel scores 4.2 and is read correctly (NCC 0.90).
FLAT_STD = 5.0
_MARGIN = 0.15  # The measurement excludes the cell frame (grid dividers).
_RING = (0.06, 0.19)  # Corners: between 6% and 19% of the side (3 to 10 px in a 52 px cell), as in read_quality.
# Tooltip key: a beige rectangle (same color cutoff as unique_match.tooltip_mask) 4 to 13 px high
# and at least 12 px wide (the full key is ~27x12, and the cell may crop part of it).
KEY_HEIGHT, KEY_MIN_WIDTH, KEY_MIN_AREA = (4, 13), 12, 50
# Corner of an empty cell (or under a panel): dark and colorless. In the 9 empty cells with a key that reached
# the reader's output, unobstructed corners had values of 3–13 with up to 2 between channels. Corners with art
# from Lineage gems that fill the cell and have a beige frame (Uul-Netol's Embrace, Uhtred's Exodus) measured 29 or more
# and had color.
EMPTY_MAX, EMPTY_GAP, EMPTY_CORNERS = 18, 5, 2
# The key rule rejects only weak readings. The 35 raw readings from empty cells with keys score 0.60–0.72,
# and real art with a beige frame scores much higher (Uul-Netol's Embrace, 0.94). Strong readings skip this check.
KEY_SCORE_MAX = 0.80


def background_hue(color: np.ndarray) -> np.ndarray:
    """Occupied-cell background for each BGR color (..., 3): 0 blue, 1 green, 2 red, or −1 if none apply."""
    order = np.sort(color, axis=-1)
    top, mid = order[..., 2], order[..., 1]
    ok = (top - mid >= TINT_GAP) & (top <= TINT_MAX) & (mid <= TINT_RATIO * top)
    return np.where(ok, np.argmax(color, axis=-1), -1)


def flat_cell(cell: np.ndarray) -> bool:
    """Occupied cell without art: the center is just the tinted background, with no variation in any channel."""
    h, w = cell.shape[:2]
    my, mx = round(h * _MARGIN), round(w * _MARGIN)
    core = np.ascontiguousarray(cell[my:h - my, mx:w - mx])
    if core.size == 0:
        return False
    mean, std = cv2.meanStdDev(core)
    return float(std.max()) < FLAT_STD and int(background_hue(mean.ravel())) >= 0


def _corners(cell: np.ndarray) -> np.ndarray:
    """Mean BGR color in the 4 corners of the cell (4, 3)."""
    h, w = cell.shape[:2]
    a, b = max(1, round(h * _RING[0])), max(3, round(h * _RING[1]))
    return np.stack([cell[ys, xs].reshape(-1, 3).mean(axis=0) for ys in (slice(a, b), slice(h - b, h - a))
                     for xs in (slice(a, b), slice(w - b, w - a))])


def _tinted(corners: np.ndarray) -> bool:
    return bool((background_hue(corners) >= 0).any())


def tinted_cell(cell: np.ndarray) -> bool:
    """At least one corner of the cell shows the tinted background of an occupied cell."""
    return _tinted(_corners(cell))


def tooltip_key(cell: np.ndarray) -> bool:
    """The cell has a beige tooltip key (ALT, SHIFT, CTRL) drawn over it."""
    c = cell.astype(np.int16)
    b, g, r = c[:, :, 0], c[:, :, 1], c[:, :, 2]
    tan = (r > 120) & (r < 235) & (g > 95) & (b > 60) & (r - b > 30) & (r - b < 95) & (r > g) & (g > b)
    if int(tan.sum()) < KEY_MIN_AREA:
        return False
    _, _, stats, _ = cv2.connectedComponentsWithStats(tan.astype(np.uint8))
    return any(KEY_HEIGHT[0] <= s[3] <= KEY_HEIGHT[1] and s[2] >= KEY_MIN_WIDTH and s[4] >= KEY_MIN_AREA for s in stats[1:])


def overlay_only(cell: np.ndarray) -> bool:
    """Empty cell covered by a tooltip key: no corners showing an occupied background, at least
    EMPTY_CORNERS corners showing an empty-cell background, and the key."""
    corners = _corners(cell)
    if _tinted(corners):
        return False
    top = corners.max(axis=1)
    empty = (top <= EMPTY_MAX) & (top - corners.min(axis=1) <= EMPTY_GAP)
    return int(empty.sum()) >= EMPTY_CORNERS and tooltip_key(cell)
