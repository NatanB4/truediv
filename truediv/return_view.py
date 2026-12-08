"""Partial return resolved by passive reading. Count only what the return image supports.

The return image shows which cells were occupied. When a complete passive reading resolves a
partial return, the return inventory consists of the readable part of the return plus the items the passive reader found
in cells occupied (tinted background) and unreadable on return, with each piece entirely within
those cells. An item in a cell empty on the return image is never loot for that entry (it came from the stash afterward).
A piece crossing that boundary or touching an unreadable cell without an occupied background (map text
over an empty cell, where a Headhunter and divine from the stash landed in one measurement),
or an occupied unreadable cell that became empty, makes the return unconfirmable and leaves the entry unread.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import NamedTuple

import cv2
import numpy as np

from truediv.capture_art import cell_art
from truediv.consumption_review import PendingCells
from truediv.contracts import SnapshotResult, WAYSTONE_LEVEL_PENDING
from truediv.loot_diff import gained, merge
from truediv.quote_age import UNIT_IDS
from truediv.read_quality import Assessment, flat_cells
from truediv.quotes import Inventory, Stack, removed, resized
from truediv.segmenter import Footprint

ROWS, COLS = 5, 12
_EMPTY_STD = 8.0  # Empty cell: plain gray background (deviation ~3). Overlaid text or tooltip puts it above 20.

Cells = frozenset[tuple[int, int]]


class PartialReturn(NamedTuple):
    frame: np.ndarray
    result: SnapshotResult
    values: tuple
    others: tuple | None
    inventory: Inventory
    tooltip: Cells


@dataclass(frozen=True)
class ReturnImage:
    legible: Inventory  # What the return reading found.
    unknown: Cells  # Cells that are neither empty nor read.
    tinted: Cells  # Cells with an occupied-cell background.
    tooltip: Cells = frozenset()
    original: tuple[Piece, ...] = ()


@dataclass(frozen=True)
class Piece:
    cells: Cells
    key: str | None  # None: common equipment or a piece without a valuable item.
    quantity: int = 0
    legible: bool = True  # False: piece the reader did not classify (possibly valuable).
    pending: tuple[str, str] | None = None  # Key and name when only the quantity is missing.


def _cells(f: Footprint) -> Cells:
    return frozenset((r, c) for r in range(f.row, f.row + f.height) for c in range(f.col, f.col + f.width))


def empty_cells(frame: np.ndarray, tinted: Cells) -> Cells:
    """Clearly empty cells: no occupied-cell background and a plain center."""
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
    """Positioned pieces that were read: currency from the currency reader, valuables, and other pieces."""
    out = [Piece(frozenset({(i.row, i.col)}), i.item_id, i.quantity) for i in result.items if i.confirmed]
    out += [Piece(frozenset({(i.row, i.col)}), None,
                  pending=(key, i.name) if (key := i.pending_quantity_id) and i.name else None)
            for i in result.items
            if i.name == WAYSTONE_LEVEL_PENDING or (i.art_read and i.quantity is None)]
    out += [Piece(_cells(f), key, quantity) for f, key, quantity in values]
    out += [Piece(_cells(f), None, 0, common) for f, common in others or ()]
    return out


def pending_quantities(read: Iterable[Piece]) -> dict[str, str]:
    return dict(piece.pending for piece in read if piece.pending is not None)


def pending_cells(read: Iterable[Piece]) -> PendingCells:
    slots: dict[str, set[tuple[int, int]]] = {}
    for piece in read:
        if piece.pending is not None:
            slots.setdefault(piece.pending[0], set()).update(piece.cells)
    return {key: tuple(sorted(cells)) for key, cells in slots.items()}


def return_image(frame: np.ndarray, result: SnapshotResult, values: tuple, others: tuple | None,
                 legible: Inventory, tooltip: Cells = frozenset()) -> ReturnImage:
    tinted, flat = frozenset(cell_art(frame)), flat_cells(frame)
    back = pieces(result, values, others)
    blocked = expand_cover(tooltip, back)
    read = frozenset().union(*(p.cells for p in back if p.legible and not p.cells <= flat and not p.cells & blocked))
    every = frozenset((r, c) for r in range(ROWS) for c in range(COLS))
    unknown = (every - empty_cells(frame, tinted) - read) | blocked
    return ReturnImage(without_covered(legible, back, blocked), unknown, tinted, blocked, tuple(back))


def expand_cover(cells: Cells, *reads) -> Cells:
    """A piece crossing the boundary cannot be split for the diff on either side."""
    pieces = [piece.cells for read in reads for piece in read if len(piece.cells) > 1]
    while True:
        expanded = cells.union(*(slots for slots in pieces if slots & cells))
        if expanded == cells:
            return expanded
        cells = expanded


def without_covered(inventory: Inventory, read, covered: Cells) -> Inventory:
    visible = dict(inventory)
    for piece in read:
        if not piece.cells & covered or piece.key not in visible:
            continue
        stack = visible[piece.key]
        rest = removed(stack, resized(stack, piece.quantity))
        if rest is None:
            del visible[piece.key]
        else:
            visible[piece.key] = rest
    return visible


def reconcile_loot(total: Inventory, partial: Inventory, full: Inventory) -> tuple[Inventory, Inventory, Inventory]:
    """Adjusts the entry balance and preserves prices for units already counted."""
    increment = gained(partial, full)
    retained = {}
    totals = dict(total)
    for key, stack in partial.items():
        quantity = min(stack.quantity, full[key].quantity) if key in full else 0
        if quantity:
            retained[key] = resized(stack, quantity)
        if quantity < stack.quantity and key in totals:
            rest = removed(totals[key], resized(stack, stack.quantity - quantity))
            if rest is None:
                del totals[key]
            else:
                totals[key] = rest
    return merge(totals, increment), merge(retained, increment), increment


def resolve(image: ReturnImage, passive: list[Piece], inventory: Inventory) -> Inventory | None:
    """Return inventory confirmed by the passive reader. None if passive reading disagrees with the image."""
    found: dict[str, int] = {}
    covered: set[tuple[int, int]] = set()
    hidden = (image.unknown & image.tinted) - image.tooltip  # Occupancy confirmed outside the tooltip.
    for piece in passive:
        if not piece.cells & image.unknown:
            continue
        if not piece.cells <= hidden | image.tooltip:
            return None  # Crosses the boundary, or touches a cell without an occupied background (it may be from the stash).
        covered |= piece.cells
        if piece.key is not None:
            found[piece.key] = found.get(piece.key, 0) + piece.quantity
    if hidden - covered:
        return None  # An unreadable item was there and disappeared before passive reading.
    view = without_covered(image.legible, (piece for piece in image.original if not piece.cells & image.tooltip), covered)
    for key, quantity in found.items():
        quantity += view[key].quantity if key in view else 0
        stack = inventory.get(key)
        if stack is not None and key in UNIT_IDS:
            view[key] = resized(stack, quantity)
        else:
            # Keep the legacy valuation for other recovered items, where zero means no quote.
            view[key] = Stack(quantity, stack.value_divine_unit if stack is not None else 0.0)
    return view


def view_pieces(image: ReturnImage, back: list[Piece], passive: list[Piece]) -> list[Piece]:
    """Pieces of the inventory assembled by `resolve`: return pieces plus those read passively in unreadable cells."""
    recovered = [piece for piece in passive if piece.cells & image.unknown]
    replaced = image.tooltip.union(*(piece.cells for piece in recovered))
    return [*(piece for piece in back if not piece.cells & replaced), *recovered]


def reconciled_evidence(part: PartialReturn, image: ReturnImage, frame: np.ndarray, result: SnapshotResult,
                        passive: list[Piece], quality: Assessment) -> tuple[np.ndarray, SnapshotResult, Assessment]:
    """Use return pixels for visible items and the later frame only for accepted recovery cells."""
    recovered = frozenset().union(*(piece.cells for piece in passive if piece.cells & image.unknown))
    occupied = frozenset(cell_art(frame)) | frozenset().union(*(piece.cells for piece in passive))
    cleared = image.tooltip & empty_cells(frame, occupied)
    evidence = part.frame.copy()
    for row, col in recovered | cleared:
        a, b, c, d = _bounds(evidence, row, col)
        y0, y1, x0, x1 = _bounds(frame, row, col)
        pixels = frame[y0:y1, x0:x1]
        if pixels.shape[:2] != (b - a, d - c):
            pixels = cv2.resize(pixels, (d - c, b - a))
        evidence[a:b, c:d] = pixels
    recognized = replace(result, items=[item for item in part.result.items if (item.row, item.col) not in recovered | cleared]
                         + [item for item in result.items if (item.row, item.col) in recovered])
    remaining = image.unknown - recovered - cleared
    return evidence, recognized, replace(quality, unreadable=remaining, tooltip=image.tooltip & remaining)


def _bounds(frame: np.ndarray, row: int, col: int) -> tuple[int, int, int, int]:
    height, width = frame.shape[:2]
    return (round(row * height / ROWS), round((row + 1) * height / ROWS),
            round(col * width / COLS), round((col + 1) * width / COLS))


def confirm(image: ReturnImage, result: SnapshotResult, values: tuple, others: tuple | None,
            inventory: Inventory) -> tuple[Inventory | None, bool]:
    """(return inventory, whether the return was left unread) for the passive reading that resolves the pending return."""
    view = resolve(image, pieces(result, values, others), inventory)
    return view, view is None
