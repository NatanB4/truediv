"""Apply a grid reading to the tracker, then publish the persisted return and capture status."""

from datetime import datetime
from functools import partial

import numpy as np

from truediv import capture_status as status, return_view
from truediv.capture import Outcome
from truediv.contracts import SnapshotResult
from truediv.engine_records import ReadingRecordsMixin
from truediv.engine_uniques import unique_spots
from truediv.inventory_space import free_cells
from truediv.layout import stack_counts_validated
from truediv.read_quality import Assessment, Quality
from truediv.run_inventory import RelogReturn
from truediv.runs import Inventory, Location, inventory_from, merge, value_of


class SnapshotMixin(ReadingRecordsMixin):
    """Uses the capture, tracker, and persistence hooks on Engine."""

    _held_snapshot = _held_partial_snapshot = None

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
        at = datetime.now().astimezone()
        tracker = self.tracker
        pending = tracker.pending
        had_held, had_complete_held = tracker.has_held_return, tracker.has_complete_held_return
        unclassified = tracker.unclassified_transition is not None
        evidence = self._return_evidence() if frame is not None and not unclassified else None
        had_base = tracker.entry_base_at is not None
        missing_base = status.BASE_LOST_ON_RESTART if tracker.entry_resumed else status.NO_BASE
        unproven = pending and not tracker.return_provable and had_base
        pieces = pieces or []
        quantities = return_view.pending_quantities(pieces)
        estimated_counts = frame is not None and not stack_counts_validated(frame)
        # Partial readings are not saved for review because they cannot become manually selected baselines.
        read_id = (self._record_read(frame, result, inventory, source, at, skip=self._skip_cells(), quantities=quantities)
                   if frame is not None and quality.complete else None)
        view, lost, parts, view_pieces = None, False, self._return_image, []
        return_estimated_counts = False
        visible_loot = None
        items, others = getattr(self, "_last_value_items", ()), getattr(self, "_last_others", None)
        if source == "volta" and not quality.complete and frame is not None:  # What the image makes possible.
            self._return_image = return_view.PartialReturn(frame, result, items, others, inventory, quality.tooltip)
            if quality.tooltip:
                visible_loot = tracker.credit_visible_return(inventory, pieces, quality.unreadable, unique_spots(pieces),
                                                             estimated_counts=estimated_counts)
                if capture is not None and capture.outcome is Outcome.CAPTURED:
                    self._return_unproven("close_unread")
        elif parts is not None and pending and not unclassified and quality.complete and (not parts.tooltip or tracker.return_provable):
            image = return_view.return_image(*parts)
            view, lost = return_view.confirm(image, result, items, others, inventory)
            view_pieces = return_view.view_pieces(image, return_view.pieces(*parts[1:4]), pieces)
            return_estimated_counts = view is not None and not stack_counts_validated(parts.frame)
        visible_credited = tracker.return_has_visible_loot
        loot = tracker.snapshot(inventory, at, ref=read_id, complete=quality.complete, return_view=view,
                                return_lost=lost, spots=unique_spots(pieces), return_spots=unique_spots(view_pieces),
                                pending_quantities=quantities, return_quantities=return_view.pending_quantities(view_pieces),
                                pending_cells=return_view.pending_cells(pieces),
                                return_pending_cells=return_view.pending_cells(view_pieces), pieces=tuple(pieces),
                                estimated_counts=estimated_counts,
                                return_estimated_counts=return_estimated_counts)
        if visible_loot is not None:
            loot = visible_loot
        if not tracker.pending or tracker.has_complete_held_return:
            self._return_image = None
        self._track_base(None if quality.complete else "partial_read")
        if quality.complete and tracker.location is Location.HIDEOUT and tracker.last_inventory_fresh:
            self._item_art_reload = False
        back = tracker.last_return
        trigger = "return" if source == "volta" else "passive"
        reason = None if quality.complete else status.partial_reason(
            quality, unique_reader_off=bool(self.unique_reader_error))
        tooltip = parts is not None and bool(parts.tooltip)
        unread_reason = (missing_base if not had_base else status.RETURN_MISMATCH if lost else
                         status.TOOLTIP_COVERED if tooltip else status.RETURN_UNPROVEN if unproven else status.NO_BASE)
        if not quality.complete and visible_credited:
            reason = status.TOOLTIP_PARTIAL
        if unclassified and quality.complete and not tracker.pending:
            reason = status.TOOLTIP_PARTIAL if visible_credited else status.UNCLASSIFIED_TRANSITION
        elif back is not None and loot is None:
            reason = status.TOOLTIP_PARTIAL if visible_credited else unread_reason
        record = None
        reconstruction = {"reconstruction": (parts, image.unknown)} if view is not None else {}
        if evidence is not None:
            grid, recognized, record_quality = (frame, result, quality)
            if view is not None:
                grid, recognized, record_quality = return_view.reconciled_evidence(parts, image, frame, result, pieces, quality)
            record = (grid, recognized, view_pieces if view is not None else pieces, record_quality)
        if tracker.awaiting_character:
            if not had_complete_held and tracker.has_complete_held_return:
                self._held_snapshot = partial(self._publish_held_snapshot, read_id, evidence, source, record, at,
                                              True, unread_reason, tooltip, len(inventory), unread,
                                              **reconstruction)
            elif not had_held and tracker.has_held_return:
                self._held_partial_snapshot = partial(self._publish_held_snapshot, read_id, evidence, source, record, at,
                                                      False, reason, tooltip, len(inventory), unread)
            if tracker.relog_can_confirm is not None:
                reason = status.RELOG_RETURN if tracker.relog_can_confirm else status.RETURN_UNPROVEN
        self._log_attempt(status.attempt_record(
            at, trigger, capture=capture, grid=frame.shape[:2] if frame is not None else None, read_ms=ms,
            items=len(inventory), assessment=quality, base_id=back.base_ref if back else None,
            base_at=back.base_at if back else None, gained=len(loot) if loot is not None else None, reason=reason))
        if quality.complete:
            tracker.free_cells, tracker.free_cells_at = free_cells(result), at
        if tracker.awaiting_character:
            self._persist()
            self._set_capture("pending", at, reason=reason)
            return
        # After a covered return is no longer visible, the late grid serves as the next map's baseline.
        # Linking it to the previous entry would also offer that grid in the manual return review.
        if not (back is not None and loot is None and tooltip):
            self._after_read(read_id, **reconstruction)
        self._persist()
        self._publish_snapshot(evidence, source, record, at, reason, back, loot, visible_loot, quality.complete)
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

    def _finish_relog_snapshot(self, resolved: RelogReturn | None, held_run, *, entered_other_map: bool) -> None:
        complete, visible = self._held_snapshot, self._held_partial_snapshot
        self._held_snapshot = self._held_partial_snapshot = None
        key = (held_run.started_at.isoformat(), held_run.seed) if held_run is not None else None
        if resolved is None:
            if key is not None:
                phase = "pending" if self.tracker.awaiting_character else "failed"
                reason = status.RELOG_ABANDONED if entered_other_map else status.RETURN_UNPROVEN
                self._set_capture(phase, datetime.now().astimezone(), reason=reason, run_key=key)
            return
        if visible is not None and (complete is None or resolved.loot is None):
            visible(RelogReturn(None, resolved.visible_loot, resolved.visible_loot), key)
        if complete is not None:
            complete(resolved, key)

    def _publish_held_snapshot(self, ref, evidence, source, record, at, complete, reason, tooltip, items, uncertain,
                               resolved, key, **review) -> None:
        back, loot, visible = resolved.back, resolved.loot, resolved.visible_loot
        if complete:
            reason = None if loot is not None else status.TOOLTIP_PARTIAL if visible else reason
            if not (back is not None and loot is None and tooltip):
                self._after_read(ref, **review)
            self._persist()
        elif visible:
            reason = status.TOOLTIP_PARTIAL
        self._publish_snapshot(evidence, source, record, at, reason, back, loot, visible, complete)
        if complete and back is not None and loot is not None:
            self._set_capture("done", at, items=items, gained=len(back.loot), uncertain=uncertain,
                              base_at=back.base_at, run_key=key)
        elif complete:
            self._set_capture("base", at, items=items, uncertain=uncertain, base_at=at, reason=reason, run_key=key)
        else:
            self._set_capture("pending", at, items=items, uncertain=uncertain, reason=reason, run_key=key)

    def _publish_snapshot(self, evidence, source, record, at, reason, back, loot, visible_loot, complete) -> None:
        if record is not None:
            self._record_snapshot(evidence, source, *record, at, reason, back, loot, visible_loot)
        run = back.run if back is not None else self.tracker.current  # The return can close the map (league_return.py).
        if complete and loot is not None and run:
            self.emit(self._revelation(run, loot))
