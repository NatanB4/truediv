"""The part of `Engine` that saves readings and retains failed writes (locked database or full disk).

The return reading, its unrecognized cells, uniques to confirm, and the map's loot are saved in one
transaction. While another program locks the database or the disk is full, the reading stays in memory (`LateRead`) and
is included in the next successful write, in reading order and linked to the map. Without this, loot was
saved without its supporting reading, and the entry became unread on next launch (engine QA, A2). `LateRead` itself is the grid's tracker `ref` until a database ID exists. While a return
reading is waiting, its map also waits. They are never saved independently.

Entry cost also comes from the database. Without it, the new map used to fail to open. Use the last strategy read, with
tablet counts saved later. If no strategy has been read, cost goes in as "unquoted".
"""

from dataclasses import dataclass, field, replace
from datetime import datetime
from functools import partial
import sqlite3

import numpy as np

from truediv import return_view, stack_review
from truediv.consumption_review import QuantityReview
from truediv.contracts import SnapshotResult, UnidentifiedUnique
from truediv.cost_desk import CostDesk
from truediv.costs import CostLine, RunCost
from truediv.db_trouble import passes
from truediv.engine_guard import stack
from truediv.quality_store import RunKey
from truediv.layout import stack_counts_validated
from truediv.runs import Inventory, ReturnRead, Run
from truediv.unknown_cells import UnknownCell, new_in_map, save_crop, unknown_cells

LATE_KEPT = 300  # Readings waiting for the database. Above this limit, discard the oldest passive readings that no map uses.
COST_UNREAD = "Custo não lido (banco travado)"
HELD_RELOG_SETTING = "held_relog_return"  # Last held entry identity, for crash recovery when its map is already loaded again.


@dataclass(eq=False)  # Identity is the grid's `ref` in the tracker.
class LateRead:
    """Reading waiting for the database. `id` means it already has a row and only needs the map link."""

    at: datetime
    source: str
    session_id: int | None
    inventory: Inventory
    cells: list[UnknownCell]
    pieces: tuple[UnidentifiedUnique, ...]
    grid_height: int
    id: int | None = None
    back: ReturnRead | None = None
    fresh: tuple[UnknownCell, ...] = ()  # New cells in the map, determined on return.
    unnamed: tuple[UnidentifiedUnique, ...] = ()
    quantities: dict[str, str] = field(default_factory=dict)
    estimated_counts: bool = False


class KnownStrategy:
    """What `CostDesk` reads from the database on map entry, retained from the last complete UI state."""

    def __init__(self, store) -> None:
        self.kept = {key: store.setting(key) for key in ("active_profile", "tablet_uses")}
        self.found = store.profiles()
        self.changed: dict[str, str] = {}  # Tablet counts still to save.

    def setting(self, key: str) -> str | None:
        return self.kept.get(key)

    def profiles(self) -> list[dict]:
        return self.found

    def set_setting(self, key: str, value: str) -> None:
        self.kept[key] = self.changed[key] = value


def ref_id(ref: object) -> object:
    """Database ID for a grid's `ref`. A delayed reading has one only after it is saved."""
    return ref.id if isinstance(ref, LateRead) else ref


