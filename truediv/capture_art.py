"""Checks whether the inventory icons have finished loading (cropped 12x5 grid).

After loading, the game draws the tinted background of occupied cells, gem sockets,
the stack count, and tier text ("XIV") first. Item art
appears later, one item at a time. An occupied cell counts as having art when
some image detail remains after these decorations are removed. A cell with text but no art is
still loading. A plain cell is accepted only as part of a large item (a staff shaft
does not fill every cell). The item outline (DividerModel) puts it in the same piece as
a cell with art, connected by internal boundaries with logit > LINK_LOGIT, and the plain part
cannot span an entire edge strip of the piece (that is an item without an icon that the outline
joined to its neighbor with art: 1x1 + 1x1 becomes 1x2, and 1x3 + 1x3 becomes 2x3). The game draws
the grid divider inside items too, so the divider alone does not separate items.

Calibrated with labeled 1080p inventories: 66/66 complete and 0/11 incomplete
inventories accepted. For synthetic incomplete inventories (whole outlined pieces replaced with
real iconless cells, preserving the text), 0/1188 were accepted. With just one piece erased, 4/1040 were accepted,
all with an erased cell lacking tint (the same as an empty cell due to a generator defect).
"""

from dataclasses import dataclass
from functools import cache

import cv2
import numpy as np

from truediv.divider import DividerModel
from truediv.grid_shapes import Edge, Footprint
from truediv.segmenter import solve

REF_W, REF_H = 630, 262  # Inventory grid at 1080p. Pixel thresholds are at this scale.
_MARGIN = 4  # Exclude the dividers and cell frame.
_TINTED = 10  # Occupied cells have tinted backgrounds (blue/red). Empty ones are gray.
_ART_DIFF = 25  # Art pixel: a channel more than 25 levels from the background (a thin dark shaft still counts).
ART_MIN = 0.01  # Cell without art: less than 1% art pixels (real cells without icons fall below that).
MAX_BLANK = 0.30  # Complete grids have up to 17% plain cells, and incomplete grids have 65% to 100%.
_GLYPH_AREA, _GLYPH_SIDE = 90, 16  # A digit or letter from the text, rather than a piece of art.
_TEXT_PIXELS = 10  # Tall letter pixels in a cell with no art indicate an item without an icon yet.
# Empty gem socket: a bright, colorless ring between r=14 and 18 px, with a dark gray center.
_RING_CONTRAST, _RING_CHROMA, _CORE_GRAY, _CORE_CHROMA = 35, 45, 22, 12
_SOCKET_RADIUS = 21
# Internal boundary connecting a plain cell to art from the same item. Genuine plain parts of large
# items score 2.5–2.6, while a cell without an icon joined to another item scores up to ~1.8.
LINK_LOGIT = 1.0


def _disk(radius: int) -> np.ndarray:
    y, x = np.mgrid[-radius:radius + 1, -radius:radius + 1]
    return (x * x + y * y <= radius * radius).astype(np.uint8)


def _annulus(r0: float, r1: float, size: int = 23) -> np.ndarray:
    y, x = np.mgrid[-size:size + 1, -size:size + 1]
    d = np.sqrt(x * x + y * y)
    kernel = ((d >= r0) & (d <= r1)).astype(np.float32)
    return kernel / kernel.sum()


_RING, _INNER, _OUTER, _CORE = _annulus(14, 18), _annulus(7, 11.5), _annulus(20, 23), _annulus(0, 10)


def _cell_bounds():
    for row in range(5):
        for col in range(12):
            yield (row, col), (round(row * REF_H / 5), round((row + 1) * REF_H / 5),
                               round(col * REF_W / 12), round((col + 1) * REF_W / 12))


