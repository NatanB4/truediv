"""Inventory baseline kept in memory for a direct game reentry."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime
    from typing import Self

    from truediv.loot_diff import Spot
    from truediv.quotes import Inventory
    from truediv.return_view import Piece
    from truediv.run_inventory import RunInventoryMixin


@dataclass(frozen=True)
class EntryBase:
    inventory: Inventory
    ref: object | None
    at: datetime | None
    spots: tuple[Spot, ...]
    pieces: tuple[Piece, ...] | None
    pending_quantities: dict[str, str]

    @classmethod
    def save(cls, tracker: RunInventoryMixin) -> Self | None:
        if tracker._entry_baseline is None:
            return None
        return cls(tracker._entry_baseline, tracker._entry_baseline_ref, tracker.entry_base_at,
                   tracker._entry_spots, tracker._entry_pieces, tracker._entry_pending_quantities)

    def restore(self, tracker: RunInventoryMixin) -> None:
        tracker._entry_baseline, tracker._entry_baseline_ref = self.inventory, self.ref
        tracker.entry_base_at, tracker._entry_spots = self.at, self.spots
        tracker._entry_pieces, tracker._entry_pending_quantities = self.pieces, self.pending_quantities