class LateReadsMixin:
    """Uses `quality`, `recent_unknowns`, `crops`, `picks`, `store`, `tracker`, `session_id`, and `log` from `Engine`."""

    _strategy: KnownStrategy | None = None

    @property
    def _late_reads(self) -> list[LateRead]:
        return self.__dict__.setdefault("_late_queue", [])

    def _db_failed(self, where: str, error: Exception) -> None:
        """Save failed. Roll back the transaction, start the UI interval, and report the problem by its proper name."""
        self._undo()
        trouble, guard = getattr(self, "db_trouble", None), getattr(self, "_engine_guard", None)
        if trouble is not None:
            trouble(error)
        if guard is not None:
            guard.report(where, error)

    def _undo(self) -> None:
        try:
            self.store.db.rollback()
        except sqlite3.Error:
            pass  # The connection already has no open transaction.

    # Reading.
    def _review_crops(self, frame: np.ndarray, result: SnapshotResult,
                      *, skip: frozenset[tuple[int, int]] = frozenset()) -> list[UnknownCell] | None:
        try:
            return unknown_cells(frame, result, skip=skip)
        except (OSError, ValueError) as error:
            self.log(f"Recortes indisponíveis para conferência: {type(error).__name__}.\n{stack(error)}", show=False)
            return None

    def _record_read(self, frame: np.ndarray, result: SnapshotResult, inventory: Inventory, source: str,
                     at: datetime, *, skip: frozenset[tuple[int, int]] = frozenset(),
                     quantities: dict[str, str] | None = None) -> object | None:
        """Saves the reading before the tracker. Its ID (or `LateRead` if the database write failed) becomes the `ref`."""
        cells = self._review_crops(frame, result, skip=skip)
        if cells is None:
            return None
        read = LateRead(at, source, self.session_id, inventory, cells, tuple(getattr(self, "_last_unidentified", ())),
                        int(frame.shape[0]), estimated_counts=not stack_counts_validated(frame), quantities=quantities or {})
        quiet = getattr(self, "db_quiet", None)
        if self._late_reads or (quiet is not None and quiet()):  # Another reading is queued. This one goes after it.
            return self._keep_late(read)
        try:
            self._insert_read(read)
        except sqlite3.Error as error:
            self._db_failed("gravação da leitura", error)
            return self._keep_late(read)
        if self.tracker.awaiting_character and not self.tracker.has_complete_held_return:
            return read  # Retain the grid's review data until its character is confirmed.
        return read.id

    def _insert_read(self, read: LateRead) -> None:
        slots = {}
        for cell in read.cells:
            if cell.pending_item_id:
                slots.setdefault(cell.pending_item_id, []).append((cell.row, cell.col))
        read.id = self.quality.add_read(read.at, read.source, read.session_id, read.inventory,
                                        quantities=read.quantities, slots=slots, estimated_counts=read.estimated_counts)
        keep = ref_id(self.tracker.entry_base_ref) if self.tracker.awaiting_character else None
        if getattr(self, "picks", None) is not None:
            self._keep_unidentified(read.id, read.pieces, keep=keep)
        self.recent_unknowns.keep(read.id, read.cells, keep=keep)
        self._grid_heights = {read.id: read.grid_height}  # Only the latest reading matters.

    def _keep_late(self, read: LateRead) -> LateRead:
        queue = self._late_reads
        queue.append(read)
        if len(queue) > LATE_KEPT:
            tracker = self.tracker
            used = {id(ref) for ref in (read, tracker._last_ref, tracker._baseline_ref, tracker._entry_baseline_ref,
                                       tracker.held_read_ref)}
            used |= {id(late.back.base_ref) for late in queue if late.back is not None}
            spare = next((late for late in queue if late.back is None and id(late) not in used), None)
            if spare is not None:
                queue.remove(spare)
                self.log("Leitura passiva antiga descartada: há leituras demais esperando o banco.", show=False)
        return read

    def _after_read(self, ref: object | None, *, reconstruction: tuple[return_view.PartialReturn, return_view.Cells] | None = None) -> None:
        """Map return: the link from the reading to the entry, the new unrecognized cells, and
        map loot all go into one transaction (committed by `RunStore.save`). A crash partway through
        leaves the entry unlinked, and it is marked unread when its session becomes active again
        (`_settle_open_run`). It never stays marked "read" without loot or the unread-items notice."""
        back = self.tracker.last_return
        if ref is None or back is None:
            return
        fresh = self._fresh_cells(ref, back, reconstruction)
        unnamed = self._fresh_unnamed(ref, back)
        if isinstance(ref, LateRead) and ref in self._late_reads:
            ref.back, ref.fresh, ref.unnamed = back, tuple(fresh), tuple(unnamed)
            return
        read_id = ref_id(ref)
        height = ref.grid_height if isinstance(ref, LateRead) else self._grid_height(read_id)
        try:
            self._write_return(read_id, back, fresh, height, partial(self._add_unidentified, unnamed),
                               lambda: self._save_run(back.run))
        except Exception as error:  # noqa: BLE001 - Handle expected database, disk, or data errors and log unexpected errors with a stack trace (F8).
            if passes(error):
                self._db_failed("conferência da volta", error)
                self._keep_late(LateRead(datetime.now().astimezone(), "volta", self.session_id, {}, [], (),
                                         height, read_id, back, tuple(fresh), tuple(unnamed)))
            else:
                self._evidence_lost(back, error)
            return
        if fresh:
            self.log(f"{len(fresh)} itens não reconhecidos neste mapa: confira na dashboard.", show=False)

    def _grid_height(self, read_id: int) -> int:
        return self.__dict__.get("_grid_heights", {}).get(read_id, 0)

    def _fresh_cells(self, ref: object, back: ReturnRead, reconstruction=None) -> list[UnknownCell]:
        if back.base_ref is None:  # Without a baseline we cannot tell what is new. The map is already marked "?".
            return []

        def cells(read: object) -> list[UnknownCell]:
            return read.cells if isinstance(read, LateRead) else self.recent_unknowns.of(read)
        after, before = cells(ref), cells(back.base_ref)
        fresh = new_in_map([c for c in after if c.pending_item_id is None],
                           [c for c in before if c.pending_item_id is None])
        if back.return_stacks is None:
            return [*fresh, *self._pending_review_cells(back.pending, {}, before, after)]
        after_slots = {item: slots for item, (_, slots) in back.return_stacks.items()}
        if reconstruction is not None and back.pending:
            original, recovered = reconstruction
            # Keep the passive reading intact for the next map. In this review its crops only prove recovered cells.
            original_crops = {(c.pending_item_id, c.row, c.col): c for c in self._review_crops(original.frame, original.result) or ()
                              if c.pending_item_id}
            after = [crop for cell in after if cell.pending_item_id and (crop := (
                cell if (cell.row, cell.col) in recovered else original_crops.get((cell.pending_item_id, cell.row, cell.col))))]
        return [*fresh, *self._stack_review_cells(back.pending, back.base_pending_cells, after_slots, before, after)]

    @staticmethod
    def _stack_review_cells(pending, before_slots, after_slots, before=(), after=()) -> list[UnknownCell]:
        crops = {(side, cell.pending_item_id, cell.row, cell.col): cell
                 for side, cells in ((stack_review.BASE, before), (stack_review.RETURN, after)) for cell in cells}
        reviews = []
        for index, (key, name) in enumerate(pending.items()):
            base = [(r, c, stack_review.BASE) for r, c in before_slots.get(key, ())]
            back = [(r, c, stack_review.RETURN) for r, c in after_slots.get(key, ())]
            if not base and not back:  # An older baseline may have no saved positions.
                reviews.append(UnknownCell(-1, index, None, None, None, pending_item_id=key, name=name))
                continue
            primary, *extras = back or base
            other = base if back else []
            for i, (row, col, side) in enumerate([primary, *sorted([*extras, *other])]):
                cell = crops.get((side, key, row, col)) or UnknownCell(row, col, None, None, None,
                                                                      pending_item_id=key, name=name)
                reviews.append(replace(cell, confidence_only=bool(i), stack_side=side))
        return reviews

    @staticmethod
    def _pending_review_cells(pending, positions, before=(), after=()) -> list[UnknownCell]:
        # One difference per item: use the return crop if available, otherwise the baseline crop.
        if not pending:
            return []
        fresh = []
        crops = {c.pending_item_id: c for c in (*before, *after) if c.pending_item_id}
        by_slot = {(c.pending_item_id, c.row, c.col): c for c in (*before, *after) if c.pending_item_id}
        for index, (key, name) in enumerate(pending.items()):
            primary = crops.get(key)
            slots = positions.get(key, ())
            # Only the original delta review contributes loot. Additional rows use the same pending status.
            if primary is None:
                row, col = slots[0] if slots else (-1, index)
                primary = UnknownCell(row, col, None, None, None, pending_item_id=key, name=name)
            fresh.append(primary)
            for row, col in slots:
                if (row, col) != (primary.row, primary.col):
                    cell = by_slot.get((key, row, col)) or UnknownCell(row, col, None, None, None,
                                                                    pending_item_id=key, name=name)
                    fresh.append(replace(cell, confidence_only=True))
        return fresh

    def _fresh_unnamed(self, ref: object, back: ReturnRead) -> list[UnidentifiedUnique]:
        if getattr(self, "picks", None) is None:
            return []
        kept = self.__dict__.get("_unidentified_reads", {})

        def pieces(read: object) -> tuple:
            return read.pieces if isinstance(read, LateRead) else kept.get(read, ())
        return self._new_unidentified(pieces(ref), pieces(back.base_ref), back)

    def _write_return(self, read_id: int, back: ReturnRead, fresh, grid_height: int, unnamed, save) -> None:
        base_id = ref_id(back.base_ref)
        lost_base = isinstance(back.base_ref, LateRead) and base_id is None
        back = replace(back, base_ref=base_id)
        self.quality.link_return(read_id, back, commit=False)
        if base_id is None:
            fresh = [cell for cell in fresh if cell.stack_side != stack_review.BASE]
        # The existing integer field stores 0 for a pending quantity. Review receives it as null.
        cells = []
        for index, cell in enumerate(fresh):
            name = f"{read_id}_{cell.row}_{cell.col}"
            if cell.pending_item_id:
                name = f"{name}_quantity_{index}"
            image = str(save_crop(cell, self.crops, name)) if cell.crop is not None else ""
            cells.append((cell.row, cell.col, cell.quantity or 0, image))
        if cells:
            key: RunKey = (back.run.started_at.isoformat(), back.run.seed)
            self.quality.add_unknowns(read_id, key, back.entry, cells, grid_height, commit=False,
                                      waystones=frozenset((c.row, c.col) for c in fresh if c.waystone),
                                      suggestions=[(c.pending_item_id, c.name) for c in fresh],
                                      confidence_only=frozenset(index for index, cell in enumerate(fresh)
                                                                if cell.confidence_only),
                                      stack_sides=[cell.stack_side for cell in fresh], base_read_id=back.base_ref)
        if getattr(self, "picks", None) is not None:
            unnamed(back)
        # A discarded delayed baseline could still have supplied quantities to the in-memory return.
        back.run.missing_segments += int(lost_base)
        try:
            save()
        except BaseException:
            back.run.missing_segments -= int(lost_base)
            raise
        if lost_base:
            self.tracker.version += 1
        if cells:
            self.quality.wrote((back.run.started_at.isoformat(), back.run.seed), len(cells))

    def _add_unidentified(self, pieces, back: ReturnRead) -> None:
        key = (back.run.started_at.isoformat(), back.run.seed)
        self.picks.add_pieces(key, back.entry, list(pieces), commit=False)

    def _save_run(self, run: Run) -> None:
        """Saves the map and anything in the open transaction with it (committed by `RunStore.save`)."""
        self._save_reviewable_run(run, self.session_id)

    def _save_reviewable_run(self, run: Run, session_id: int | None) -> None:
        if run.consumption_reviews:
            self.store.save(run, session_id, review_image=self._consumption_image)
        else:
            self.store.save(run, session_id)

    def _consumption_image(self, review: QuantityReview) -> str:
        read_id = ref_id(review.ref)
        cells = review.ref.cells if isinstance(review.ref, LateRead) else self.recent_unknowns.of(read_id)
        cell = next((cell for cell in cells if cell.pending_item_id == review.key and cell.crop is not None
                     and (review.cell is None or (cell.row, cell.col) == review.cell)), None)
        if cell is None or read_id is None:
            return ""
        return str(save_crop(cell, self.crops, f"{read_id}_{cell.row}_{cell.col}_consumption_{review.side}"))

    def _evidence_lost(self, back: ReturnRead | None, error: Exception) -> None:
        self._undo()
        if back is not None and back.base_fresh:  # Without evidence, the entry does not count as read (an entry without a baseline is already flagged).
            back.run.missing_segments += 1
        self.tracker.version += 1
        detail = "" if isinstance(error, (sqlite3.Error, OSError, ValueError)) else "\n" + stack(error)
        self.log(f"Conferência da volta não gravada: {type(error).__name__}. Entrada marcada.{detail}", show=False)

    # Pending writes.
    def _flush_late(self, *, strict: bool = False) -> bool:
        """Saves pending database writes in order. False if still blocked (locked or full), with nothing removed from the queue."""
        strategy = self._strategy
        if strategy is not None and strategy.changed:
            try:
                for key, value in strategy.changed.items():
                    self.store.set_setting(key, value)
            except sqlite3.Error as error:
                if strict:
                    self._undo()
                    raise
                self._db_failed("contagem dos tablets", error)
                return False
            strategy.changed = {}
        queue = self._late_reads
        while queue:
            late = queue[0]
            try:
                self._write_late(late)
            except Exception as error:  # noqa: BLE001 - Defer transient failures. Flag the entry for other failures and log the stack trace.
                if passes(error):
                    if strict:
                        self._undo()
                        raise
                    self._db_failed("leitura guardada", error)
                    return False
                self._evidence_lost(late.back, error)
            queue.pop(0)
        return True

    def _write_late(self, late: LateRead) -> None:
        if late.id is None:
            self._insert_read(late)
        if late.back is None:
            return
        back = late.back
        self._write_return(late.id, back, late.fresh, late.grid_height,
                           partial(self._add_unidentified, late.unnamed),
                           lambda: self._save_reviewable_run(back.run, late.session_id))

    def _late_cells(self, key: RunKey) -> int:
        """Unrecognized cells from a map that are still waiting for the database."""
        return sum(len(late.fresh) for late in self._late_reads
                   if late.back is not None and (late.back.run.started_at.isoformat(), late.back.run.seed) == key)

    def _forget_waiting(self, session_id: int) -> None:
        """Session deleted by the player. Its pending writes will not be saved later."""
        self._late_reads[:] = [late for late in self._late_reads if late.session_id != session_id]
        unsaved = self.__dict__.get("_unsaved") or {}
        self._unsaved = {key: value for key, value in unsaved.items() if value[1] != session_id}

    # Entry cost.
    def _map_cost(self) -> RunCost | None:
        """Cost of the new map (`CostDesk.entry_cost`). Without database access, use the last strategy read."""
        quiet = getattr(self, "db_quiet", None)
        waiting = self._strategy is not None and self._strategy.changed  # Count uses that the database does not have yet in memory.
        if not waiting and (quiet is None or not quiet()):
            try:
                return self.costs.entry_cost()
            except sqlite3.Error as error:
                self._db_failed("custo do mapa", error)
        if self._strategy is None:
            return RunCost("profile", [CostLine(COST_UNREAD, 1, 0.0, unpriced=True)])
        desk = CostDesk(self._strategy, self.catalog)
        desk.extra_price = self.costs.extra_price
        return desk.entry_cost()
