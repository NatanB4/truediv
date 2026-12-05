"""Engine capture and reading: inventory grid on map return, passive reading in the Hideout, and snapshot.

Each reading gets a status (complete, partial, or failed, in `truediv/read_quality.py`). Only a
complete reading becomes a baseline or counts as loot. Each attempt produces a line in `capture_log`
and changes the overlay's `state.capture` immediately (`truediv/capture_status.py`).
"""

from datetime import datetime
from pathlib import Path
import time

from mss.exception import ScreenShotError
import numpy as np

from truediv.messages import message_text
from truediv import capture_log, capture_status as status, covered_read, return_view
from truediv.capture import STABLE_DELTA, Outcome, capture_grid, cell_delta, save_capture, signature
from truediv.capture_art import art_report, cell_art
from truediv.capture_tooltip import covered_tooltip_cells
from truediv.contracts import SnapshotResult
from truediv.db_trouble import disk_full
from truediv.engine_covered import CoveredReadMixin
from truediv.engine_proof import ReturnProofMixin
from truediv.engine_focus import FocusWaitMixin
from truediv.engine_guard import DISK_FULL, stack
from truediv.engine_reading import ReadingMixin
from truediv.engine_uniques import unique_spots
from truediv.inventory_space import free_cells
from truediv.layout import inventory_is_open
from truediv.log_watcher import HideoutArrival
from truediv.map_median import median_comparison
from truediv.passive_state import _Passive  # noqa: F401 - Re-exported for engine_sessions.
from truediv.payloads import display_area
from truediv.grid_change import changed_set, differs as _differs, fading, hand_cells, local_jump
from truediv.read_quality import Assessment, Quality, flat_cells
from truediv.runs import Inventory, inventory_from, merge, value_of
from truediv.windows_capture import WindowsInventory

# In the Hideout, passive reading checks every 0.1 s (~7 ms per check: screen grab, open grid, and thumbnail),
# so adding an item and closing right away is caught. It does not run in a map or during loading (Engine.run).
PASSIVE_SECONDS = 0.1
PASSIVE_MIN_READ_GAP = 0.6  # Only for rereading the same partial grid.
# After TrueDiv closes the inventory it opened, the closing fade still looks like an open grid.
# Passive reading ignores those frames until it sees the closed grid or this time elapses.
CLOSE_QUIET_SECONDS = 1.0
CAPTURE_FAILED = message_text("engine.capture.failed")
IMAGE_UNSAVED = message_text("engine.capture.image_unsaved")
IMAGE_FULL = message_text("engine.capture.image_disk_full")
IMAGE_ONLY = message_text("engine.capture.image_missing")  # Partial return or missing baseline. The loot was omitted.


def _now() -> datetime:
    return datetime.now().astimezone()


