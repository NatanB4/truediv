"""Item outlines in the 12x5 grid: boundary classifier and global solver.

For each of the 103 boundaries between adjacent cells, ~30 cheap pixel cues
(color, gradients, center line, continuity of art) go into a logistic regression
that returns the probability the two cells belong to the same item. The solver
chooses a partition of the entire grid into valid rectangle sizes that best explains
all boundaries at once (sum of internal boundary logits).

Measured on native ground truth (11 inventories, each tested with the model trained
on the others): 100% accuracy on 10 of 11 inventories and 99.2% rectangle accuracy, ~100 ms.
Training: python -m truediv.segmenter train (cues and regression in divider.py)
"""

import cv2
import numpy as np

from .divider import (BAND, IMAGES, LABELS, MARGIN, MODEL_PATH, ROOT, ArtScores, DividerModel, Logistic,
                      _cell_features, _ColorSums, _edge_features, edge_label, features, load_dataset, main,
                      owner_grid, train)
from .grid_shapes import COLS, EDGES, ROWS, SIZES, WIDE_SIZES, Edge, Footprint

# Names imported here by the rest of the project (the boundary classifier lives in divider.py).
__all__ = ["BAND", "COLS", "EDGES", "IMAGES", "LABELS", "MARGIN", "MODEL_PATH", "ROOT", "ROWS", "SIZES",
           "ArtScores", "DividerModel", "Edge", "Footprint", "Logistic", "features", "main", "merge_candidates",
           "neighbor_candidates", "neighbor_details", "reference_grid", "solve", "_cell_features", "_ColorSums", "_edge_features",
           "edge_label", "load_dataset", "owner_grid", "train"]

PRUNE = -3.0  # A boundary below this logit can never be inside an item.
# Art-guided segmentation (optional): pieces split by the solver can be rejoined as one
# item if unique art of that size confirms it (NCC >= art_min).
ART_CUT = -2.0  # At least one cut boundary between pieces must be above this.
ART_HARD = -12.0  # No internal boundary below this, even when art confirms it.
ART_BONUS = 30.0
# Neighboring hypotheses (neighbor_candidates): a piece not recognized as unique may be merging
# items. Boundaries the solver joined in error score below 6 (max. 5.7 in half A
# screenshots and synthetics). Real internal boundaries have a median of 6.8.
SPLIT_MAX = 6.0
# The true boundary is the piece's weakest. A hypothesis cuts boundaries no more than SPLIT_GAP above
# each piece's weakest internal boundary, and crops at most 2 pieces (development data accepted
# margins up to 1.8, always with 1 or 2 pieces. Half the candidates are removed without CNN).
SPLIT_GAP, SPLIT_PIECES = 2.0, 2
# Wide shape (grid_shapes.WIDE_SIZES): all internal boundaries must strongly indicate "same item" at
# the same cutoff as SPLIT_MAX (incorrectly joined boundaries stay below 6), and the rectangle must show the same
# flat background color in its corners (EdgeLogits.wide). Boundaries under a tooltip panel also score
# high, and without this check 25 rows of covered cells became wide pieces in development
# screenshots. Without the shape, a 3x1 tapestry became 2x1 + 1x1, and the 1x1 end was read as currency (Idol of
# Sirrius in measurement samples). Internal boundaries in the 10 relics in development screenshots
# score 6.6–14.6.
WIDE_MIN = SPLIT_MAX
# Exact search budget per region. Low-quality screenshots (web JPEGs) make
# dozens of boundaries uncertain, and the search used to blow up (up to 48 s). Above the budget,
# retry the region with pruning 1 point stricter until it fits. Native ground-truth
# captures are well below the budget, so their results are unchanged.
MAX_STATES = 20_000  # Native ground truth needs up to 16 thousand.
RETRY_STATES = 3_000  # After the first failure, the region is already atypical. Retry quickly with stricter pruning.
BIG_REGION = 32  # A region bigger than this is already atypical (the largest native ground-truth region has 30 cells).
PRUNE_LIMIT = 12.0  # Above this, each cell becomes a 1x1 item, which always fits.


class _TooManyStates(Exception):
    pass


_WIDE = frozenset(WIDE_SIZES)
_SOLVER_SIZES = SIZES + WIDE_SIZES

