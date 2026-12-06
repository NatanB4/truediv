"""Pending return when selecting a league for the first time (none → A).

The map was played without a selected league, and the return capture is unread when the player selects one. The
return moves to the new tracker and is read like any map return. Keep the quantities without quotes (the map
had no league, and the active quotes now belong to the selected league), and close the map after the reading. Loot
that is entirely unpriced gives "?" profit (`confidence.MOSTLY_UNPRICED`), excluded from rates and never 0.

Nothing carries over when switching from one league to another. Changing leagues means changing characters, so the
inventory read afterward may belong to someone else. The entry is flagged without loot (engine_league.py).
"""

from truediv.quotes import SOURCE_NONE, Inventory, stamped

# What the return needs to be read: whether it is pending and still provable, the entry baseline (grid,
# outlines, reference, and time), the map entry, the last failure, and the clock for the Hideout segment.
# The next entry's baseline and the consumption reference are left behind because they are grids from before selection.
_RETURN = ("_awaiting_return", "_return_clean", "_entry_baseline", "_entry_baseline_ref", "entry_base_at",
           "_entry_spots", "_entry_pieces", "_entry_pending_quantities", "_partial_loot", "_entered_at",
           "last_failure", "unclassified_transition", "since", "_heading", "clock_shift")


def carry(old, new) -> None:
    """Moves a pending return from `old` to `new` (both `RunTracker` instances, with `old`'s maps already in `new`)."""
    for name in _RETURN:
        setattr(new, name, getattr(old, name))
    new.carried = old.current


def without_quotes(loot: Inventory) -> Inventory:
    """Loot with the quantities read and no quotes at all."""
    return {key: stamped(stack.quantity, None, SOURCE_NONE) for key, stack in loot.items()}
