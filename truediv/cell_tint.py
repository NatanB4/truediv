"""Cell background color: a boundary between different background colors is never inside an item.

The game paints the background of every cell in an item the same color: blue (normal), red (the character
cannot use it), or green (hovered item). The boundary classifier ignores this clue (the native training captures
contain no hovered items) and sometimes joins an item to a neighbor of a different color. An Orb of Augmentation
below a 1x3 wand with a green background became a 1x4 piece and disappeared (in the measurement sample, batch 03). A boundary with different
colors on either side is cut before the solver. With those incorrect boundaries removed, the solver also gets
adjacent large items right that it used to split (2x4 crossbow and 2x3 items in the measurement sample).

Cut criteria: count only actual background, dark, saturated, and flat, in both strips next to the boundary (dark,
colored cloak art is not flat, and text and overlaid boxes are not saturated). Consider only boundaries the solver
could keep within an item (logit >= segmenter.PRUNE).

Weak reading next to a cut. At the cut boundary, the classifier said "same item" but the color disagrees. The
source of confusion usually overlays the cell next to the hovered item (its "ALT Inspect" box) and covers the
art. A currency catalog reading in a cell touching a cut is accepted only at the confidence score required for
reread pieces (split_pieces.COIN_MIN), just as when the piece came out joined. Without this, a Lesser Jeweller's Orb partly
covered by the key was read as Omen of Bartering (0.79) in the measurement sample.

Wide shapes (3x1 and 4x1 relics): the solver only uses the rectangles from `EdgeLogits.wide`, whose internal
boundaries are strong and whose flat background is the same color in at least 3 of the 4 corners. Below a tooltip panel,
the boundaries are also strong, but the corners are black or contain text (in the 10 relics from the development
screenshots, corner background variation is 5–30. In the 25 panels, there is no background color or variation exceeds 130).
"""

import numpy as np

from .cell_cover import background_hue
from .divider import DividerModel
from .grid_shapes import COLS, EDGES, ROWS, WIDE_SIZES, Edge, EdgeLogits, Footprint, grid_edges
from .segmenter import PRUNE, WIDE_MIN

HUE_FLAT = 12  # Maximum variation of the dominant channel through the depth of the strip: the background is flat.
SUPPORT = 4  # Minimum pixels along the boundary with background visible on both sides.
MISMATCH = 0.8  # Fraction of those pixels with different colors required to cut.
CUT = -20.0  # Logit for a boundary cut by color (below segmenter.ART_HARD, so even art cannot join it).
CORNER_FLAT = 40  # Maximum background variation in a corner of a wide rectangle (relics: up to 30, panels: 130+).
CORNERS = 3  # Corners with visible background out of 4 (one may be under the tooltip box).
_A, _B = 3, 10  # Strip depth in pixels from the boundary, in the reference grid.
_LENGTH = 44  # Pixels inspected along each boundary (the center, since the ends are cell corners).
_index: dict[tuple[int, int, int, int], tuple[np.ndarray, np.ndarray]] = {}  # Grid (height, width) -> indices.


def _strip_index(size: tuple[int, int], shape: tuple[int, int], edges: list[Edge]) -> tuple[np.ndarray, np.ndarray]:
    """Pixel rows and columns for the two strips along each boundary: (boundaries, 2 sides, _LENGTH, depth)."""
    key = size + shape
    if key not in _index:
        h, w = size
        rows, cols = shape
        ch, cw = h / rows, w / cols
        depth = np.arange(_A, _B)
        ys = np.empty((len(edges), 2, _LENGTH, len(depth)), np.intp)
        xs = np.empty_like(ys)
        for i, (kind, r, c) in enumerate(edges):
            if kind == "v":
                line, start = round((c + 1) * cw), round(r * ch) + (round((r + 1) * ch) - round(r * ch) - _LENGTH) // 2
                along, across = ys, xs
            else:
                line, start = round((r + 1) * ch), round(c * cw) + (round((c + 1) * cw) - round(c * cw) - _LENGTH) // 2
                along, across = xs, ys
            along[i] = (start + np.arange(_LENGTH))[None, :, None]
            across[i, 0] = (line - 1 - depth)[None, :]
            across[i, 1] = (line + depth)[None, :]
        _index[key] = ys, xs
    return _index[key]


def _hues(samples: np.ndarray) -> np.ndarray:
    """Flat background color of each BGR pixel sample (..., depth, 3). −1 where absent."""
    hue = background_hue(samples.mean(axis=-2))
    spread = samples.max(axis=-2) - samples.min(axis=-2)
    flat = np.take_along_axis(spread, np.maximum(hue, 0)[..., None], axis=-1)[..., 0] <= HUE_FLAT
    return np.where(flat, hue, -1)