# Reference grid: segmentation (BAND/MARGIN in px), NCC scales, the head, and the
# thresholds were calibrated on a 630x262 grid (1080p inventory).
REFERENCE_SIZE = (630, 262)


def reference_grid(grid: np.ndarray) -> np.ndarray:
    """Grid at reference size (INTER_AREA when downscaling from 1440p, 4K, ultrawide, and so on)."""
    if (grid.shape[1], grid.shape[0]) == REFERENCE_SIZE:
        return grid
    shrink = grid.shape[1] > REFERENCE_SIZE[0]
    return cv2.resize(grid, REFERENCE_SIZE, interpolation=cv2.INTER_AREA if shrink else cv2.INTER_LINEAR)


# ---------------------------------------------------------------- global solver

def _inner(f: Footprint) -> list[Edge]:
    return [("v", rr, cc) for rr in range(f.row, f.row + f.height) for cc in range(f.col, f.col + f.width - 1)] +            [("h", rr, cc) for rr in range(f.row, f.row + f.height - 1) for cc in range(f.col, f.col + f.width)]


def merge_candidates(logit: dict[Edge, float], pieces: list[Footprint], *,
                     shape: tuple[int, int] = (ROWS, COLS)) -> list[Footprint]:
    """Valid-size rectangles that are an exact union of 2+ pieces, with at least one
    cut boundary above ART_CUT and no internal boundary below ART_HARD. Of wide shapes, use only
    EdgeLogits.wide_art (flat background in the corners)."""
    owner = {(r, c): i for i, f in enumerate(pieces)
             for r in range(f.row, f.row + f.height) for c in range(f.col, f.col + f.width)}
    rows, cols = shape
    shapes = [Footprint(c, r, w, h) for r in range(rows) for c in range(cols) for w, h in SIZES
              if w * h > 1 and r + h <= rows and c + w <= cols]
    out = []
    for f in shapes + sorted(getattr(logit, "wide_art", ()), key=lambda f: (f.row, f.col, f.width)):
        cells = _cells(f)
        if not all(x in owner for x in cells):
            continue
        inside = {owner[x] for x in cells}
        if len(inside) < 2 or sum(pieces[i].width * pieces[i].height for i in inside) != f.width * f.height:
            continue
        edges = _inner(f)
        if min(logit[e] for e in edges) < ART_HARD:
            continue
        cut = [logit[e] for e in edges if owner[(e[1], e[2])] != owner[_other(e)]]
        if max(cut) >= ART_CUT:
            out.append(f)
    return out


def _boundary(f: Footprint) -> list[tuple[Edge, tuple[int, int], tuple[int, int]]]:
    """Boundaries along the rectangle edge, with the inside and outside cells."""
    out = []
    for rr in range(f.row, f.row + f.height):
        if f.col > 0:
            out.append((("v", rr, f.col - 1), (rr, f.col), (rr, f.col - 1)))
        if f.col + f.width < COLS:
            out.append((("v", rr, f.col + f.width - 1), (rr, f.col + f.width - 1), (rr, f.col + f.width)))
    for cc in range(f.col, f.col + f.width):
        if f.row > 0:
            out.append((("h", f.row - 1, cc), (f.row, cc), (f.row - 1, cc)))
        if f.row + f.height < ROWS:
            out.append((("h", f.row + f.height - 1, cc), (f.row + f.height - 1, cc), (f.row + f.height, cc)))
    return out


def neighbor_candidates(logit: dict[Edge, float], pieces: list[Footprint], open_pieces: set[int],
                        gap: float = SPLIT_GAP) -> list[Footprint]:
    """Neighboring outline hypotheses from pieces in `open_pieces` (pieces that can be rebuilt,
    with neither a unique verdict nor a currency reading). Valid-size rectangles that split a
    piece (a 1x1 item joined to a neighbor) or crop across neighboring pieces (a large item split and
    joined to another). Exact merges use merge_candidates. Each boundary cut by the hypothesis
    inside a piece must be weak (< SPLIT_MAX), no internal boundary may be below
    ART_HARD, at most SPLIT_PIECES pieces may be involved, and if merging pieces at least one cut boundary between them
    must be above ART_CUT.
    `gap`: strong-art hypotheses (hypotheses.STRONG_*) have no margin limit."""
    return [f for f, (n, top, worst) in neighbor_details(logit, pieces, open_pieces, SPLIT_PIECES).items()
            if top < SPLIT_MAX and worst <= gap]


