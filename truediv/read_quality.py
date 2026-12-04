"""Quality status for each inventory reading: complete, partial, or failed.

Only a complete reading becomes a baseline or counts as loot (rules in `truediv/runs.py`). Partial means
an occupied cell has no art (an icon failed to load), or the reader could not classify a piece
as either valuable or common equipment. Failed means
capture did not return the grid.

An artless cell has a tinted background (occupied) and a plain center, excluding the text corners (stack
in the upper left, tier in the lower right). A 1x1 piece never has a plain center. Larger pieces
naturally have plain areas (mace handle, shield edge) and count as artless only when all
their cells are plain.

An uncertain piece already present with the same crop in the previous reading does not make this reading
partial. The reader is deterministic, so the piece stays out of the read inventory on both
sides and does not become loot. Otherwise, an unknown item left in the inventory would block the baseline
forever. A new uncertain piece (first appearance) makes the reading partial. The
next reading with the same grid is complete.
"""

from dataclasses import dataclass, field, replace
from enum import StrEnum

import cv2
import numpy as np

from truediv.contracts import SnapshotResult
from truediv.segmenter import Footprint

ROWS, COLS = 5, 12
_TINTED = 10  # Occupied-cell backgrounds are tinted (blue/red/green). Empty cells are gray.
_FLAT = 10  # Center standard deviation below this means a cell without art.
_THUMB = 24  # Thumbnail side length per cell.
SAME_DELTA = 6.0  # Maximum mean difference for two crops to be the same item (as in unknown_cells).


