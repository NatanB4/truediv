"""Reading with the mouse still over an item. Its tooltip covers part of the grid, so the icon test
never passes (live test at 2026-11-26 13:01: the baseline stayed dirty until the map).

The rest of the grid is read normally. Hidden cells (`covered_cells`: under the dark tooltip box,
or occupied in the last reading and now without art) reuse pieces from the previous complete reading
as long as no actual change seen since then crossed those cells (a manual change outside the tooltip box
in both frames around the jump), and pieces from both now and then are entirely inside or entirely
outside the hidden area. If that is impossible, the overlay asks the player to move the mouse off
the items.
"""

import numpy as np

from truediv.return_view import Piece
from truediv.runs import Inventory, Stack

ROWS, COLS = 5, 12
_TINTED = 10  # Occupied cells have tinted backgrounds. Empty cells and the tooltip box do not.
_EMPTY_STD = 8.0  # Empty cell: flat gray background (deviation ~3). A tooltip box with text exceeds 20.
_BOX_MAX_MEAN = 70  # The tooltip box is dark (map text at 115000: mean of 20–39 per cell).


def _cell(frame: np.ndarray, r: int, c: int) -> np.ndarray:
    h, w = frame.shape[:2]
    return frame[round(r * h / ROWS):round((r + 1) * h / ROWS), round(c * w / COLS):round((c + 1) * w / COLS)]


def is_box(frame: np.ndarray, cell: tuple[int, int]) -> bool:
    """Cell under the tooltip box: dark, without an occupied-cell background, and with texture (text)."""
    return _state(frame, cell) == "box"


def flips(before: np.ndarray, after: np.ndarray, cells) -> frozenset:
    """Cells whose occupancy changed between two frames (occupied background ↔ plain empty, in either
    direction) outside the tooltip box. An item was removed or put where there had been none."""
    out = set()
    for cell in cells:
        a, b = _state(before, cell), _state(after, cell)
        if {a, b} == {"tinted", "empty"}:
            out.add(cell)
    return frozenset(out)


def since_first(first: np.ndarray, read: np.ndarray) -> tuple[str | None, frozenset]:
    """The first frame after opening versus the later complete reading. Only icons can appear between
    the two. Returns (reason, cells).

    Reasons the reading cannot prove that the inventory matches the first frame: `item_after_open` (empty cell
    now containing an item), `item_gone_after_open` (occupied cell that became empty), or `hidden_at_open`
    (cell hidden by a tooltip or text in the first frame that now shows an item, making it impossible to tell
    if it was already there). With no reason, the cells are the ones occupied in both frames, and their stack counts
    must still match (`stack_changes`). An untinted part of a large item stays identical across both frames
    and does not count. The tint of an occupied cell appears before the art."""
    both = set()
    for cell in ((r, c) for r in range(ROWS) for c in range(COLS)):
        before, after = _state(first, cell), _state(read, cell)
        if before == "empty" and after != "empty":
            return "item_after_open", frozenset({cell})
        if before == "tinted" and after == "empty":
            return "item_gone_after_open", frozenset({cell})
        if before in ("box", "other") and after == "tinted":
            return "hidden_at_open", frozenset({cell})
        if before == "tinted":
            both.add(cell)
    return None, frozenset(both)


def stack_changes(first: np.ndarray, read: np.ndarray, cells, quantity) -> frozenset:
    """Cells whose stack count in the first frame differs from the reading. `quantity(crop)` reads the count from
    the corner (the game draws it before the art). Without a reader, a changed cell cannot be verified."""
    out = set()
    for cell in cells:
        before, after = _cell(first, *cell), _cell(read, *cell)
        if np.array_equal(before, after):
            continue  # Same image means the same count.
        before_count, after_count = (None, None) if quantity is None else (quantity(before), quantity(after))
        if before_count is None or after_count is None or before_count != after_count:
            out.add(cell)
    return frozenset(out)


def loading_stack_changes(frame: np.ndarray, cells, pieces: list[Piece], quantity) -> frozenset:
    """Checks stack counts for icons still loading. An unreadable count also requires rereading."""
    if quantity is None or not cells:
        return frozenset()
    changed = set()
    for piece in pieces:
        if piece.key is None or len(piece.cells) != 1 or piece.quantity is None:
            continue
        for cell in piece.cells & cells:
            if quantity(_cell(frame, *cell)) != piece.quantity:
                changed.add(cell)
    return frozenset(changed)


def _state(frame: np.ndarray, cell: tuple[int, int]) -> str:
    patch = _cell(frame, *cell).astype(np.int16)
    a, b = max(1, int(patch.shape[0] * 0.06)), max(3, int(patch.shape[0] * 0.2))
    corners = np.concatenate([patch[a:b, a:b].reshape(-1, 3), patch[-b:-a, -b:-a].reshape(-1, 3)])
    color = np.median(corners, axis=0)
    if color.max() - color.min() >= _TINTED:
        return "tinted"
    m = max(2, patch.shape[0] // 6)
    core = patch[m:-m, m:-m].mean(axis=2)
    if float(core.std()) < _EMPTY_STD:
        return "empty"
    return "box" if float(core.mean()) < _BOX_MAX_MEAN else "other"


def covered_cells(frame: np.ndarray, read_busy: frozenset, missing=(), changed=None) -> frozenset:
    """Hidden cells: cells under the tooltip box (occupied or not in the last reading), and cells occupied in the last
    reading but now without art, among those that changed since then (`changed`, None = all).
    A dark, untinted part of a large item (armor, sockets) stays as it was in the last reading and is
    not a tooltip. In real captures, 54 of 89 have such cells. A plain empty cell is not hidden."""
    cells = changed if changed is not None else {(r, c) for r in range(ROWS) for c in range(COLS)}
    box = {cell for cell in cells if is_box(frame, cell)}
    return frozenset(box | (set(missing) & read_busy & set(cells)))


def compose(now: list[Piece], last: list[Piece], covered: frozenset, unreadable: frozenset) -> list[Piece] | None:
    """Grid pieces, with covered pieces from the last reading. None if they cannot be assembled."""
    if not unreadable <= covered:
        return None  # An unreadable cell outside the tooltip makes this a genuinely partial reading.
    pieces = []
    for piece in now:
        if piece.cells & covered:
            if not piece.cells <= covered:
                return None  # The piece crosses the tooltip boundary and cannot be split.
            continue  # Anything under the tooltip now is skipped.
        pieces.append(piece)
    for piece in last:
        if piece.cells & covered:
            if not piece.cells <= covered:
                return None
            pieces.append(piece)
    return pieces


def inventory_of(pieces: list[Piece], *units: Inventory) -> Inventory:
    """Inventory of pieces, with the unit value from the first source that knows each item."""
    counts: dict[str, int] = {}
    for piece in pieces:
        if piece.key is not None:
            counts[piece.key] = counts.get(piece.key, 0) + piece.quantity
    out = {}
    for key, quantity in counts.items():
        unit = next((source[key].value_divine_unit for source in units if key in source), 0.0)
        out[key] = Stack(quantity, unit)
    return out
