"""Cells the reader did not recognize: crops, filtering empty cells, and checking whether they were already in the baseline.

Only unrecognized cells that appeared in the map go to the dashboard. An unknown cell
already present in the baseline reading (same crop at any position) does not count
as loot. Nearly plain cells are misread empty cells and never appear.
"""

from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from truediv.contracts import SnapshotResult, WAYSTONE_LEVEL_PENDING
from truediv.image_file import write_png
from truediv.vision import _grid_edges

ROWS, COLS = 5, 12
MIN_STD = 8.0  # Center standard deviation below this means the cell is empty.
SAME_DELTA = 6.0  # Maximum mean thumbnail difference for two crops of the same item.
_THUMB = (24, 24)
KEPT_READS = 8  # Recent readings whose unknown cells are retained in memory (possible baselines).


@dataclass(frozen=True)
class UnknownCell:
    row: int
    col: int
    quantity: int | None
    crop: np.ndarray | None = field(repr=False, compare=False)
    thumb: np.ndarray | None = field(repr=False, compare=False)
    waystone: bool = False
    pending_item_id: str | None = None
    name: str | None = None
    confidence_only: bool = False
    stack_side: str | None = None

    def same(self, other: "UnknownCell") -> bool:
        return (self.thumb is not None and other.thumb is not None and self.waystone == other.waystone
                and (self.quantity is None) == (other.quantity is None)
                and float(np.abs(self.thumb - other.thumb).mean()) <= SAME_DELTA)


def _thumb(crop: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
    return cv2.resize(gray, _THUMB, interpolation=cv2.INTER_AREA).astype(np.float32)


def unknown_cells(frame: np.ndarray, result: SnapshotResult,
                  skip: frozenset[tuple[int, int]] = frozenset()) -> list[UnknownCell]:
    """Crops of occupied cells with an unresolved identity or quantity."""
    height, width = frame.shape[:2]
    xs, ys = _grid_edges(0, width, COLS), _grid_edges(0, height, ROWS)
    cells = []
    for item in result.items:
        if item.confirmed or (item.row, item.col) in skip or not (0 <= item.row < ROWS and 0 <= item.col < COLS):
            continue
        crop = frame[ys[item.row]:ys[item.row + 1], xs[item.col]:xs[item.col + 1]]
        h, w = crop.shape[:2]
        core = crop[h // 5:h - h // 5, w // 5:w - w // 5]
        waystone = item.name == WAYSTONE_LEVEL_PENDING
        if not waystone and item.quantity is not None and (core.size == 0 or float(core.std()) < MIN_STD):
            continue
        quantity = None if item.quantity is None else max(1, int(item.quantity))
        pending = item.pending_quantity_id
        cells.append(UnknownCell(item.row, item.col, quantity, crop.copy(), _thumb(crop), waystone,
                                 pending, item.name if pending else item.suggested_name))
    return cells


def new_in_map(after: list[UnknownCell], base: list[UnknownCell]) -> list[UnknownCell]:
    """Unknown cells from the return that were absent from the baseline (each baseline cell matches at most once)."""
    left = list(base)
    fresh = []
    for cell in after:
        match = next((i for i, old in enumerate(left) if cell.same(old)), None)
        if match is None:
            fresh.append(cell)
        else:
            left.pop(match)
    return fresh


def save_crop(cell: UnknownCell, folder: Path, name: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.png"
    write_png(path, cell.crop)
    return path


class RecentUnknowns:
    """Unknown cells from recent readings, by reading ID, for comparison with the baseline."""

    def __init__(self) -> None:
        self._reads: dict[int, list[UnknownCell]] = {}

    def keep(self, read_id: int, cells: list[UnknownCell], *, keep: int | None = None) -> None:
        self._reads[read_id] = cells
        while len(self._reads) > KEPT_READS:
            self._reads.pop(next(read for read in self._reads if read != keep))

    def of(self, read_id: object) -> list[UnknownCell]:
        return self._reads.get(read_id, []) if isinstance(read_id, int) else []