class Quality(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    FAILED = "failed"


@dataclass(frozen=True)
class Assessment:
    quality: Quality
    uncertain: int = 0  # Pieces that could be unread valuables.
    blank: int = 0  # Occupied pieces without art.
    gear: int = 0  # Common equipment (does not count as unrecognized).
    reason: str | None = None
    new_uncertain: int = 0  # Uncertain pieces not present in the previous reading.
    # Thumbnails of uncertain pieces from this reading, so the next reading can identify those already present.
    thumbs: tuple = field(default=(), compare=False, repr=False)
    # Cells missed by this reading: unexplained artless cells and new uncertain pieces.
    unreadable: frozenset = field(default=frozenset(), compare=False)
    tooltip: frozenset = frozenset()

    @property
    def complete(self) -> bool:
        return self.quality is Quality.COMPLETE

    def with_tooltip(self, cells: frozenset) -> "Assessment":
        if not cells:
            return self
        return replace(self, quality=Quality.PARTIAL, tooltip=cells, unreadable=self.unreadable | cells)


def failed(reason: str) -> Assessment:
    return Assessment(Quality.FAILED, reason=reason)


def flat_cells(frame: np.ndarray) -> set[tuple[int, int]]:
    """Occupied cells (tinted corners) with a plain center, excluding the text corners."""
    h, w = frame.shape[:2]
    cw, ch = w / COLS, h / ROWS
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    out = set()
    for r in range(ROWS):
        for c in range(COLS):
            y0, y1, x0, x1 = round(r * ch), round((r + 1) * ch), round(c * cw), round((c + 1) * cw)
            cell = frame[y0:y1, x0:x1].astype(np.int16)
            a, b = max(1, int(cell.shape[0] * 0.06)), max(3, int(cell.shape[0] * 0.2))
            corners = np.concatenate([cell[a:b, a:b].reshape(-1, 3), cell[-b:-a, -b:-a].reshape(-1, 3)])
            color = np.median(corners, axis=0)
            if color.max() - color.min() < _TINTED:
                continue
            core = gray[y0:y1, x0:x1]
            height, width = core.shape
            m = max(2, int(height * 0.15))
            mask = np.zeros((height, width), bool)
            mask[m:height - m, m:width - m] = True
            mask[:round(height * 0.38), :round(width * 0.42)] = False
            mask[round(height * 0.62):, round(width * 0.55):] = False
            pixels = core[mask]
            if pixels.size and float(pixels.std()) < _FLAT:
                out.add((r, c))
    return out


def _cells(f: Footprint) -> list[tuple[int, int]]:
    return [(r, c) for r in range(f.row, f.row + f.height) for c in range(f.col, f.col + f.width)]


def _with_art(f: Footprint, flat: set[tuple[int, int]]) -> set[tuple[int, int]]:
    """Plain cells explained by the piece (larger than 1x1 with art in another cell).

    Does not explain signs of an erased cell that the segmenter joined to a neighboring item:
    an entire plain column, an entire plain row in a piece up to 2 rows tall, a completely plain
    top row, or, in a one-column piece, a plain cell above the last row. In the 95 real
    complete grids, plain rows occur only in items 3 or 4 rows tall (bow, staff), never in the
    top row (only the last row in a one-column piece), and plain columns never occur."""
    cells = _cells(f)
    if len(cells) == 1 or all(cell in flat for cell in cells):
        return set()
    rows = range(f.row, f.row + f.height)
    cols = range(f.col, f.col + f.width)
    bottom = f.row + f.height - 1
    bare_cols = {c for c in cols if all((r, c) in flat for r in rows)}
    bare_rows = {r for r in rows if all((r, c) in flat for c in cols)
                 and (f.height <= 2 or r == f.row or (f.width == 1 and r != bottom))}
    return {(r, c) for r, c in cells if c not in bare_cols and r not in bare_rows}


def _thumb(frame: np.ndarray, f: Footprint) -> np.ndarray:
    h, w = frame.shape[:2]
    y0, y1 = round(f.row * h / ROWS), round((f.row + f.height) * h / ROWS)
    x0, x1 = round(f.col * w / COLS), round((f.col + f.width) * w / COLS)
    gray = cv2.cvtColor(frame[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
    return cv2.resize(gray, (_THUMB * f.width, _THUMB * f.height), interpolation=cv2.INTER_AREA).astype(np.float32)


def _known(thumb: np.ndarray, known: list[np.ndarray]) -> bool:
    """Same crop in a previous reading at any position. Each one matches at most once."""
    for i, old in enumerate(known):
        if old.shape == thumb.shape and float(np.abs(old - thumb).mean()) <= SAME_DELTA:
            known.pop(i)
            return True
    return False


def assess(frame: np.ndarray, result: SnapshotResult,
           others: tuple[tuple[Footprint, bool], ...] | None, known: tuple = (),
           values: tuple[Footprint, ...] = ()) -> Assessment:
    """Quality of a grid reading.

    `others`: non-valuable pieces from the unique reader (outline, whether common equipment).
    None when only the currency reader ran. `known`: thumbnails of uncertain pieces from the
    previous reading (`Assessment.thumbs`). `values`: outlines of pieces the unique
    reader recognized as valuable.

    `blank` counts cells without art. Every plain 1x1 cell counts, even if "recognized". An erased
    cell can match plain currency art (real case 134008, read as Splinter of
    Esh), and the segmenter sometimes does not even see it as occupied. Exclude only plain cells within
    a larger piece that has art in another cell (`_with_art`). Real complete grids include equipment
    with up to 75% plain cells (bow, diagonal staff), similar to a helmet with only
    its sockets drawn (67%). Other cells in the frame deal with this case, because they
    load together."""
    flat = flat_cells(frame)
    explained: set[tuple[int, int]] = set()
    for footprint in list(values) + [f for f, _ in others or ()]:
        explained.update(_with_art(footprint, flat))
    blank = len(flat - explained)
    if others is None:
        # Without the unique reader there is no way to distinguish equipment from valuables, so only
        # an artless cell makes the reading partial. The others count as uncertain in the log.
        uncertain = sum(1 for item in result.items if item.item_id is None and (item.row, item.col) not in flat)
        quality = Quality.PARTIAL if blank else Quality.COMPLETE
        return Assessment(quality, uncertain, blank, 0, "células sem arte" if blank else None,
                          unreadable=frozenset(flat - explained))
    uncertain = gear = 0
    left, thumbs, fresh, unread = list(known), [], 0, set(flat - explained)
    for footprint, common in others:
        cells = _cells(footprint)
        if all(cell in flat for cell in cells):
            continue  # No art. Already included in `blank`.
        if common:
            gear += 1
        else:
            uncertain += 1
            thumb = _thumb(frame, footprint)
            thumbs.append(thumb)
            if not _known(thumb, left):
                fresh += 1
                unread.update(cells)
    reasons = [text for count, text in ((blank, "células sem arte"), (fresh, "itens sem leitura")) if count]
    quality = Quality.PARTIAL if reasons else Quality.COMPLETE
    return Assessment(quality, uncertain, blank, gear, " e ".join(reasons) or None, fresh, tuple(thumbs),
                      frozenset(unread))