def _text_zones() -> tuple[np.ndarray, np.ndarray]:
    """Corners containing the stack count (top left) and the Roman numeral tier."""
    stack = np.zeros((REF_H, REF_W), bool)
    tier = np.zeros_like(stack)
    for _, (y0, y1, x0, x1) in _cell_bounds():
        h, w = y1 - y0, x1 - x0
        stack[y0:y0 + round(h * 0.42), x0:x0 + round(w * 0.55)] = True
        tier[y1 - round(h * 0.42):y1, x1 - round(w * 0.5):x1] = True
    return stack, tier


_STACK_ZONE, _TIER_ZONE = _text_zones()
_ZONES = _STACK_ZONE | _TIER_ZONE


def _components(mask: np.ndarray, keep) -> np.ndarray:
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    chosen = np.zeros(n, bool)
    chosen[1:] = keep(stats[1:])
    return chosen[labels]


def _glyphs(mask: np.ndarray) -> np.ndarray:
    return _components(mask, lambda s: (s[:, cv2.CC_STAT_AREA] <= _GLYPH_AREA)
                       & (s[:, cv2.CC_STAT_HEIGHT] <= _GLYPH_SIDE) & (s[:, cv2.CC_STAT_WIDTH] <= _GLYPH_SIDE))


def _tall(mask: np.ndarray) -> np.ndarray:
    return _components(mask, lambda s: (s[:, cv2.CC_STAT_HEIGHT] >= 7) & (s[:, cv2.CC_STAT_AREA] >= 10))


@dataclass(frozen=True)
class ArtReport:
    busy: int  # Occupied cells (tinted background).
    blank: int  # Occupied cells without art, explained or unexplained.
    missing: tuple[tuple[int, int], ...]  # (row, column) of occupied cells with no art and no explanation.
    stack_missing: int = 0  # Cells without art that show a white counter.

    @property
    def ratio(self) -> float:
        return self.blank / self.busy if self.busy else 0.0

    @property
    def ready(self) -> bool:
        return not self.missing and self.ratio <= MAX_BLANK


