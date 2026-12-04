"""Free space in the 12x5 inventory (nearly-full inventory notice, F7)."""

from collections.abc import Iterable

from truediv.contracts import SnapshotResult

ROWS, COLS = 5, 12
CELLS = ROWS * COLS


def covered(footprints: Iterable) -> int:
    """Grid cells covered by pieces (`row`, `col`, `width`, `height`). Overlap counts once."""
    cells = set()
    for f in footprints:
        for row in range(max(0, f.row), min(ROWS, f.row + f.height)):
            for col in range(max(0, f.col), min(COLS, f.col + f.width)):
                cells.add((row, col))
    return len(cells)


def free_cells(result: SnapshotResult) -> int:
    """Free cells in the reading: from the outlines (unique reader) or empty cells reported by the currency reader."""
    if result.occupied_cells is not None:
        return max(0, CELLS - result.occupied_cells)
    return max(0, min(CELLS, result.empty_cells))