class CaptureMixin(ReadingMixin, CoveredReadMixin, ReturnProofMixin, FocusWaitMixin):
    """The part of `Engine` that captures and reads inventory. Uses attributes initialized in `Engine`."""

    capture_status: dict | None = None  # `state.capture`
    capture_log_path: Path | None = None  # Attempt JSONL (Engine puts it beside the database).
    _return_image: return_view.PartialReturn | None = None

    def _set_capture(self, phase: str, at: datetime, quick: bool = False, **fields) -> None:
        """Updates `state.capture` and publishes immediately because return capture blocks the loop (`quick`: skips reading the database)."""
        pending = self.tracker.pending and (fields.get("reason") not in status.TOOLTIP_REASONS or self.tracker.return_provable)
        self.capture_status = status.capture_state(phase, at, return_pending=pending, **fields)
        memory = getattr(self, "publish_memory", None) if quick else None
        if memory is not None:
            memory()
        else:
            self.publish(force=True)

    def _log_attempt(self, record: dict) -> None:
        """One line per attempt in `capture_log` (the write never raises disk errors)."""
        if self.capture_log_path is not None:
            capture_log.write(record, self.capture_log_path)

    def _on_arrival(self, arrival: HideoutArrival, desktop: WindowsInventory) -> None:
        self.log(message_text("engine.capture.hideout_return", area=display_area(arrival.map_area)))
        self._return_image = None  # Image from the previous partial return does not apply to this return.
        self._focus_wait = None
        if not desktop.focused_window(arrival.pid):
            self._passive = _Passive()  # As after capture, the passive reader rereads even the pre-map grid.
            self._db_seen(False)
            self._wait_focus(arrival)
            return
        self._capture_return(arrival, desktop)

    def _capture_return(self, arrival: HideoutArrival, desktop: WindowsInventory, ours: bool = False) -> None:
        self._db_seen(True)  # The database blocked the loop after the return, so whatever happened during that time was not observed.
        self._set_capture("reading", _now(), quick=True)
        capture, applied = None, False
        try:
            started = time.perf_counter()
            capture = capture_grid(desktop, arrival, lambda: self.tail.poll() is arrival, ours)
            elapsed = (time.perf_counter() - started) * 1000
            self.log(message_text(capture.outcome.code, elapsed=round(elapsed)))
            # After returning from a map, even if capture failed, passive reading must reread
            # even an unchanged pre-map grid (recovers a missed return or confirms a baseline).
            self._passive = _Passive()
            # TrueDiv opened and closed the inventory, so the closing fade is not user input. If a keypress opened no grid,
            # there is no closure to ignore (and the passive reader needs to see the first opening).
            if capture.attempts and capture.seen_open:
                self._passive.quiet_until = time.monotonic() + CLOSE_QUIET_SECONDS
            if capture.frame is None:
                if capture.outcome is Outcome.NO_FOCUS:  # Lost focus partway through. Wait for it to return.
                    if capture.seen_open:  # Grid visible without a certified frame. The late reading does not prove the return.
                        self._return_unproven("capture_saw_grid")
                    self._wait_focus(arrival, capture.left_open)
                    return
                self._return_failed(status.reason_of(capture), capture)
                return
            # Recognition and saving happen after closing the inventory.
            watched_at = time.monotonic()
            result, extras, ms = self._read_grid(capture.frame)
            quality = self._assess(capture.frame, result).with_tooltip(covered_tooltip_cells(capture.frame))
            if quality.tooltip:
                passive = self._passive
                passive.watched = watched_at
                if capture.outcome is not Outcome.CAPTURED:
                    passive.quiet_until = 0.0
                    passive.previous = passive.unready = signature(capture.frame)
                    passive.previous_frame = capture.frame
                    passive.previous_flat = frozenset(flat_cells(capture.frame))
                    passive.unready_hidden = tuple(sorted(quality.tooltip))
            if quality.complete:  # Passive reading only rereads if the grid changes after this reading.
                self._passive.signature = self._passive.read_signature = signature(capture.frame)
                self._passive.read_art = cell_art(capture.frame)
                self._passive.read_busy = frozenset(self._passive.read_art)
                self._passive.read_pieces = self._pieces(result)
            self._snapshot(result, "volta", extras, ms, capture.frame, quality, capture)
            applied = True
            # Save the PNG afterward so a disk failure cannot discard the completed reading.
            save_capture(capture.frame, arrival, self.reader, self.out, result)
        except (ScreenShotError, ValueError, OSError) as error:
            if applied:  # Only the image is missing. The reading, and loot if the return closed, have already been recorded.
                self.log(f"Imagem da volta não gravada: {type(error).__name__}\n{stack(error)}", show=False)
                done = (self.capture_status or {}).get("phase") == "done"
                self.log(IMAGE_ONLY if not done else IMAGE_FULL if disk_full(error) else IMAGE_UNSAVED)
                return
            self.log(f"Volta não lida: {type(error).__name__}\n{stack(error)}", show=False)
            self.log(DISK_FULL if disk_full(error) else CAPTURE_FAILED)
            self._return_failed(status.READ_ERROR, capture)  # It did not reach the tracker, so the entry remains pending.

    def _revelation(self, run, loot: Inventory) -> dict:
        return self.payloads.revelation(run, loot, self.store.loot_revelation_reference(run),
                                        median_comparison(self.store, run))

    def _return_failed(self, reason: str, capture=None) -> None:
        at = _now()
        self.tracker.return_failed(at, reason)
        self._log_attempt(status.attempt_record(at, "return", capture=capture, reason=reason,
                                                base_id=self.tracker.entry_base_ref,
                                                base_at=self.tracker.entry_base_at))
        self._set_capture("failed", at, reason=reason, base_at=self.tracker.entry_base_at)
        if capture is None or capture.seen_open:  # Without knowing what capture saw, take the conservative path.
            self._return_unproven("capture_saw_grid")

    def _passive_check(self, desktop: WindowsInventory) -> None:
        """Reads the grid when the player opens inventory in the Hideout. Sends no keypresses.

        If the grid is still (two identical checks and icons loaded) and differs from the last reading, read
        immediately. When the inventory closes or the player leaves the Hideout, read the last unread still frame. A moving frame
        dirties the baseline only if it shows a manual change (local jump), never from the closing fade. A tooltip or a newly loaded
        icon never counts as a change or a baseline. Frames from closure by TrueDiv are skipped.
        A screenshot failure does not dirty the baseline, but it invalidates evidence for a pending return
        (engine_proof.py)."""
        now = time.monotonic()
        state = self._passive
        if now < state.next_check:
            return
        state.next_check = now + PASSIVE_SECONDS
        pid = self.tail.watcher.pid
        try:
            window = desktop.focused_window(pid) if pid else None
            frame = desktop.grab_grid(window) if window else None
            is_open = frame is not None and inventory_is_open(frame)
        except (ScreenShotError, ValueError, OSError):
            self._watch(now, False)
            return  # A screenshot failure is not an inventory change.
        self._watch(now, True)
        self._db_seen(bool(window))
        if frame is not None and (health := getattr(self, "health", None)) is not None:
            health.see(self._engine_guard, desktop, window, frame)
        if now < state.quiet_until:
            if not is_open:
                state.quiet_until = 0.0  # The grid is closed. The closing transition is over.
            return
        if not is_open:
            if window:  # Closed with the game focused. Whatever remains unread determines the baseline.
                self._passive_closed(now)
            elif self._return_has_tooltip():
                self._return_unproven("screen_blind")
            state.previous = state.steady = state.jump_from = None
            return
        try:
            self._passive_open(frame, now)
        except (ScreenShotError, ValueError, OSError):
            return

    def _passive_open(self, frame: np.ndarray, now: float) -> None:
        state = self._passive
        current = signature(frame)
        prior = state.previous if state.previous is not None else state.read_signature
        if prior is not None and fading(current, prior):
            if state.fade_since is None:
                state.fade_since = now
            if now - state.fade_since < CLOSE_QUIET_SECONDS:
                return  # Keep the last readable frame and the changes already observed.
        state.fade_since = None
        if state.previous is None:
            self._first_frame(frame)
            # Save visible changes since the last reading in case the grid closes before rereading.
            # A uniform change in brightness preserves the grid pattern.
            if state.read_signature is not None and np.ptp(current - state.read_signature) > STABLE_DELTA:
                changed = changed_set(current, state.read_signature)
                known = changed & state.read_busy
                missing = art_report(frame).missing if known else ()
                art = cell_art(frame) if known else {}
                unread, confirmed = self._opening_changes(frame, current, changed, missing, art)
                if confirmed:
                    state.touched |= confirmed  # A composite reading cannot recover the old pieces.
                    self._base_dirty("moved")
                if unread:
                    state.last_frame, state.last_stable, state.last_sig = frame, False, current
        moving = state.previous is not None and cell_delta(current, state.previous) > STABLE_DELTA
        if moving:
            hand = hand_cells(current, state.previous, state.read_busy)
            if state.previous_frame is not None:  # A tooltip appearing or disappearing does not count as a manual change.
                hand = {cell for cell in hand if not covered_read.is_box(state.previous_frame, cell)
                        and not covered_read.is_box(frame, cell)}
                # An item was removed from or placed in a cell (occupancy changed), even if it was previously occupied.
                hand |= covered_read.flips(state.previous_frame, frame, changed_set(current, state.previous))
            state.touched |= frozenset(hand)
        if state.previous is None or moving:
            flat = frozenset(flat_cells(frame))
            # A jump with the same artless cells does not come from a loading icon (which changes the plain cells).
            # The jump dirties the baseline only if something changed outside the tooltip box.
            if moving and hand and flat == state.previous_flat and local_jump(current, state.previous, state.read_busy):
                state.hand_jump = True  # Manual change. If the inventory closes before the image settles, the baseline becomes dirty.
            if moving and flat == state.previous_flat and state.jump_from is None:
                state.jump_from = state.previous
                state.jump_hidden = self._hidden_at_jump_start()
            state.previous_flat = flat
        stable = state.previous is not None and not moving
        state.previous, state.previous_frame = current, frame
        if state.signature is not None and not _differs(current, state.signature):
            # Same as the last reading, so nothing is pending. The expensive icon test runs only on changes.
            state.last_frame = state.unready = state.jump_from = None
            state.hand_jump, state.touched = False, frozenset()
            state.steady, state.steady_flat = current, frozenset()
            # Dirty baseline and the grid matches the last reading again. Reread with the minimum interval, at most twice
            # per grid, so the same partial reading cannot loop.
            if (not self.tracker.last_inventory_fresh and stable and state.equal_tries < 2
                    and now - state.last_read >= PASSIVE_MIN_READ_GAP and art_report(frame).ready):
                state.equal_tries += 1
                self._passive_read(frame, current, now)
            else:
                self._wait(now, "partial_repeat" if state.equal_tries >= 2 else "same_as_signature")
            return
        state.equal_tries = 0
        if not stable:
            # If the image is moving (or the grid is disappearing during closure), only a still frame confirms a change.
            self._wait(now, "not_stable")
            return
        state.hand_jump = False  # Image settled. The still frame determines whether to read it, note it, or treat it as a tooltip.
        if state.unready is not None and not _differs(current, state.unready):
            # The same still frame that already failed the icon test (stationary tooltip).
            self._wait(now, "tooltip" if state.unready_hidden else "icons_not_ready", state.unready_hidden)
            return
        report = art_report(frame)
        read_signature = state.read_signature
        changed = changed_set(current, read_signature) if read_signature is not None else None
        covered = covered_read.covered_cells(frame, state.read_busy, report.missing, changed)
        if covered and self._covered_read(frame, current, covered, now):
            return  # Mouse over an item: read using covered pieces from the last reading, or reject and log it.
        if covered or not report.ready:
            # A loading icon, tooltip, or cursor never becomes a baseline or cancels a recorded change.
            # A difference outside artless cells is an unconfirmed change (closing makes the baseline dirty).
            hidden = tuple(sorted(covered))
            state.unready, state.unready_hidden, state.unread_sight = current, hidden, True
            self._wait(now, "tooltip" if hidden else "icons_not_ready", report.missing or hidden)
            if changed is None or changed - covered:
                state.last_frame, state.last_stable, state.last_sig = frame, False, current
            elif state.last_sig is not None and not _differs(state.last_sig, current):
                state.last_frame, state.hand_jump = None, False  # The only recorded change was this tooltip.
            if state.jump_from is not None:
                if _differs(current, state.jump_from, covered | state.jump_hidden):
                    self._moved("moved")
                state.jump_from = None
            return
        state.unready = None
        state.last_frame, state.last_stable = frame, True
        if state.jump_from is not None:
            if _differs(current, state.jump_from, state.jump_hidden):
                self._moved("moved", read_follows=True)
            state.jump_from = None
        flat = state.previous_flat
        if state.steady is not None and _differs(current, state.steady) and (
                not state.steady_flat or state.steady_flat == flat):
            self._moved("moved", read_follows=True)
        state.steady, state.steady_flat = current, flat
        again = state.partial is not None and not _differs(current, state.partial)
        if again and now - state.last_read < PASSIVE_MIN_READ_GAP:
            return  # Partial reading just made. Reread the same grid once after the interval.
        self._passive_read(frame, current, now)

    def _passive_read(self, frame: np.ndarray, current: np.ndarray, now: float) -> None:
        state = self._passive
        result, extras, ms = self._read_grid(frame)
        quality = self._assess(frame, result)
        if self.tracker.pending:
            quality = quality.with_tooltip(covered_tooltip_cells(frame))
        again = state.partial is not None and not _differs(current, state.partial)
        state.last_read, state.last_frame, state.hand_jump, state.touched = now, None, False, frozenset()
        art = cell_art(frame)  # Occupied-cell tint shows up even without art.
        state.read_busy = frozenset(art)
        state.unread_sight = not quality.complete
        if quality.complete or again:
            state.signature, state.partial = current, None
            state.read_signature = current
            state.read_art = art
            state.read_pieces = self._pieces(result)
        else:
            state.partial = current  # Without the signature, reread this grid once.
        if quality.complete:
            self._first_sight(frame, result)
        self._snapshot(result, "passiva", extras, ms, frame, quality)

    def _passive_closed(self, now: float, reason: str = "close_unread") -> None:
        """On close or exit: read an unread still frame. An unreadable still frame dirties the baseline. A moving frame does so only after a manual change."""
        state = self._passive
        frame, confirmed, hand = state.last_frame, state.last_stable, state.hand_jump
        state.fade_since = None
        state.last_frame, state.jump_from, state.hand_jump = None, None, False
        if frame is None:
            if hand:  # Manual change with no still frame afterward. The remaining inventory was not read.
                self._moved({"close_unread": "close_jump", "leave_hideout": "leave_jump"}.get(reason, reason))
        elif confirmed and art_report(frame).ready:
            self._passive_read(frame, signature(frame), now)
        else:
            self._base_dirty(reason)
        if state.unread_sight or self._return_has_tooltip():
            state.unread_sight = False
            self._return_unproven(reason)

    def _moved(self, reason: str, read_follows: bool = False) -> None:
        """Visible change: a pending return can no longer be resolved. Without a pending return, only the baseline becomes invalid."""
        if self.tracker.pending:
            if self._return_has_tooltip():
                self._return_unproven(reason)
            else:
                self.tracker.inventory_moved()
            self._track_base(reason)
        elif not read_follows:
            self._base_dirty(reason)

    def _leave_hideout(self) -> None:  # Leaving the Hideout with the inventory open works like closing it.
        try:
            self._passive_closed(time.monotonic(), "leave_hideout")
        except (ScreenShotError, ValueError, OSError):
            self._base_dirty("read_error")  # There was a different still frame and the reading failed.
        self._passive.previous = self._passive.steady = self._passive.jump_from = None

    def _base_dirty(self, reason: str, shown: str = status.NO_BASE) -> None:
        """The baseline became invalid without a reading. Publish `pending` (reason `shown`) before entry."""
        if self.tracker.last_inventory_fresh:
            self.tracker.inventory_changed()
            self._set_capture("pending", _now(), reason=shown)
        elif shown != status.NO_BASE and (self.capture_status or {}).get("reason") != shown:
            self._set_capture("pending", _now(), reason=shown)
        self._track_base(reason)

    def _track_base(self, reason: str | None) -> None:
        """Write an `event=dirty` line (with the reason) or `event=base_clean` to capture_log at each change."""
        fresh = self.tracker.last_inventory_fresh
        if fresh == self.__dict__.get("_base_fresh_logged", False):
            return
        self._base_fresh_logged = fresh
        self._log_attempt(status.base_event(_now(), fresh, None if fresh else reason, self.tracker))

    def _snapshot(self, result: SnapshotResult, source: str, extras: Inventory, ms: float,
                  frame: np.ndarray | None = None, quality: Assessment | None = None, capture=None,
                  inventory: Inventory | None = None, pieces: list | None = None) -> None:
        # `pieces`: positioned pieces from the composite `inventory`. Without them, uniques cannot be matched by outline.
        if inventory is None:  # Sum values because an app currency may appear in both readings.
            inventory, pieces = merge(inventory_from(result), extras), self._pieces(result)
        inventory = self.community.pricing.reprice(inventory)  # Community mode: value used per item.
        quality = quality or (self._assess(frame, result) if frame is not None else Assessment(Quality.COMPLETE))
        names = ", ".join(f"{k} x{s.quantity}" for k, s in extras.items()) or "nenhum"
        unread = quality.uncertain + quality.blank  # Common equipment does not count.
        self.log(
            f"Leitura {source} ({quality.quality.value}): {len(result.items)} itens, {unread} não reconhecidos, "
            f"{value_of(inventory):.2f} div | únicos e extras: {names} ({ms:.0f} ms)",
            show=False,
        )
        at = _now()
        tracker = self.tracker
        pending = tracker.pending
        had_base = tracker.entry_base_at is not None
        missing_base = status.BASE_LOST_ON_RESTART if tracker.entry_resumed else status.NO_BASE
        unproven = pending and not tracker.return_provable and had_base
        pieces = pieces or []
        quantities = return_view.pending_quantities(pieces)
        # Partial readings are not saved for review because they cannot become manually selected baselines.
        read_id = (self._record_read(frame, result, inventory, source, at, skip=self._skip_cells(), quantities=quantities)
                   if frame is not None and quality.complete else None)
        view, lost, parts, view_pieces = None, False, self._return_image, []
        visible_loot = None
        items, others = getattr(self, "_last_value_items", ()), getattr(self, "_last_others", None)
        if source == "volta" and not quality.complete and frame is not None:  # What the image makes possible.
            self._return_image = return_view.PartialReturn(frame, result, items, others, inventory, quality.tooltip)
            if quality.tooltip:
                visible_loot = tracker.credit_visible_return(inventory, pieces, quality.unreadable, unique_spots(pieces))
                if capture is not None and capture.outcome is Outcome.CAPTURED:
                    self._return_unproven("close_unread")
        elif parts is not None and pending and quality.complete and (not parts.tooltip or tracker.return_provable):
            image = return_view.return_image(*parts)
            view, lost = return_view.confirm(image, result, items, others, inventory)
            view_pieces = return_view.view_pieces(image, return_view.pieces(*parts[1:4]), pieces)
        visible_credited = tracker.return_has_visible_loot
        loot = tracker.snapshot(inventory, at, ref=read_id, complete=quality.complete, return_view=view,
                                return_lost=lost, spots=unique_spots(pieces), return_spots=unique_spots(view_pieces),
                                pending_quantities=quantities, return_quantities=return_view.pending_quantities(view_pieces),
                                pending_cells=return_view.pending_cells(pieces),
                                return_pending_cells=return_view.pending_cells(view_pieces), pieces=tuple(pieces))
        if visible_loot is not None:
            loot = visible_loot
        if not tracker.pending:
            self._return_image = None
        self._track_base(None if quality.complete else "partial_read")
        back = tracker.last_return
        trigger = "return" if source == "volta" else "passive"
        reason = None if quality.complete else status.partial_reason(
            quality, unique_reader_off=bool(self.unique_reader_error))
        if not quality.complete and visible_credited:
            reason = status.TOOLTIP_PARTIAL
        if back is not None and loot is None:
            if visible_credited:
                reason = status.TOOLTIP_PARTIAL
            elif not had_base:
                reason = missing_base
            elif lost:
                reason = status.RETURN_MISMATCH
            elif parts is not None and parts.tooltip:
                reason = status.TOOLTIP_COVERED
            else:
                reason = status.RETURN_UNPROVEN if unproven else status.NO_BASE
        self._log_attempt(status.attempt_record(
            at, trigger, capture=capture, grid=frame.shape[:2] if frame is not None else None, read_ms=ms,
            items=len(inventory), assessment=quality, base_id=back.base_ref if back else None,
            base_at=back.base_at if back else None, gained=len(loot) if loot is not None else None, reason=reason))
        if quality.complete:
            tracker.free_cells, tracker.free_cells_at = free_cells(result), at
        # After a covered return is no longer visible, the late grid serves as the next map's baseline.
        # Linking it to the previous entry would also offer that grid in the manual return review.
        if not (back is not None and loot is None and parts is not None and parts.tooltip):
            self._after_read(read_id)
        self._persist()
        run = back.run if back is not None else tracker.current  # The return can close the map (league_return.py).
        if quality.complete and loot is not None and run:
            self.emit(self._revelation(run, loot))
        # After the reveal, the overlay uses the previous state as the "before" state of the profit animation.
        uncertain = quality.uncertain + quality.blank
        if not quality.complete:
            self._set_capture("pending", at, items=len(inventory), uncertain=uncertain, reason=reason,
                              gained=len(loot) if loot is not None else None,
                              base_at=tracker.entry_base_at if pending else None)
        elif back is not None and loot is not None:
            self._set_capture("done", at, items=len(inventory), gained=len(back.loot), uncertain=uncertain,
                              base_at=back.base_at)
        else:  # Complete reading: the baseline is valid (the reason says whether the entry closed without loot).
            self._set_capture("base", at, items=len(inventory), uncertain=uncertain, base_at=at, reason=reason)
