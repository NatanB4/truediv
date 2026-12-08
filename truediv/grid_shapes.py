"""Shapes in the 12x5 inventory grid: valid sizes, boundaries, and rectangles."""

from dataclasses import dataclass

COLS, ROWS = 12, 5
SIZES = [(1, 1), (2, 1), (1, 2), (1, 3), (2, 2), (2, 3), (1, 4), (2, 4)]  # Width × height.
# Wide shapes occur only in Sekhema relics (Tapestry Relic 3x1 and Incense Relic 4x1 in RePoE, and
# their uniques). Rare: the solver uses them only with strong internal boundaries (segmenter.WIDE_MIN) and the
# same flat background color in the rectangle's corners (EdgeLogits.wide). With weaker boundaries, a rectangle with
# background visible in the corners still qualifies for merging by art (EdgeLogits.wide_art). Crop hypotheses do not use these shapes.
WIDE_SIZES = [(3, 1), (4, 1)]

Edge = tuple[str, int, int]  # 'v' separates (r,c) from (r,c+1), and 'h' separates (r,c) from (r+1,c).

def grid_edges(rows: int, cols: int) -> list[Edge]:
    return ([("v", r, c) for r in range(rows) for c in range(cols - 1)]
            + [("h", r, c) for r in range(rows - 1) for c in range(cols)])


EDGES = grid_edges(ROWS, COLS)


@dataclass(frozen=True)
class Footprint:
    col: int
    row: int
    width: int
    height: int


class EdgeLogits(dict):
    """Boundary logits (Edge -> float) with background color evidence (cell_tint.py): boundaries cut for separating
    different background colors (`cut`) and wide rectangles the solver may use (`wide`), those showing a flat
    occupied-cell background of the same color in the corners. An ordinary dict has neither. Without that
    evidence, the solver only uses the shapes in SIZES."""

    wide: frozenset = frozenset()
    wide_art: frozenset = frozenset()  # Wide rectangles with weak boundaries and background visible in the corners require confirmation by art.
    cut: frozenset = frozenset()
