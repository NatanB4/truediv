"""Células que o leitor não reconheceu: recorte, filtro de vazias e "já estava na base".

Só as células não reconhecidas que apareceram no mapa vão para a dashboard: uma célula
desconhecida que já estava na leitura usada como base (mesmo recorte, em qualquer posição)
não é loot. Células quase lisas são vazias mal lidas e nunca aparecem.
"""

from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from truediv.contracts import SnapshotResult, WAYSTONE_LEVEL_PENDING
from truediv.image_file import write_png
from truediv.vision import _grid_edges

ROWS, COLS = 5, 12
MIN_STD = 8.0  # miolo com desvio padrão abaixo disso é célula vazia
SAME_DELTA = 6.0  # diferença média da miniatura até a qual dois recortes são o mesmo item
_THUMB = (24, 24)
KEPT_READS = 8  # leituras recentes cujos desconhecidos ficam na memória (bases possíveis)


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

    def same(self, other: "UnknownCell") -> bool:
        return (self.thumb is not None and other.thumb is not None and self.waystone == other.waystone
                and (self.quantity is None) == (other.quantity is None)
                and float(np.abs(self.thumb - other.thumb).mean()) <= SAME_DELTA)


def _thumb(crop: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
    return cv2.resize(gray, _THUMB, interpolation=cv2.INTER_AREA).astype(np.float32)


def unknown_cells(frame: np.ndarray, result: SnapshotResult,
                  skip: frozenset[tuple[int, int]] = frozenset()) -> list[UnknownCell]:
    """Recortes das células ocupadas sem item reconhecido (sem as que parecem vazias)."""
    height, width = frame.shape[:2]
    xs, ys = _grid_edges(0, width, COLS), _grid_edges(0, height, ROWS)
    cells = []
    for item in result.items:
        if item.item_id is not None or (item.row, item.col) in skip or not (0 <= item.row < ROWS and 0 <= item.col < COLS):
            continue
        crop = frame[ys[item.row]:ys[item.row + 1], xs[item.col]:xs[item.col + 1]]
        h, w = crop.shape[:2]
        core = crop[h // 5:h - h // 5, w // 5:w - w // 5]
        waystone = item.name == WAYSTONE_LEVEL_PENDING
        if not waystone and item.quantity is not None and (core.size == 0 or float(core.std()) < MIN_STD):
            continue
        quantity = None if item.quantity is None else max(1, int(item.quantity))
        cells.append(UnknownCell(item.row, item.col, quantity, crop.copy(), _thumb(crop), waystone,
                                 item.pending_item_id, item.name if item.pending_item_id else None))
    return cells


def new_in_map(after: list[UnknownCell], base: list[UnknownCell]) -> list[UnknownCell]:
    """Desconhecidas da volta que não estavam na base (cada uma da base casa uma vez só)."""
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
    """Desconhecidos das últimas leituras, pelo id da leitura (para comparar com a base)."""

    def __init__(self) -> None:
        self._reads: dict[int, list[UnknownCell]] = {}

    def keep(self, read_id: int, cells: list[UnknownCell]) -> None:
        self._reads[read_id] = cells
        while len(self._reads) > KEPT_READS:
            self._reads.pop(next(iter(self._reads)))

    def of(self, read_id: object) -> list[UnknownCell]:
        return self._reads.get(read_id, []) if isinstance(read_id, int) else []
