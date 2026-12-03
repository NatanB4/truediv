"""Espaço livre no inventário 12x5 (aviso de inventário quase cheio, F7)."""

from collections.abc import Iterable

from truediv.contracts import SnapshotResult

ROWS, COLS = 5, 12
CELLS = ROWS * COLS


def covered(footprints: Iterable) -> int:
    """Células da grade cobertas pelas peças (`row`, `col`, `width`, `height`); sobreposição conta uma vez."""
    cells = set()
    for f in footprints:
        for row in range(max(0, f.row), min(ROWS, f.row + f.height)):
            for col in range(max(0, f.col), min(COLS, f.col + f.width)):
                cells.add((row, col))
    return len(cells)


def free_cells(result: SnapshotResult) -> int:
    """Células livres da leitura: pelo contorno (leitor de únicos) ou pelas vazias do leitor de moedas."""
    if result.occupied_cells is not None:
        return max(0, CELLS - result.occupied_cells)
    return max(0, min(CELLS, result.empty_cells))
