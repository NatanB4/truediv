"""Apply a grid reading to the tracker, then publish the persisted return and capture status."""

from datetime import datetime

import numpy as np

from truediv import capture_status as status, return_view
from truediv.capture import Outcome
from truediv.contracts import SnapshotResult
from truediv.engine_records import ReadingRecordsMixin
from truediv.engine_uniques import unique_spots
from truediv.inventory_space import free_cells
from truediv.layout import stack_counts_validated
from truediv.read_quality import Assessment, Quality
from truediv.runs import Inventory, Location, inventory_from, merge, value_of


class SnapshotMixin(ReadingRecordsMixin):
    """Uses the capture, tracker, and persistence hooks on Engine."""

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
        if not tracker.pending:
            self._return_image = None
        self._track_base(None if quality.complete else "partial_read")
        if quality.complete and tracker.location is Location.HIDEOUT and tracker.last_inventory_fresh:
            self._item_art_reload = False
        back = tracker.last_return
        trigger = "return" if source == "volta" else "passive"
        reason = None if quality.complete else status.partial_reason(
            quality, unique_reader_off=bool(self.unique_reader_error))
        if not quality.complete and visible_credited:
            reason = status.TOOLTIP_PARTIAL
        if unclassified and quality.complete and not tracker.pending:
            reason = status.TOOLTIP_PARTIAL if visible_credited else status.UNCLASSIFIED_TRANSITION
        elif back is not None and loot is None:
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
            if view is not None:
                self._after_read(read_id, reconstruction=(parts, image.unknown))
            else:
                self._after_read(read_id)
        self._persist()
        run = back.run if back is not None else tracker.current  # The return can close the map (league_return.py).
        if evidence is not None:
            record_grid = (frame, result, quality)
            if view is not None:
                record_grid = return_view.reconciled_evidence(parts, image, frame, result, pieces, quality)
            grid, recognized, record_quality = record_grid
            self._record_snapshot(evidence, source, grid, recognized, view_pieces if view is not None else pieces,
                                  record_quality, at, reason, back, loot, visible_loot)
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
