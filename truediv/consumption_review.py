"""Inventory quantities missing from the entry consumption calculation."""

from dataclasses import dataclass
from enum import StrEnum
import json

from truediv.loot_diff import lost
from truediv.quotes import Inventory, Stack, combined, resized, stack_from_json, stack_json

PendingCells = dict[str, tuple[tuple[int, int], ...]]
EMPTY_STACK = Stack(0, 0.0)


class Side(StrEnum):
    PREVIOUS = "previous"
    ENTRY = "entry"


@dataclass(frozen=True)
class QuantityReview:
    key: str
    name: str
    side: Side
    peer: Stack | None  # The other reading. None if it also needs a label.
    read: Stack  # Subtotal already read on this side, excluding pending stacks.
    ref: object | None
    cell: tuple[int, int] | None

    def evidence(self) -> str:
        return json.dumps([self.side, stack_json(self.peer) if self.peer is not None else None, stack_json(self.read)])


def read_evidence(raw: str) -> tuple[Side, Stack | None, Stack | None]:
    where, peer, *subtotal = json.loads(raw)
    return Side(where), stack_from_json(peer) if peer is not None else None, (
        stack_from_json(subtotal[0]) if subtotal else None)


def reviews(before: Inventory, after: Inventory, before_pending: dict[str, str], after_pending: dict[str, str],
            before_ref: object, after_ref: object,
            before_cells: PendingCells, after_cells: PendingCells) -> tuple[QuantityReview, ...]:
    return tuple(
        QuantityReview(key, name, side, None if key in peer_pending else peer.get(key, EMPTY_STACK),
                       known.get(key, EMPTY_STACK), ref, cell)
        for side, pending, known, peer, peer_pending, ref, cells in (
            (Side.PREVIOUS, before_pending, before, after, after_pending, before_ref, before_cells),
            (Side.ENTRY, after_pending, after, before, before_pending, after_ref, after_cells),
        )
        for key, name in pending.items()
        for cell in cells.get(key) or (None,)
    )


def difference(key: str, rows: list[tuple[str, Stack | None]]) -> Inventory:
    """The same differences the tracker uses. Without both quantities, the item remains excluded."""
    sides: dict[Side, Stack] = {}
    for raw, label in rows:
        side, peer, read = read_evidence(raw)
        if read is None or label is None:
            return {}
        extra = resized(read, label.quantity) if read.quantity else label
        accumulated = sides.get(side, read)
        sides[side] = combined(accumulated, extra) if accumulated.quantity else extra
        if peer is not None:
            other = Side.ENTRY if side is Side.PREVIOUS else Side.PREVIOUS
            sides[other] = peer
    if len(sides) != 2:
        return {}
    return lost({key: sides[Side.PREVIOUS]}, {key: sides[Side.ENTRY]})