def neighbor_details(logit: dict[Edge, float], pieces: list[Footprint], open_pieces: set[int],
                     max_pieces: int) -> dict[Footprint, tuple[int, float, float]]:
    """Neighboring hypotheses without cut-boundary limits: rectangle -> (pieces touched,
    strongest cut boundary inside a piece, largest margin over the weakest internal boundary of
    the cut piece). Single pass. neighbor_candidates and strong-art hypotheses do the filtering."""
    owner = {(r, c): i for i, f in enumerate(pieces)
             for r in range(f.row, f.row + f.height) for c in range(f.col, f.col + f.width)}
    known = set(pieces)
    weakest: dict[int, float] = {}
    out = {}
    for r in range(ROWS):
        for c in range(COLS):
            for w, h in SIZES:
                if r + h > ROWS or c + w > COLS:
                    continue
                cells = [(rr, cc) for rr in range(r, r + h) for cc in range(c, c + w)]
                if not all(x in owner for x in cells):
                    continue
                inside = {owner[x] for x in cells}
                f = Footprint(c, r, w, h)
                if f in known or not inside <= open_pieces or len(inside) > max_pieces:
                    continue
                if sum(pieces[i].width * pieces[i].height for i in inside) == w * h:
                    continue  # Exact merge (or the piece itself): merge_candidates.
                edges = _inner(f)
                if edges and min(logit[e] for e in edges) < ART_HARD:
                    continue
                cut = [logit[e] for e in edges if owner[(e[1], e[2])] != owner[_other(e)]]
                if cut and max(cut) < ART_CUT:
                    continue
                cuts: dict[int, list[float]] = {}
                for e, in_cell, out_cell in _boundary(f):
                    if owner.get(out_cell) == owner[in_cell]:
                        cuts.setdefault(owner[in_cell], []).append(logit[e])
                top, worst = -float("inf"), -float("inf")
                for i, v in cuts.items():
                    if i not in weakest:
                        weakest[i] = min(logit[e] for e in _inner(pieces[i]))
                    top, worst = max(top, max(v)), max(worst, max(v) - weakest[i])
                out[f] = (len(inside), top, worst)
    return out


def _other(edge: Edge) -> tuple[int, int]:
    kind, r, c = edge
    return (r, c + 1) if kind == "v" else (r + 1, c)


def solve(busy: np.ndarray, logit: dict[Edge, float], bonus: dict[Footprint, float] | None = None) -> list[Footprint]:
    """Splits occupied cells into rectangles of valid sizes, maximizing the
    sum of internal boundary logits (plus per-rectangle bonuses, which can cross
    boundaries down to ART_HARD). Boundaries below PRUNE split the grid into independent
    regions, each solved on its own (few combinations)."""
    bonus = bonus or {}
    allowed = {e for f in bonus for e in _inner(f)}
    rows, cols = busy.shape
    parent = {(r, c): (r, c) for r in range(rows) for c in range(cols) if busy[r, c]}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for kind, r, c in logit:
        a, b = (r, c), ((r, c + 1) if kind == "v" else (r + 1, c))
        if a in parent and b in parent and (logit[(kind, r, c)] >= PRUNE or (kind, r, c) in allowed):
            parent[find(a)] = find(b)
    regions: dict = {}
    for rc in parent:
        regions.setdefault(find(rc), []).append(rc)
    found = [f for cells in regions.values()
             for f in _solve_within_budget(set(cells), logit, bonus, allowed, PRUNE,
                                           RETRY_STATES if len(cells) > BIG_REGION else MAX_STATES)]
    return sorted(found, key=lambda f: (f.row, f.col))


