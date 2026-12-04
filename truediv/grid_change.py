"""Change between two `signature` thumbnails (12x5 cells of 4x4) for passive reading."""

import numpy as np

from truediv.capture import STABLE_DELTA, cell_delta, stack_delta

_CELL_CHANGE_DELTA = 4.0  # One changed cell differs by ~35–65. Noise in a stationary cell stays at or below 0.3.
_STACK_CHANGE_DELTA = 5.0  # A change just in a stack digit (e.g. 1->2, 20->1) differs by 7–49 in the corner.


def differs(a: np.ndarray, b: np.ndarray, skip=()) -> bool:
    """Two `signature` thumbnails with a changed cell or stack outside the `skip` cells."""
    if not skip:
        return cell_delta(a, b) > _CELL_CHANGE_DELTA or stack_delta(a, b) > _STACK_CHANGE_DELTA
    diff = np.abs(a - b).reshape(5, 4, 12, 4)
    cells, stacks = diff.mean(axis=(1, 3)), diff[:, :2, :, :2].max(axis=(1, 3))
    keep = np.ones((5, 12), bool)
    for row, col in skip:
        keep[row, col] = False
    return bool((cells[keep] > _CELL_CHANGE_DELTA).any() or (stacks[keep] > _STACK_CHANGE_DELTA).any())


def fading(current: np.ndarray, previous: np.ndarray) -> bool:
    """Dimming: lower contrast with the same pattern and a change spread across the grid."""
    cells = np.abs(current - previous).reshape(5, 4, 12, 4).mean(axis=(1, 3))
    if np.count_nonzero(cells > STABLE_DELTA) <= cells.size // 2 or np.ptp(previous) < 12:
        return False
    # A lighting change is common to the entire grid. A different item or number leaves a local residual.
    before = previous.ravel() - previous.mean()
    after = current.ravel() - current.mean()
    scale = np.dot(before, after) / np.dot(before, before)
    return bool(0 < scale <= 0.9 and np.max(np.abs(after - scale * before)) <= STABLE_DELTA)


# Noise in a stationary cell stays at or below 0.3. During the closing fade, between successive checks
# dark or empty cells change a little (< 4) but still change. Requiring the rest to be <= 0.6 separates
# the fade (0 of 746 pairs in 77 real PNGs) from manual changes (the rest stays still).
_REST_NOISE = 0.6


def local_jump(a: np.ndarray, b: np.ndarray, busy: frozenset) -> bool:
    """Manual jump: a few cells change and the rest stay still. The change reaches a cell that was
    empty in the last reading (`busy` = occupied cells), or only the stack corner of an occupied cell.

    The closing fade gradually dims the whole grid, so the rest does not stay still. The hover highlight
    changes the entire occupied cell. The engine excludes cells under the tooltip when judging
    whether the baseline is dirty. A jump with a change outside the tooltip box can still dirty it."""
    diff = np.abs(a - b).reshape(5, 4, 12, 4)
    cells, stacks = diff.mean(axis=(1, 3)), diff[:, :2, :, :2].max(axis=(1, 3))
    # Outside the stack corner (12 of 16 thumbnail pixels in the cell): unchanged by a stack edit,
    # changed by a hover highlight (which brightens the whole cell, even with a dark item).
    outside = (diff.sum(axis=(1, 3)) - diff[:, :2, :, :2].sum(axis=(1, 3))) / 12
    stack_only = (stacks > _STACK_CHANGE_DELTA) & (outside <= _REST_NOISE)
    changed = (cells > _CELL_CHANGE_DELTA) | (stacks > _STACK_CHANGE_DELTA)
    whole = changed & ~stack_only
    n = int(changed.sum())
    if not 0 < n <= max(3, len(busy) // 3) or not bool((cells[~changed] <= _REST_NOISE).all()):
        return False
    occupied = np.zeros((5, 12), bool)
    for row, col in busy:
        occupied[row, col] = True
    return bool((changed & ~occupied).any() or (changed & occupied & ~whole).any())


def hand_cells(a: np.ndarray, b: np.ndarray, busy: frozenset) -> frozenset:
    """Cells that a jump changed as a manual edit: a changed cell that was empty in the last read or an occupied cell
    where only the stack changed. Hover highlights and tooltips over items affect the whole cell and are excluded
    because they do not change the contents of the inventory."""
    diff = np.abs(a - b).reshape(5, 4, 12, 4)
    cells, stacks = diff.mean(axis=(1, 3)), diff[:, :2, :, :2].max(axis=(1, 3))
    outside = (diff.sum(axis=(1, 3)) - diff[:, :2, :, :2].sum(axis=(1, 3))) / 12
    changed = (cells > _CELL_CHANGE_DELTA) | (stacks > _STACK_CHANGE_DELTA)
    stack_only = (stacks > _STACK_CHANGE_DELTA) & (outside <= _REST_NOISE)
    occupied = np.zeros((5, 12), bool)
    for row, col in busy:
        occupied[row, col] = True
    mask = (changed & ~occupied) | (stack_only & occupied)
    return frozenset((int(r), int(c)) for r, c in zip(*np.nonzero(mask)))


def changed_set(a: np.ndarray, b: np.ndarray) -> frozenset:
    """(row, column) of cells or stacks that changed between thumbnails."""
    diff = np.abs(a - b).reshape(5, 4, 12, 4)
    mask = (diff.mean(axis=(1, 3)) > _CELL_CHANGE_DELTA) | (diff[:, :2, :, :2].max(axis=(1, 3)) > _STACK_CHANGE_DELTA)
    return frozenset((int(r), int(c)) for r, c in zip(*np.nonzero(mask)))


def highlighted_cells(current: np.ndarray, previous: np.ndarray, cells) -> frozenset:
    """Hover highlight: the entire cell gets brighter while the art and stack patterns stay the same."""
    before, after = (image.reshape(5, 4, 12, 4) for image in (previous, current))
    highlighted = set()
    for row, col in cells:
        old, now = before[row, :, col, :], after[row, :, col, :]
        increase = np.median(now - old)
        if increase > STABLE_DELTA and np.max(np.abs(now - np.minimum(old + increase, 255))) <= STABLE_DELTA:
            highlighted.add((row, col))
    return frozenset(highlighted)
