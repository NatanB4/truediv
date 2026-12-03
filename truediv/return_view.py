"""Volta lida pela metade e resolvida pela passiva: só conta o que a imagem da volta permite.

A imagem da volta diz quais células estavam ocupadas. Quando a passiva completa resolve uma
volta parcial, o inventário da volta é: a parte legível da volta + os itens que a passiva leu
nas células que estavam ocupadas (fundo tingido) e ilegíveis na volta, com a peça inteira dentro
delas. Item em célula vazia na imagem da volta nunca é loot dessa entrada (veio do baú depois).
Peça que cruza essa borda ou encosta numa célula ilegível sem fundo de ocupada (texto do mapa
por cima de uma célula vazia: num caso de medição, o Headhunter e o divine do baú caíram ali),
ou célula ocupada e ilegível que sumiu: a volta não é confirmável e a entrada fica não lida.
"""

from dataclasses import dataclass

import cv2
import numpy as np

from truediv.capture_art import cell_art
from truediv.consumption_review import PendingCells
from truediv.contracts import SnapshotResult, WAYSTONE_LEVEL_PENDING
from truediv.read_quality import flat_cells
from truediv.runs import Inventory, Stack
from truediv.segmenter import Footprint

ROWS, COLS = 5, 12
_EMPTY_STD = 8.0  # célula vazia: fundo cinza liso (desvio ~3); texto ou tooltip por cima passa de 20

Cells = frozenset[tuple[int, int]]


@dataclass(frozen=True)
class ReturnImage:
    legible: Inventory  # o que a volta leu
    unknown: Cells  # células nem vazias nem lidas
    tinted: Cells  # células com fundo de ocupada


@dataclass(frozen=True)
class Piece:
    cells: Cells
    key: str | None  # None: equipamento comum ou peça sem item de valor
    quantity: int = 0
    legible: bool = True  # False: peça que o leitor não classificou (item que pode ter valor)
    pending: tuple[str, str] | None = None  # chave e nome quando só a quantidade falta


def _cells(f: Footprint) -> Cells:
    return frozenset((r, c) for r in range(f.row, f.row + f.height) for c in range(f.col, f.col + f.width))


def empty_cells(frame: np.ndarray, tinted: Cells) -> Cells:
    """Células claramente vazias: sem fundo de ocupada e com o miolo liso."""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    out = set()
    for r in range(ROWS):
        for c in range(COLS):
            if (r, c) in tinted:
                continue
            y0, y1, x0, x1 = round(r * h / ROWS), round((r + 1) * h / ROWS), round(c * w / COLS), round((c + 1) * w / COLS)
            m = max(2, (y1 - y0) // 6)
            if float(gray[y0 + m:y1 - m, x0 + m:x1 - m].std()) < _EMPTY_STD:
                out.add((r, c))
    return frozenset(out)


def pieces(result: SnapshotResult, values: tuple, others: tuple | None) -> list[Piece]:
    """Peças lidas com posição: moedas do leitor de moedas, itens de valor e as outras peças."""
    out = [Piece(frozenset({(i.row, i.col)}), i.item_id, i.quantity) for i in result.items if i.item_id]
    out += [Piece(frozenset({(i.row, i.col)}), None,
                  pending=(i.pending_item_id, i.name) if i.pending_item_id and i.name else None)
            for i in result.items
            if i.name == WAYSTONE_LEVEL_PENDING or (i.art_read and i.quantity is None)]
    out += [Piece(_cells(f), key, quantity) for f, key, quantity in values]
    out += [Piece(_cells(f), None, 0, common) for f, common in others or ()]
    return out


def pending_quantities(read: list[Piece]) -> dict[str, str]:
    return dict(piece.pending for piece in read if piece.pending is not None)


def pending_cells(read: list[Piece]) -> PendingCells:
    slots: dict[str, set[tuple[int, int]]] = {}
    for piece in read:
        if piece.pending is not None:
            slots.setdefault(piece.pending[0], set()).update(piece.cells)
    return {key: tuple(sorted(cells)) for key, cells in slots.items()}


def return_image(frame: np.ndarray, result: SnapshotResult, values: tuple, others: tuple | None,
                 legible: Inventory) -> ReturnImage:
    tinted, flat = frozenset(cell_art(frame)), flat_cells(frame)
    read = frozenset().union(frozenset(), *(p.cells for p in pieces(result, values, others)
                                            if p.legible and not p.cells <= flat))
    every = frozenset((r, c) for r in range(ROWS) for c in range(COLS))
    return ReturnImage(dict(legible), every - empty_cells(frame, tinted) - read, tinted)


def resolve(image: ReturnImage, passive: list[Piece], inventory: Inventory) -> Inventory | None:
    """Inventário da volta confirmado pela passiva; None se a passiva não bate com a imagem."""
    found: dict[str, int] = {}
    covered: set[tuple[int, int]] = set()
    hidden = image.unknown & image.tinted  # ocupadas e ilegíveis: o que a volta não leu
    for piece in passive:
        if not piece.cells & image.unknown:
            continue
        if not piece.cells <= hidden:
            return None  # cruza a borda, ou encosta numa célula sem fundo de ocupada (pode ser baú)
        covered |= piece.cells
        if piece.key is not None:
            found[piece.key] = found.get(piece.key, 0) + piece.quantity
    if hidden - covered:
        return None  # havia item ilegível ali e ele sumiu antes da passiva
    view = dict(image.legible)
    for key, quantity in found.items():
        unit = inventory[key].value_divine_unit if key in inventory else 0.0
        view[key] = Stack(quantity + (view[key].quantity if key in view else 0), unit)
    return view


def view_pieces(image: ReturnImage, back: list[Piece], passive: list[Piece]) -> list[Piece]:
    """As peças do inventário que `resolve` monta: as da volta mais as da passiva nas células ilegíveis."""
    return [*back, *(piece for piece in passive if piece.cells & image.unknown)]


def confirm(image: ReturnImage, result: SnapshotResult, values: tuple, others: tuple | None,
            inventory: Inventory) -> tuple[Inventory | None, bool]:
    """(inventário da volta, a volta ficou não lida?) para a passiva que resolve a pendência."""
    view = resolve(image, pieces(result, values, others), inventory)
    return view, view is None
