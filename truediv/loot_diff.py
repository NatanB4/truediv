"""Run inventory calculations: totals by item, increases (loot), decreases (consumption), and value.

Split out from runs.py, which re-exports these names (import from either module).

Non-stackable pieces (uniques) can include an outline (`Spot`). The reader picks a key based on
confidence. The same unmoved unique can be `unique_unidentified` in the baseline and `unique:<name>` on return (or
the other way around, or with another name), because an adjacent drop or the cursor changes the crop. By key alone, this becomes
loot that never dropped. `held` matches baseline and return pieces by outline (then by position if the outline
changed) and removes pairs whose only change was the key before diffing by key. The same footprint is the same piece.

The pair counts only when the key diff confirms the change. The old key lost one unit from baseline to
return, and the new key gained one. Otherwise, the old piece is still in the inventory elsewhere (the player moved it and
another dropped in its place). Matching them would remove the new drop and count the moved piece as loot. This can
undercount in one accepted case: if a unique leaves the inventory and another lands in its exact spot, the new one is not counted.
"""

from collections.abc import Collection
from typing import NamedTuple

from truediv.contracts import SnapshotResult
from truediv.quotes import Inventory, Stack, combined, resized

Cells = frozenset[tuple[int, int]]


class Spot(NamedTuple):
    """Non-stackable piece (unique, named or not) and the cells it occupies in the 12x5 grid."""

    cells: Cells
    key: str


def inventory_from(result: SnapshotResult) -> Inventory:
    """Totals stacks whose identity and quantity are both confirmed."""
    totals: dict[str, list] = {}
    for item in result.items:
        if item.item_id is None or item.quantity is None:
            continue
        entry = totals.setdefault(item.item_id, [0, item.value_divine_unit])
        entry[0] += item.quantity
    return {key: Stack(qty, unit) for key, (qty, unit) in totals.items()}


def gained(before: Inventory, after: Inventory, pending: Collection[str] = ()) -> Inventory:
    """Confirmed increases only. Omits the entire item if any stack lacks a quantity."""
    loot = {}
    for key, stack in after.items():
        if key in pending:
            continue
        extra = stack.quantity - (before[key].quantity if key in before else 0)
        if extra > 0:
            loot[key] = resized(stack, extra)  # With provenance from the return reading.
    return loot


def lost(before: Inventory, after: Inventory, pending: Collection[str] = ()) -> Inventory:
    """What decreased: spent on the waystone or monolith, or put in the stash."""
    return gained(after, before, pending)


def merge(total: Inventory, extra: Inventory) -> Inventory:
    """Sums by item without revaluing what was already there. Each portion keeps its reading's quote."""
    merged = dict(total)
    for key, stack in extra.items():
        merged[key] = combined(merged[key], stack) if key in merged else stack
    return merged


def counted(loot: dict, excluded: list[str]) -> dict:
    """Loot that counts, excluding items marked "not a drop"."""
    return {key: stack for key, stack in loot.items() if key not in excluded} if excluded else loot


def value_of(inventory: Inventory) -> float:
    """Value of quoted loot. Unquoted stacks are left out of the sum instead of counting as 0."""
    return sum(stack.value for stack in inventory.values())


def _anchor(spot: Spot) -> tuple[int, int]:
    return min(spot.cells)


def _swapped(before: tuple[Spot, ...], after: tuple[Spot, ...]) -> list[tuple[Spot, Spot]]:
    """(baseline, return) pairs for the same piece with different keys: same outline, or same position (top-left corner)
    if the outline changed. Each piece matches at most once."""
    left, pairs, pending = list(before), [], list(after)
    for same in (lambda a, b: a.cells == b.cells, lambda a, b: _anchor(a) == _anchor(b)):
        unmatched = []
        for spot in pending:
            match = next((i for i, old in enumerate(left) if same(old, spot)), None)
            if match is None:
                unmatched.append(spot)
                continue
            old = left.pop(match)
            if old.key != spot.key:
                pairs.append((old, spot))
        pending = unmatched
    return pairs


def _take_one(inventory: Inventory, key: str) -> None:
    stack = inventory.get(key)
    if stack is None:
        return
    if stack.quantity <= 1:
        del inventory[key]
    else:
        inventory[key] = resized(stack, stack.quantity - 1)


def held(before: Inventory, before_spots: tuple[Spot, ...], after: Inventory,
         after_spots: tuple[Spot, ...]) -> tuple[Inventory, Inventory]:
    """(baseline, return) excluding pieces that stayed in place and only changed reading keys, when the key diff
    confirms the change (the old key decreased and the new key increased).

    If either side lacks outlines, return both as is (the diff uses keys alone)."""
    pairs = _swapped(before_spots, after_spots) if before_spots and after_spots else []
    if not pairs:
        return before, after
    went, came = lost(before, after), gained(before, after)  # What each key lost and gained.
    left = {key: stack.quantity for key, stack in went.items()}
    arrived = {key: stack.quantity for key, stack in came.items()}
    before, after = dict(before), dict(after)
    for old, new in pairs:
        if left.get(old.key, 0) < 1 or arrived.get(new.key, 0) < 1:
            continue  # The old key did not disappear (the piece only moved) or the new key did not appear.
        left[old.key], arrived[new.key] = left[old.key] - 1, arrived[new.key] - 1
        _take_one(before, old.key)
        _take_one(after, new.key)
    return before, after
