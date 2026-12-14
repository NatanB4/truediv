"""The part of `Engine` that determines whether a pending return without an image can still be proven.

A late reading (the next complete Hideout reading) represents arrival from a map only if the engine
saw everything that happened to the inventory after returning. It stops proving arrival when:
- Return capture showed the grid without certifying a frame (`capture_saw_grid`), except when
  stability timed out on the player's own grid.
- An opening ended without a complete reading (`close_unread`, `leave_hideout`).
- The engine lost visibility: `BLIND_CHECKS` consecutive checks without a screenshot (`screen_blind`), more
  than `UNWATCHED_SECONDS` without checking in the Hideout (`not_watching`), or the database (locked by another program) blocked the
  loop for more than `DB_LATE` since the previous check while the game was focused (`db_late`, also applies to return
  capture that started late for this reason).
- Between the first view of the inventory after return (first frame with the grid open, even if that
  opening ended without a reading) and the reading, anything changed beyond icons appearing: an empty cell
  gained an item, an occupied cell became empty, a covered cell revealed an item, or a stack changed
  count (`covered_read.since_first` and `stack_changes`).
The late reading then becomes only the next baseline. A partial capture with icons still loading proves occupancy.
A tooltip box cannot prove what was behind it and requires continuous observation.
"""

from datetime import datetime

import numpy as np

from truediv import capture_status as status, covered_read
from truediv.capture_art import cell_art
from truediv.contracts import SnapshotResult

# Consecutive failed screenshots with a pending return. With up to two (0.3 s between two good frames),
# there is no time to open the stash, move something, and close it. One isolated failure does not cost the reading.
BLIND_CHECKS = 3
DB_LATE = 0.5  # The database cannot hide more than this much time. In 1 s the player can open the stash and take an item.
UNWATCHED_SECONDS = 3.0  # The engine loop stopped (disk or suspend). Anything that happened then was not observed.


def _now() -> datetime:
    return datetime.now().astimezone()


class ReturnProofMixin:
    """Uses `_passive`, `tracker`, `reader`, `_pieces`, and `_log_attempt` from `Engine`."""

    def _return_has_tooltip(self) -> bool:
        return bool(getattr(getattr(self, "_return_image", None), "tooltip", ()))

    def _return_unproven(self, reason: str) -> None:
        """Invalidates the late reading when visual proof of occupancy on return is missing."""
        tracker = self.tracker
        if tracker.return_provable and (getattr(self, "_return_image", None) is None or self._return_has_tooltip()):
            tracker.inventory_moved()
            at = _now()
            self._log_attempt(status.base_event(at, False, reason, tracker))
            capture = getattr(self, "capture_status", None) or {}
            if capture.get("reason") in status.TOOLTIP_REASONS and capture.get("return_pending"):
                self._set_capture("pending", at, quick=True, reason=capture["reason"],
                                  gained=capture.get("gained"), items=capture.get("items"),
                                  uncertain=capture.get("uncertain"), base_at=tracker.entry_base_at)

    _spent_polled = 0.0  # `_db_spent` (engine_screen.py) at the previous log check
    _spent_seen = 0.0  # and when the engine last looked at the game.
    _db_spent = 0.0

    def _db_seen(self, focused: bool) -> None:
        """The engine just looked at the game. `focused` means the game has focus. Without focus the player cannot change the inventory, so the wait does not count."""
        unseen, self._spent_seen = self._db_spent - self._spent_seen, self._db_spent
        if focused and unseen > DB_LATE:
            self._return_unproven("db_late")

    def _watch(self, now: float, seen: bool) -> None:
        """Each passive check. `seen` False means the screenshot failed."""
        state = self._passive
        if not seen:
            state.blind += 1
            if state.blind == BLIND_CHECKS or self._return_has_tooltip():
                self._return_unproven("screen_blind")
            return
        if state.watched and now - state.watched > UNWATCHED_SECONDS:
            self._return_unproven("not_watching")
        state.blind, state.watched = 0, now

    def _first_frame(self, frame: np.ndarray) -> None:
        """First frame of an opening. Keep the first since the return (or last complete reading).
        It shows what was already in the inventory, and the reading that closes the return must
        match it even after closing and reopening. Without a reading yet in this passive state, its
        occupied cells serve as the occupied cells of the last reading. An icon or tooltip changing one of
        those cells is not a manual change, but a new item in an empty cell is."""
        state = self._passive
        if state.first_frame is None:
            state.first_frame = frame
        if state.signature is None and not state.read_busy:
            state.read_busy = frozenset(cell_art(frame))

    def _first_sight(self, frame: np.ndarray, result: SnapshotResult) -> None:
        """Complete reading. For a pending return without an image, the reading proves arrival only if the inventory matches
        the first view after return (only icons may have appeared since then)."""
        first, self._passive.first_frame = self._passive.first_frame, None  # The next view starts from this reading.
        if first is None or first is frame or not self.tracker.return_provable:
            return
        if getattr(self, "_return_image", None) is not None:
            return  # return_view checks the certified return image.
        reason, both = covered_read.since_first(first, frame)
        if reason is None:
            # Stack = recognized one-cell item. Its corner count must remain the same.
            stacks = {cell for piece in self._pieces(result) if piece.key is not None and len(piece.cells) == 1
                      for cell in piece.cells}
            quantity = getattr(self.reader, "read_quantity", None)
            if covered_read.stack_changes(first, frame, both & stacks, quantity):
                reason = "stack_after_open"
        if reason:
            self._return_unproven(reason)
