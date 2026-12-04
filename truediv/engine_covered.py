"""Part of `Engine` for when the mouse rests on an item: reading through a tooltip
(truediv/covered_read.py), and the wait line in capture_log when the dirty baseline is not reread."""

from datetime import datetime

import numpy as np

from truediv import capture_status as status, covered_read, return_view
from truediv.capture_art import cell_art
from truediv.contracts import SnapshotResult
from truediv.grid_change import changed_set, differs, highlighted_cells
from truediv.read_quality import Assessment, Quality
from truediv.runs import inventory_from, merge


def _now() -> datetime:
    return datetime.now().astimezone()


class CoveredReadMixin:
    """Uses `_passive`, `tracker`, `_read_grid`, `_assess`, `_snapshot`, `_set_capture`, and `_log_attempt`."""

    def _pieces(self, result: SnapshotResult | None) -> list:  # Fake readers in tests return None.
        result = result if result is not None else SnapshotResult()
        return return_view.pieces(result, getattr(self, "_last_value_items", ()), getattr(self, "_last_others", None))

    def _hidden_at_jump_start(self) -> frozenset:
        """The previous frame can also contain a tooltip even if it never settled or became unreadable."""
        state = self._passive
        if state.unready is not None and not differs(state.previous, state.unready):
            return frozenset(state.unready_hidden)
        changed = changed_set(state.previous, state.read_signature) if state.read_signature is not None else None
        return covered_read.covered_cells(state.previous_frame, state.read_busy, changed=changed)

    def _opening_changes(self, frame: np.ndarray, current: np.ndarray, changed: frozenset,
                         missing: tuple, art: dict) -> tuple[frozenset, frozenset]:
        """Visible differences and evidence that invalidate the reading as early as the first frame."""
        state = self._passive
        covered = covered_read.covered_cells(frame, state.read_busy, missing=missing, changed=changed)
        loading = changed.intersection(missing, state.read_busy, art)
        visible = changed - covered
        before, after = state.read_art, art
        comparable = {cell for cell in (visible | loading) & before.keys() & after.keys()
                      if before[cell] is not None and after[cell] is not None}
        tint_changed = frozenset(cell for cell in comparable if before[cell][0] != after[cell][0])
        hover = highlighted_cells(current, state.read_signature, (visible & comparable) - tint_changed)
        stacks = covered_read.loading_stack_changes(
            frame, loading, state.read_pieces or [], getattr(self.reader, "read_quantity", None))
        confirmed = tint_changed | stacks
        return (visible - hover) | confirmed, confirmed

    def _covered_read(self, frame: np.ndarray, current: np.ndarray, covered: frozenset, now: float) -> bool:
        """Mouse over an item (truediv/covered_read.py): True on a composite reading or rejection (actual
        change under the tooltip, so record the frame and ask the player to move the mouse). False follows the normal path."""
        state, last = self._passive, self._passive.read_pieces
        if (last is None or state.read_signature is None or self.tracker.last_inventory is None
                or (not last and self.tracker.last_inventory)):
            return False  # Cannot reuse covered pieces without positions from the last reading.
        if self.tracker.pending:
            return False  # The pending return has no positions, so compositing never resolves it.
        if state.touched & covered:  # Actual change under the tooltip, including in the last jump.
            state.last_frame, state.last_stable, state.last_sig = frame, False, current
            state.unready, state.unready_hidden, state.jump_from = current, tuple(sorted(covered)), None
            if (self.capture_status or {}).get("reason") != status.MOUSE_OVER_ITEMS:
                self._set_capture("pending", _now(), reason=status.MOUSE_OVER_ITEMS)
            return True
        result, extras, ms = self._read_grid(frame)
        unreadable = self._assess(frame, result).unreadable
        pieces = covered_read.compose(self._pieces(result), last, covered, unreadable)
        if pieces is None:
            self._wait(now, "unreadable" if unreadable - covered else "piece_on_border", unreadable - covered)
            return False
        inventory = covered_read.inventory_of(pieces, merge(inventory_from(result), extras), self.tracker.last_inventory)
        # In hidden cells, the visual reference comes from the same reading as the piece.
        shape = (covered_read.ROWS, 4, covered_read.COLS, 4)
        before, composed = state.read_signature.reshape(shape), current.copy().reshape(shape)
        for row, col in covered:
            composed[row, :, col, :] = before[row, :, col, :]
        state.read_signature = composed.reshape(current.shape)
        state.signature, state.partial, state.read_pieces = current, None, pieces
        state.jump_from = None
        state.last_read, state.last_frame, state.hand_jump, state.touched = now, None, False, frozenset()
        art = cell_art(frame)
        state.read_busy = frozenset(art) | covered
        state.read_art = ({cell: details for cell, details in art.items() if cell not in covered}
                          | {cell: details for cell, details in state.read_art.items() if cell in covered})
        self._snapshot(result, "passiva", extras, ms, frame, Assessment(Quality.COMPLETE), inventory=inventory,
                       pieces=pieces)
        return True

    def _wait(self, now: float, reason: str, cells=()) -> None:
        """Dirty baseline and open inventory without a reading. Write a line when the reason or cells change (up to
        one per second), and at most once every 10 s for the same reason (~360 per hour while still)."""
        state = self._passive
        key = (reason, tuple(sorted(cells)))
        if self.tracker.last_inventory_fresh or now - state.last_wait < 10.0 and key == state.wait_reason:
            return
        if now - state.last_wait < 1.0:
            return
        state.last_wait, state.wait_reason = now, key
        self._log_attempt({"at": status._iso(_now()), "trigger": "passive", "event": "wait", "reason": reason,
                           "cells": sorted([list(cell) for cell in cells])})