def _solve_within_budget(cells: set, logit: dict[Edge, float], bonus: dict[Footprint, float],
                         allowed: set, prune: float, budget: int = MAX_STATES) -> list[Footprint]:
    try:
        return _solve_region(cells, logit, bonus, prune, budget)
    except _TooManyStates:
        pass
    fixed = _fixed_art(cells, bonus)
    if fixed:
        # Fix a rectangle confirmed by art (ART_BONUS) and solve the rest of the region using the same
        # pruning. Tightening pruning across the whole region cut neighboring items unrelated to the bonus (diagonal
        # staff broken into 2x2 and two plain 1x1 cells next to a unique merged by the bonus).
        rest = cells - {(r, c) for f in fixed for r, c in _cells(f)}
        return fixed + [f for part in _parts(rest, logit, prune, allowed)
                        for f in _solve_within_budget(part, logit, bonus, allowed, prune, budget)]
    tighter = prune + 1.0
    if tighter > PRUNE_LIMIT:
        return [Footprint(c, r, 1, 1) for r, c in sorted(cells)]
    parent = {rc: rc for rc in cells}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for (kind, r, c), v in logit.items():
        a, b = (r, c), ((r, c + 1) if kind == "v" else (r + 1, c))
        if a in parent and b in parent and (v >= tighter or (kind, r, c) in allowed):
            parent[find(a)] = find(b)
    parts: dict = {}
    for rc in cells:
        parts.setdefault(find(rc), set()).add(rc)
    return [f for part in parts.values()
            for f in _solve_within_budget(part, logit, bonus, allowed, tighter, RETRY_STATES)]


def _cells(f: Footprint) -> list[tuple[int, int]]:
    return [(r, c) for r in range(f.row, f.row + f.height) for c in range(f.col, f.col + f.width)]


def _fixed_art(cells: set, bonus: dict[Footprint, float]) -> list[Footprint]:
    """Art bonus rectangles (>= ART_BONUS) in the region, without overlaps (highest bonus first)."""
    taken: set = set()
    out = []
    for f, v in sorted(bonus.items(), key=lambda kv: -kv[1]):
        own = set(_cells(f))
        if v >= ART_BONUS and own <= cells and not own & taken:
            out.append(f)
            taken |= own
    return out


def _parts(cells: set, logit: dict[Edge, float], prune: float, allowed: set) -> list[set]:
    """Components of `cells` connected across boundaries with logit >= prune (or allowed by a bonus)."""
    parent = {rc: rc for rc in cells}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for (kind, r, c), v in logit.items():
        a, b = (r, c), ((r, c + 1) if kind == "v" else (r + 1, c))
        if a in parent and b in parent and (v >= prune or (kind, r, c) in allowed):
            parent[find(a)] = find(b)
    parts: dict = {}
    for rc in cells:
        parts.setdefault(find(rc), set()).add(rc)
    return list(parts.values())


def _solve_region(cells: set, logit: dict[Edge, float], bonus: dict[Footprint, float],
                  prune: float = PRUNE, budget: int = MAX_STATES) -> list[Footprint]:
    order = sorted(cells)
    bit = {rc: 1 << i for i, rc in enumerate(order)}  # Bit i is the i-th cell in reading order.
    wide = getattr(logit, "wide", frozenset())  # EdgeLogits: wide rectangles with visible background in the corners.
    options = {}
    for r, c in order:
        opts = []
        for w, h in (_SOLVER_SIZES if wide or bonus else SIZES):
            block = [(rr, cc) for rr in range(r, r + h) for cc in range(c, c + w)]
            if not all(rc in cells for rc in block):
                continue
            f = Footprint(c, r, w, h)
            inner = [logit[e] for e in _inner(f)]
            extra = bonus.get(f, 0.0)
            if inner and min(inner) < (ART_HARD if extra else prune):
                continue
            if (w, h) in _WIDE and not extra and (min(inner) < WIDE_MIN or f not in wide):
                continue  # Wide shape: strong boundaries and visible background in the corners, or confirmation by art (bonus).
            opts.append((sum(bit[rc] for rc in block), sum(inner) + extra, f))
        options[(r, c)] = opts
    full = sum(bit.values())
    memo: dict[int, tuple[float, tuple]] = {}

    def best(done: int):
        if done == full:
            return 0.0, ()
        if done in memo:
            return memo[done]
        if len(memo) >= budget:
            raise _TooManyStates
        # First free cell in reading order (lowest zero bit in `done`) is the
        # top-left corner of its item.
        free = full & ~done
        rc = order[(free & -free).bit_length() - 1]
        top = (-1e18, ())
        for mask, score, f in options[rc]:
            if not done & mask:
                sub, chosen = best(done | mask)
                if score + sub > top[0]:
                    top = (score + sub, (f,) + chosen)
        memo[done] = top
        return top

    return list(best(0)[1])


if __name__ == "__main__":
    raise SystemExit(main())