def _overlays(img: np.ndarray, i16: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Mask for decorations (empty sockets, stack count, tier) and tall letters."""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
    chroma = (i16.max(axis=2) - i16.min(axis=2)).astype(np.float32)
    contrast = cv2.filter2D(gray, -1, _RING) - np.maximum(cv2.filter2D(gray, -1, _INNER),
                                                          cv2.filter2D(gray, -1, _OUTER))
    sockets = ((contrast > _RING_CONTRAST) & (cv2.filter2D(chroma, -1, _RING) < _RING_CHROMA)
               & (cv2.filter2D(gray, -1, _CORE) < _CORE_GRAY) & (cv2.filter2D(chroma, -1, _CORE) < _CORE_CHROMA))
    blue, green, red = i16[..., 0], i16[..., 1], i16[..., 2]
    red_text = _glyphs((red > 140) & (red - np.maximum(blue, green) > 90))  # "XIV" in red.
    white_text = _glyphs((i16.min(axis=2) > 150) & _ZONES)  # Stack count and tier in white.
    hidden = cv2.dilate(sockets.astype(np.uint8), _disk(_SOCKET_RADIUS)) > 0
    hidden |= cv2.dilate((red_text | white_text).astype(np.uint8), _disk(3)) > 0
    white_letters = _tall(white_text)
    return hidden, _tall(red_text) | white_letters, white_letters & _STACK_ZONE


@cache
def _divider() -> DividerModel:
    return DividerModel.load()


def _reference(frame: np.ndarray) -> np.ndarray:
    if frame.shape[:2] == (REF_H, REF_W):
        return frame
    shrink = frame.shape[1] > REF_W
    return cv2.resize(frame, (REF_W, REF_H), interpolation=cv2.INTER_AREA if shrink else cv2.INTER_LINEAR)


def art_report(frame: np.ndarray) -> ArtReport:
    """Determines whether the grid is complete. `ready` requires every occupied cell without art to be accounted for."""
    img = _reference(frame)
    busy, logits = _divider().predict(img)
    cells, stack_missing = _cell_art(img)
    return _explain(cells, solve(busy, logits), logits, stack_missing)


def cell_art(frame: np.ndarray) -> dict[tuple[int, int], tuple[int, bool, bool]]:
    """(row, column) of occupied cells -> (tint channel, has art, has tall text)."""
    return _cell_art(_reference(frame))[0]


def _cell_art(img: np.ndarray) -> tuple[dict[tuple[int, int], tuple[int, bool, bool]], int]:
    i16 = img.astype(np.int16)
    hidden, letters, stack_letters = _overlays(img, i16)
    cells = {}
    stack_missing = 0
    for key, (y0, y1, x0, x1) in _cell_bounds():
        cell = i16[y0:y1, x0:x1]
        corners = np.concatenate([cell[3:10, 3:10].reshape(-1, 3), cell[-10:-3, -10:-3].reshape(-1, 3)])
        color = np.median(corners, axis=0)
        if color.max() - color.min() < _TINTED:
            continue
        m = _MARGIN
        art = (np.abs(cell[m:-m, m:-m] - color).max(axis=2) > _ART_DIFF) & ~hidden[y0 + m:y1 - m, x0 + m:x1 - m]
        has_art = float(art.mean()) >= ART_MIN
        has_text = int(letters[y0:y1, x0:x1].sum()) >= _TEXT_PIXELS
        cells[key] = (int(np.argmax(color)), has_art, has_text)
        if not has_art and has_text:
            counter = stack_letters[y0:y1, x0:x1]
            # The counter sits away from the edge, unlike parts of long weapons.
            if not (counter[:m].any() or counter[:, :m].any()) and int(counter.sum()) >= _TEXT_PIXELS:
                stack_missing += 1
    return cells, stack_missing


def _edge_strips(piece: Footprint) -> list[set[tuple[int, int]]]:
    """Full edge strips of the piece: n rows from the top or bottom, or n columns from one side."""
    rows = range(piece.row, piece.row + piece.height)
    cols = range(piece.col, piece.col + piece.width)
    strips = []
    for n in range(1, piece.height):
        strips += [{(r, c) for r in rows[:n] for c in cols}, {(r, c) for r in rows[-n:] for c in cols}]
    for n in range(1, piece.width):
        strips += [{(r, c) for r in rows for c in cols[:n]}, {(r, c) for r in rows for c in cols[-n:]}]
    return strips


def _explain(cells: dict[tuple[int, int], tuple[int, bool, bool]], pieces: list[Footprint],
             logits: dict[Edge, float], stack_missing: int = 0) -> ArtReport:
    """A cell without art is unexplained if it has text or no cell with art from the
    same piece connects to it through strong internal boundaries."""
    blank = {k for k, v in cells.items() if not v[1]}
    missing = {k for k in blank if cells[k][2]}  # Text without an icon means the item is loading.
    for piece in pieces:
        members = [(r, c) for r in range(piece.row, piece.row + piece.height)
                   for c in range(piece.col, piece.col + piece.width) if (r, c) in cells and (r, c) not in missing]
        parent = {k: k for k in members}

        def find(k):
            while parent[k] != k:
                parent[k] = parent[parent[k]]
                k = parent[k]
            return k

        for r, c in members:
            for kind, neighbor in (("v", (r, c + 1)), ("h", (r + 1, c))):
                if neighbor in parent and logits[(kind, r, c)] > LINK_LOGIT:
                    parent[find((r, c))] = find(neighbor)
        with_art = {find(k) for k in members if k not in blank}
        missing |= {k for k in members if k in blank and find(k) not in with_art}
        flat = {k for k in members if k in blank}
        if flat and flat in _edge_strips(piece):
            missing |= flat
    return ArtReport(len(cells), len(blank), tuple(sorted(missing)), stack_missing)


def blank_ratio(frame: np.ndarray) -> float:
    """Fraction of occupied cells without art (the passive reader compares this with MAX_BLANK)."""
    return art_report(frame).ratio


def icons_ready(frame: np.ndarray) -> bool:
    """No unexplained occupied cells without art and at most MAX_BLANK plain cells."""
    return art_report(frame).ready
