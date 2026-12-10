"""Record the grid and the result of a return after the tracker has applied it."""

from dataclasses import dataclass
from datetime import datetime
import sqlite3

import cv2

from truediv import return_view
from truediv.reading_records import Publication, describe
from truediv.run_model import Run
from truediv.runs import Inventory, value_of


def record_fields(engine, payload: dict) -> dict:
    records = getattr(engine, "reading_records", None)
    ids = records.for_map(payload["started_at"], payload["seed"]) if records else []
    return {**payload, "reading_records": ids} if ids else payload


@dataclass(frozen=True)
class EntryEvidence:
    run: Run
    entry: int
    base: Inventory | None
    base_at: datetime | None
    base_pieces: tuple | None
    provable: bool
    returned_at: datetime | None
    resolution: tuple[int, int] | None


class ReadingRecordsMixin:
    reading_records = None
    _return_at = None
    _recorded_return = None
    _grid_resolution = None

    def _start_reading_return(self) -> None:
        self._return_at = getattr(self.tail.watcher, "loaded_at", None)
        self._recorded_return = None

    def _return_evidence(self) -> EntryEvidence | None:
        tracker = self.tracker
        if self.reading_records is None or not tracker.pending:
            return None
        return EntryEvidence(tracker.current, tracker.current.entries, tracker._entry_baseline, tracker.entry_base_at,
                             tracker._entry_pieces, tracker.return_provable, self._return_at, self._grid_resolution)

    def _record_snapshot(self, evidence, source, frame, result, pieces, quality, at, reason, back, loot, visible_loot):
        recovered = back is not None and loot is not None
        if source != "volta" and (back is None or (not recovered and not evidence.provable)):
            return
        run, base = evidence.run, evidence.base
        key = (run.started_at, run.seed, evidence.entry)
        replaces = Publication()
        if self._recorded_return is not None:
            previous_key, previous_publication, confirmed = self._recorded_return
            if previous_key == key:
                if confirmed or not recovered:
                    return
                replaces = previous_publication
        if back is not None:
            base_used = back.base_fresh
        else:
            base_used = visible_loot is not None and evidence.provable and base is not None and evidence.base_pieces is not None
            if base_used:
                hidden = return_view.expand_cover(quality.unreadable, evidence.base_pieces, pieces)
                base = return_view.without_covered(base, evidence.base_pieces, hidden)
        entry_loot = back.loot if recovered else visible_loot
        try:
            payload = self._run_payload(run, at)
            try:
                payload["confidence"] = self._confidence(payload)
            except sqlite3.Error:
                payload["confidence"] = self._confidence(payload, set(), {})
                if payload["confidence"]["level"] == "firm":
                    payload["confidence"]["level"] = "approx"
            reading = describe(
                area=run.area, seed=run.seed, returned_at=evidence.returned_at or at,
                language=self.ui_language, resolution=evidence.resolution, result=result, pieces=pieces,
                name=self.payloads.name, quality=quality, reason=reason, base_at=evidence.base_at, base_used=base_used,
                base_inventory={item: stack.quantity for item, stack in (base or {}).items()}, payload=payload,
                return_loot=(value_of(entry_loot), entry_loot) if entry_loot is not None else None,
            )
            publication = self.reading_records.save(frame, reading, started_at=run.started_at, replaces=replaces)
        except (OSError, ValueError, cv2.error) as error:
            self.log(f"Reading record write failed ({type(error).__name__}).", show=False)
            return
        self._recorded_return = key, publication, recovered
        for storage, reason in publication.errors:
            self.log(f"Reading record {storage} write failed ({reason}).", show=False)