def _wide_ok(grid: np.ndarray, row: int, col: int, width: int, shape: tuple[int, int]) -> bool:
    """The wide rectangle shows the same flat background color in at least CORNERS of its 4 corners."""
    h, w = grid.shape[:2]
    rows, cols = shape
    y0, y1 = round(row * h / rows), round((row + 1) * h / rows)
    x0, x1 = round(col * w / cols), round((col + width) * w / cols)
    seen = []
    for ys in (slice(y0 + _A, y0 + _B), slice(y1 - _B, y1 - _A)):
        for xs in (slice(x0 + _A, x0 + _B), slice(x1 - _B, x1 - _A)):
            patch = grid[ys, xs].reshape(-1, 3).astype(np.int16)
            hue = int(background_hue(patch.mean(axis=0)))
            if hue >= 0 and int(patch[:, hue].max() - patch[:, hue].min()) <= CORNER_FLAT:
                seen.append(hue)
    return bool(seen) and max(seen.count(hue) for hue in set(seen)) >= CORNERS


def hue_cuts(grid: np.ndarray, busy: np.ndarray, logits: dict[Edge, float]) -> EdgeLogits:
    """Logits with the boundaries between different background colors cut (grid: reference grid).
    .cut holds those boundaries, and .wide holds wide rectangles with strong boundaries and visible background in the corners."""
    out = EdgeLogits(logits)
    edges = EDGES if busy.shape == (ROWS, COLS) else grid_edges(*busy.shape)
    rows = [i for i, (kind, r, c) in enumerate(edges)
            if logits[(kind, r, c)] >= PRUNE and busy[r, c] and busy[(r, c + 1) if kind == "v" else (r + 1, c)]]
    if not rows:
        return out
    ys, xs = _strip_index(grid.shape[:2], busy.shape, edges)
    hues = _hues(grid[ys[rows], xs[rows]].astype(np.int16))  # (boundaries, 2 sides, _LENGTH)
    both = (hues[:, 0] >= 0) & (hues[:, 1] >= 0)
    differ = (both & (hues[:, 0] != hues[:, 1])).sum(axis=1)
    support = both.sum(axis=1)
    out.cut = frozenset(edges[rows[k]] for k in np.flatnonzero((support >= SUPPORT) & (differ >= MISMATCH * support)))
    out.update(dict.fromkeys(out.cut, CUT))
    strong = {(r, c) for kind, r, c in (edges[i] for i in rows) if kind == "v" and out[(kind, r, c)] >= WIDE_MIN}
    out.wide = frozenset(
        Footprint(c, r, width, 1) for r, c in sorted(strong) for width, _ in WIDE_SIZES
        if all((r, c + d) in strong for d in range(width - 1)) and _wide_ok(grid, r, c, width, busy.shape))
    # Wide relic with an internal boundary below WIDE_MIN (measurement sample: The Last Flame 4x1, boundaries 5,1, 4,1 and 4,0,
    # which came out as 2x1 + 2x1). The rectangle with background visible in the corners becomes a candidate for joining by art (merge_candidates).
    joined = {(r, c) for kind, r, c in (edges[i] for i in rows) if kind == "v" and out[(kind, r, c)] >= PRUNE}
    out.wide_art = frozenset(
        Footprint(c, r, width, 1) for r, c in sorted(joined) for width, _ in WIDE_SIZES
        if all((r, c + d) in joined for d in range(width - 1)) and Footprint(c, r, width, 1) not in out.wide
        and _wide_ok(grid, r, c, width, busy.shape))
    return out


def weak_reads_at_cuts(items, logits: dict[Edge, float], minimum: float) -> set[tuple[int, int]]:
    """Cells read by the currency catalog (`items`) with a score below `minimum` that touch a boundary cut
    by color."""
    cells = {rc for kind, r, c in getattr(logits, "cut", ()) for rc in ((r, c), (r, c + 1) if kind == "v" else (r + 1, c))}
    return {(i.row, i.col) for i in items if i.art_read and i.confidence < minimum and (i.row, i.col) in cells}


class TintDivider(DividerModel):
    """The boundary classifier with cuts based on background color, as used by the item reader."""

    def predict(self, grid: np.ndarray, shape: tuple[int, int] = (ROWS, COLS)) -> tuple[np.ndarray, dict[Edge, float]]:
        busy, logits = super().predict(grid, shape)
        return busy, hue_cuts(grid, busy, logits)
