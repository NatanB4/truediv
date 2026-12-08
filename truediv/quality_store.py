"""Inventory readings and unrecognized cells in the same SQLite database as runs.

Supports profit confidence. Each reading is stored so the player can choose a map's baseline
after it ends. Cells the reader did not recognize on a map return remain
visible with their crops until the player labels or dismisses them.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
import json
import sqlite3

from truediv import db_schema, pending_evidence
from truediv.consumption_review import difference
from truediv.costs import RunCost
from truediv.messages import message_text
from truediv.run_check import BROKEN, READABLE, BadText, aware, rows as clean_rows
from truediv.quotes import (Stack, attach, dump_inventory, dump_pairs, dump_quotes, inventory_from_json, stack_from_json,
                            stack_json, usable_unit, whole)
from truediv.runs import Inventory, ReturnRead, counted, value_of

READS_KEPT_DAYS = 45  # Standalone readings (without a map) older than this are removed from the database.


class StaleCorrection(ValueError):
    """The saved evidence no longer has the expected state for correction (already applied or undone)."""


class CellStatus(StrEnum):
    PENDING = "pending"  # Visible, waiting for the player.
    LABELED = "labeled"  # The player identified the item. It was added to map loot.
    DISMISSED = "dismissed"  # The player said it does not count (notice dismissed).


class BaseKind(StrEnum):
    FRESH = "fresh"  # Hideout reading after the previous return.
    STALE = "stale"  # Stale baseline.
    NONE = "none"  # No baseline. The entry's loot was excluded.


RunKey = tuple[str, int]
_STATUSES = frozenset(status.value for status in CellStatus)


@dataclass(frozen=True)
class EntryRead:
    """The reading that closed a map entry, with the baseline used and any manually selected baseline."""

    read_id: int
    entry: int
    at: str
    entered_at: str | None
    inventory: Inventory
    base_read_id: int | None
    base_kind: BaseKind
    loot: Inventory
    manual_read_id: int | None
    manual_loot: Inventory | None
    session_id: int | None = None  # Session in which the reading was made. Possible baselines come only from that session.
    reviewed_quantities: frozenset[str] = frozenset()

    @property
    def current_loot(self) -> Inventory:
        return self.manual_loot if self.manual_loot is not None else self.automatic_loot

    @property
    def automatic_loot(self) -> Inventory:
        # Anything sent to review can be included only through the player's label, even when the baseline changes.
        return {key: stack for key, stack in self.loot.items() if key not in self.reviewed_quantities}


def _utc(at: datetime) -> str:
    """Reading timestamps in UTC, so text comparison sorts correctly across time zone changes."""
    return at.astimezone(UTC).isoformat()


def _load(raw: str | None) -> Inventory:
    return inventory_from_json(json.loads(raw or "{}"))


def _legible(rows: list[tuple], build: Callable[[tuple], object] = tuple) -> list:
    """Builds each reading or cell row through `build`. Rejects non-UTF-8 text or an unreadable value, so map
    loot and baselines never come from substituted text. All callers handle `sqlite3.DataError`."""
    if any(isinstance(value, BadText) for row in rows for value in row):
        raise sqlite3.DataError("texto ilegível numa leitura")
    try:
        return [build(row) for row in rows]
    except BROKEN as error:
        raise sqlite3.DataError("valor ilegível numa leitura") from error


def unread(db: sqlite3.Connection, run: tuple[str, int]) -> bool:
    """Whether any reading has a stack that cannot be read in full. A map left open then cannot reopen as confirmed."""
    try:
        rows = db.execute("""SELECT inventory_json, loot_json, manual_loot_json, at, entered_at, base_kind, entry, base_read_id,
                                    manual_read_id, session_id
                             FROM inventory_reads WHERE run_started_at = ? AND run_seed = ?""", run).fetchall()
        return not all(_legible(rows, lambda r: all(
            whole(stack) for raw in r[:3] for stack in json.loads(raw or "{}").values()) and bool(BaseKind(r[5]))))
    except sqlite3.OperationalError:
        raise  # Temporarily locked or busy. This does not establish an unreadable reading and would persist a flag on a healthy map.
    except sqlite3.Error:
        return True


def _labeled(cell: dict) -> dict:
    """The cell as read. A label with an unreadable price becomes an unquoted stack (unit value 0 with no lot, quotes.py)."""
    cell["confidence_only"] = False
    if cell["status"] == CellStatus.LABELED and not cell["waystone"] and usable_unit(cell["label_unit"]) is None:
        cell["label_unit"] = 0.0
    return cell


def cell_label_stack(cell: dict) -> Stack:
    """Stack saved with the Waystone label. Old labels stored only the unit value."""
    if cell["label_stack"] is not None:
        try:
            return stack_from_json(json.loads(cell["label_stack"]))
        except BROKEN:
            return Stack(cell["label_quantity"], 0.0)
    return Stack(cell["label_quantity"], usable_unit(cell["label_unit"]) or 0.0)


def _dated(started_at: object) -> bool:
    try:
        return aware(started_at) is not None
    except BROKEN:
        return False


class QualityStore:
    def __init__(self, db: sqlite3.Connection) -> None:
        self.db = db
        db_schema.ensure_quality_tables(self.db)  # Database opened without RunStore (demo, tests).
        self.version = 0  # Changes with each label, dismissal, or baseline choice.
        self._counts: dict[RunKey, dict[str, int]] | None = None
        self._known: dict[RunKey, dict[str, int]] = {}  # The most recently read cells (`known_counts`).
        self._wrote: dict[RunKey, int] = {}  # Those that became visible after that reading (`wrote`).
        self._written: set[RunKey] = set()  # The maps for all of them, even after reading (`written`).
        self._lost: list[int | None] = []  # Session of each cell with an unreadable map (`counts` fills this in).
        self._manual: set[RunKey] | None = None
        if (level := getattr(db, "level", None)) is not None:
            level.cells = self.counts  # Profit level (run_level.py) uses the same cells as the badge in the list.

    def _changed(self) -> None:
        """Call this also when readings or cells are written or deleted externally (deleted session, uniques), so these
        caches and the confidence caches (`version`) never refer to a row that no longer exists."""
        self.version += 1
        self._counts = self._manual = None

    # Readings.
    def add_read(self, at: datetime, source: str, session_id: int | None, inventory: Inventory,
                 *, quantities: dict[str, str] | None = None, slots=None, estimated_counts: bool = False) -> int:
        """Saves a reading. Its ID becomes the grid's `ref` in the tracker."""
        cursor = self.db.execute(
            """INSERT INTO inventory_reads (at, source, session_id, inventory_json, value_divine, pending_quantities, estimated_counts)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (_utc(at), source, session_id, dump_inventory(inventory), value_of(inventory),
             json.dumps(quantities) if quantities else None, int(estimated_counts)))
        pending_evidence.save_slots(self.db, cursor.lastrowid, slots)
        self.db.commit()
        return int(cursor.lastrowid)

    def link_return(self, read_id: int, back: ReturnRead, commit: bool = True) -> None:
        """Links the reading to the map entry it closed, with the baseline and computed loot.
        `commit=False`: keep it in the open transaction so it is saved with the run (`RunStore.save`)."""
        kind = BaseKind.NONE if back.base_ref is None else BaseKind.FRESH if back.base_fresh else BaseKind.STALE
        self.db.execute(
            """UPDATE inventory_reads SET run_started_at = ?, run_seed = ?, entry = ?, entered_at = ?,
                      base_read_id = ?, base_kind = ?, loot_json = ? WHERE id = ?""",
            (back.run.started_at.isoformat(), back.run.seed, back.entry,
             _utc(back.entered_at) if back.entered_at else None,
             back.base_ref if isinstance(back.base_ref, int) else None, kind.value, dump_inventory(back.loot), read_id))
        if commit:
            self.db.commit()

    def entries(self, run: RunKey) -> list[EntryRead]:
        reviewed: dict[int, set[str]] = {}
        for entry, key in self.db.execute(
            """SELECT entry, suggested_id FROM unknown_cells
               WHERE run_started_at = ? AND run_seed = ? AND suggested_id IS NOT NULL
               AND consumption_review IS NULL""", run):
            reviewed.setdefault(entry, set()).add(key)
        rows = self.db.execute(
            """SELECT id, entry, at, entered_at, inventory_json, base_read_id, base_kind, loot_json,
                      manual_read_id, manual_loot_json, session_id
               FROM inventory_reads WHERE run_started_at = ? AND run_seed = ? ORDER BY entry""", run).fetchall()
        return _legible(rows, lambda r: EntryRead(
            r[0], r[1], r[2], r[3], _load(r[4]), r[5], BaseKind(r[6]), _load(r[7]), r[8],
            _load(r[9]) if r[9] is not None else None, r[10], frozenset(reviewed.get(r[1], ()))))

    def candidates(self, entry: EntryRead, run: RunKey, limit: int = 6) -> list[dict]:
        """Readings from before the map entry, newest first, are the possible baselines.

        Only readings from that entry's session (a new session starts fresh, so another session's grid cannot be its baseline,
        and a reading without a session is not a possible baseline) and only from its context (`_context_start`).
        A reading from before the previous map entry would credit that map's loot to this one."""
        floor = self._context_start(entry, run) if entry.session_id is not None else None
        if floor is None:
            return []
        rows = self.db.execute(
            """SELECT id, at, source, value_divine, inventory_json FROM inventory_reads
               WHERE at < ? AND at >= ? AND id != ? AND session_id = ? ORDER BY at DESC LIMIT ?""",
            (entry.entered_at or entry.at, floor, entry.read_id, entry.session_id, limit)).fetchall()
        def candidate(row):
            read_id, at, source, saved_value, raw = row
            inventory = _load(raw)
            value = usable_unit(saved_value)
            if any(stack.unpriced for stack in inventory.values()):
                value = None
            elif value is None:
                value = value_of(inventory)
            return {"read_id": read_id, "at": at, "source": source, "inventory": inventory, "value_divine": value}

        return _legible(rows, candidate)

    def _context_start(self, entry: EntryRead, run: RunKey) -> str | None:
        """Earliest time a reading can serve as the entry baseline: the previous read return in the session,
        or, if the previous map entry was left unread, the start of that entry (earlier readings do not contain
        that map's loot). None if its start is unknown (unread reentry in the previous map), so
        offer no readings."""
        before, session = entry.entered_at or entry.at, entry.session_id
        linked = self.db.execute(
            """SELECT MAX(at) FROM inventory_reads
               WHERE session_id = ? AND run_started_at IS NOT NULL AND at < ? AND id != ?""",
            (session, before, entry.read_id)).fetchone()[0] or ""
        started = run[0]  # Reentry: the previous entry is for this map, which started here.
        if entry.entry == 1:  # First entry: the previous entry is the last one from the session's previous map.
            previous = self.db.execute(
                """SELECT started_at, seed, entries FROM runs WHERE session_id = ? AND started_at < ?
                   ORDER BY started_at DESC LIMIT 1""", (session, run[0])).fetchone()
            if previous is None:
                return linked
            started, seed, entries = previous
            read = self.db.execute("SELECT 1 FROM inventory_reads WHERE run_started_at = ? AND run_seed = ? AND entry = ?",
                                   (started, seed, entries)).fetchone()
            if read is None and (not isinstance(entries, int) or entries > 1):
                return None
        try:
            return max(linked, _utc(aware(started)))
        except (ValueError, TypeError, OverflowError, OSError):  # Previous map with an unreadable stored date.
            return None

    def last_read_at(self, session_id: int | None, since: datetime) -> datetime | None:
        """Latest session reading from `since` onward (the engine was running at that time)."""
        if session_id is None:
            return None
        rows = self.db.execute("SELECT MAX(at) FROM inventory_reads WHERE session_id = ? AND at >= ?",
                               (session_id, _utc(since))).fetchall()
        return _legible(rows, lambda row: datetime.fromisoformat(row[0]) if row[0] else None)[0]

    def read_inventory(self, read_id: int) -> tuple[str, Inventory] | None:
        rows = self.db.execute("SELECT at, inventory_json FROM inventory_reads WHERE id = ?", (read_id,)).fetchall()
        return next(iter(_legible(rows, lambda row: (row[0], _load(row[1])))), None)

    def has_estimated_counts(self, base_id: int, return_id: int) -> bool:
        return self.db.execute("SELECT 1 FROM inventory_reads WHERE id IN (?, ?) AND estimated_counts IS NOT 0",
                               (base_id, return_id)).fetchone() is not None

    def pending_quantities(self, read_id: int) -> dict[str, str]:
        rows = self.db.execute("SELECT pending_quantities FROM inventory_reads WHERE id = ?", (read_id,)).fetchall()

        def load(row):
            values = json.loads(row[0] or "{}")
            if not isinstance(values, dict) or any(not isinstance(name, str) or not name for name in values.values()):
                raise ValueError("quantidades pendentes ilegíveis")
            return values

        return next(iter(_legible(rows, load)), {})

    def manual_bases(self) -> set[RunKey]:
        """Maps with a manually selected baseline. Cached until the next correction because the query reads the whole
        readings table, and every historical map's confidence consults it."""
        if self._manual is None:
            rows = self.db.execute(
                "SELECT DISTINCT run_started_at, run_seed FROM inventory_reads WHERE manual_read_id IS NOT NULL").fetchall()
            self._manual = {(r[0], r[1]) for r in rows}
        return self._manual

    def prune(self, now: datetime) -> None:
        """Deletes old readings without maps. Keeps readings that closed entries or served as baselines."""
        limit = _utc(now - timedelta(days=READS_KEPT_DAYS))
        self.db.execute(
            """DELETE FROM inventory_reads WHERE run_started_at IS NULL AND at < ?
               AND id NOT IN (SELECT base_read_id FROM inventory_reads WHERE base_read_id IS NOT NULL)
               AND id NOT IN (SELECT manual_read_id FROM inventory_reads WHERE manual_read_id IS NOT NULL)""",
            (limit,))
        pending_evidence.delete_orphans(self.db)
        self.db.commit()

    # Unrecognized cells.
    def add_unknowns(self, read_id: int, run: RunKey, entry: int, cells: list[tuple[int, int, int, str]],
                     grid_height: int = 0, commit: bool = True,
                     *, waystones: frozenset[tuple[int, int]] = frozenset(),
                     suggestions: list[tuple[str | None, str | None]] | None = None,
                     confidence_only: frozenset[int] = frozenset(), manual: bool = False) -> None:
        """`cells`: (row, column, quantity read, crop path). `grid_height`: grid height in px."""
        primary, extra = None, []
        for index, ((row, col, qty, image), (item_id, name)) in enumerate(
                zip(cells, suggestions or [(None, None)] * len(cells), strict=True)):
            if index in confidence_only:
                extra.append((row, col, image))
                continue
            pending_evidence.add_cells(self.db, primary, extra, manual=manual)
            extra = []
            primary = self.db.execute(
                """INSERT INTO unknown_cells (read_id, run_started_at, run_seed, entry, row, col, quantity, image,
                                              grid_height, waystone, suggested_id, suggested_name)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (read_id, *run, entry, row, col, qty, image, grid_height, not item_id and (row, col) in waystones,
                 item_id, name)).lastrowid
            if manual:
                self.db.execute("INSERT INTO settings VALUES (?, '1')", (f"{pending_evidence.MANUAL}{primary}",))
        pending_evidence.add_cells(self.db, primary, extra, manual=manual)
        if commit:
            self.db.commit()
        self._changed()

    def cells(self, run: RunKey) -> list[dict]:
        rows = self.db.execute(
            """SELECT id, entry, row, col, quantity, image, status, item_id, label_quantity, label_unit,
                      waystone, label_stack, suggested_id, suggested_name, consumption_review
               FROM unknown_cells WHERE run_started_at = ? AND run_seed = ? ORDER BY entry, row, col""",
            run).fetchall()
        keys = ("id", "entry", "row", "col", "quantity", "image", "status", "item_id", "label_quantity", "label_unit",
                "waystone", "label_stack", "suggested_id", "suggested_name", "consumption_review")
        return ([_labeled(dict(zip(keys, row))) for row in rows]
                + [pending_evidence.as_dict(parent, i, cell) for parent in pending_evidence.groups(self.db, run=run)
                   for i, cell in enumerate(pending_evidence.cells(parent[-1])) if cell.status != "retired"])

    def cell(self, cell_id: int) -> dict | None:
        if cell_id < 0:
            found = pending_evidence.find(self.db, cell_id)
            return pending_evidence.as_dict(found[0], found[1], found[2][found[1]]) if found else None
        rows = self.db.execute(
            """SELECT id, run_started_at, run_seed, entry, quantity, image, status, item_id, label_quantity, label_unit,
                      grid_height, waystone, label_stack, suggested_id, consumption_review
               FROM unknown_cells WHERE id = ?""", (cell_id,)).fetchall()
        keys = ("id", "started_at", "seed", "entry", "quantity", "image", "status", "item_id", "label_quantity",
                "label_unit", "grid_height", "waystone", "label_stack", "suggested_id", "consumption_review")
        return next(iter(_legible(rows, lambda row: _labeled(dict(zip(keys, row))))), None)

    def counts(self) -> dict[RunKey, dict[str, int]]:
        """Per map: visible, labeled, and dismissed cells. An unreadable cell status counts as visible. If the map
        is unreadable, count it on possible matching maps (`_maps_of`), or across the session if none match (`lost_cells`).
        An unreadable cell never makes the profit appear firm."""
        if self._counts is None:
            rows = self.db.execute(
                """SELECT read_id, run_started_at, run_seed, status, COUNT(*) FROM unknown_cells
                   WHERE consumption_review IS NULL
                   GROUP BY read_id, run_started_at, run_seed, status""").fetchall()
            rows.extend((read_id, started_at, seed, cell.status, 1)
                        for _, read_id, started_at, seed, _, _, _, raw in pending_evidence.groups(self.db)
                        for cell in pending_evidence.cells(raw) if cell.status != "retired")
            counts: dict[RunKey, dict[str, int]] = {}
            self._lost = []
            for read_id, started_at, seed, status, count in rows:
                maps = self._maps_of(started_at, seed)
                status = status if status in _STATUSES else CellStatus.PENDING.value
                for key in maps:
                    counts.setdefault(key, {s.value: 0 for s in CellStatus})[status] += count
                if not maps:
                    session = self.db.execute("SELECT session_id FROM inventory_reads WHERE id = ?", (read_id,)).fetchone()
                    self._lost += [session[0] if session else None] * count
            self._counts = self._known = counts
            self._wrote = {}
        return self._counts

    def wrote(self, run: RunKey, cells: int) -> None:
        """`cells` cells just became visible (saved, or a correction was undone). Until the next read (`counts`),
        `known_counts` adds them so the UI does not describe a database state that lacks them."""
        self._written.add(run)
        if cells and self._counts is None:
            self._wrote[run] = self._wrote.get(run, 0) + cells

    def known_counts(self) -> tuple[dict[RunKey, dict[str, int]], bool]:
        """`counts` without reading the database: the latest cells read and whether nothing has changed since."""
        known = dict(self._known)
        for run, cells in self._wrote.items():
            found = known.get(run, {})
            known[run] = {**found, CellStatus.PENDING.value: found.get(CellStatus.PENDING.value, 0) + cells}
        return known, self._counts is not None

    def written(self) -> dict[RunKey, dict[str, int]]:
        """Visible cells only for maps this process wrote to (`wrote`): what it knows without the database."""
        known, _ = self.known_counts()
        return {run: known[run] for run in self._written if run in known}

    def known_lost(self, session_id: int | None) -> int:
        """`lost_cells` without touching the database: most recently read cells."""
        return sum(1 for session in self._lost if session_id is None or session in (session_id, None))

    def _maps_of(self, started_at: object, seed: object) -> list[RunKey]:
        """The map for a cell. If its stored start or seed cannot be read, use maps matching the other field."""
        dated, whole = _dated(started_at), isinstance(seed, int)
        if dated and whole:
            return [(started_at, seed)]
        column, value = ("seed", seed) if whole else ("started_at", started_at if dated else None)
        return self.db.execute(f"SELECT started_at, seed FROM runs WHERE {column} = ?", (value,)).fetchall()

    def lost_cells(self, session_id: int | None) -> int:
        """Cells with an unreadable map in the session (None = all). A cell whose session is unknown counts in all sessions."""
        self.counts()
        return sum(1 for session in self._lost if session_id is None or session in (session_id, None))

    # Runs outside the tracker (already closed maps).
    def update_run(self, run: RunKey, loot: Inventory, missing: int, stale: list[int], *,
                   consumption: tuple[Inventory, bool] | None = None, cost: RunCost | None = None,
                   estimated_counts: bool = False) -> bool:
        row = self._run(run, "excluded_json")
        if row is None:
            return False
        counted_loot = counted(loot, json.loads(row[0] or "[]"))
        values = {"loot_json": dump_pairs(loot), "loot_divine": value_of(counted_loot), "missing_segments": missing,
                  "stale_entries_json": json.dumps(stale), "quotes_json": dump_quotes(loot)}
        if consumption is not None:
            consumed, pending = consumption
            values.update(consumed_json=dump_inventory(consumed), consumption_pending=int(pending))
        if cost is not None:
            values["cost_json"] = json.dumps(cost.to_dict())
        if estimated_counts:
            values["estimated_counts"] = 1
        check = getattr(self.db, "check", None)  # An unreadable column that did not change stays as is in the database.
        for name in check.kept(run, values) if check is not None else ():
            del values[name]
        self.db.execute(f"UPDATE runs SET {', '.join(f'{name} = ?' for name in values)} WHERE started_at = ? AND seed = ?",
                        (*values.values(), *run))
        self.db.commit()
        return True

    def _run(self, run: RunKey, *names: str) -> tuple | None:
        """Map columns as read by the list. None if the map does not exist or cannot be summed (run_check.py)."""
        usable = READABLE if hasattr(self.db, "check") else "1"
        names = ("started_at", "seed", *names)
        found = self.db.execute(f"SELECT {', '.join(names)} FROM runs WHERE started_at = ? AND seed = ? AND {usable}",
                                run).fetchall()
        return clean_rows(self.db, names, found)[0][2:] if found else None

    def run_state(self, run: RunKey) -> tuple[Inventory, int, list[int]] | None:
        row = self._run(run, "loot_json", "missing_segments", "stale_entries_json", "quotes_json")
        return (attach(json.loads(row[0]), row[3]), row[1], json.loads(row[2] or "[]")) if row else None

    def run_cost(self, run: RunKey) -> RunCost | None:
        row = self._run(run, "cost_json")
        return RunCost.from_json(row[0]) if row else None

    def consumption_change(self, run: RunKey, previous: dict) -> tuple[Inventory, Inventory, Inventory, bool]:
        """After saving the evidence, recalculate only the labeled item and entry."""
        key = previous["suggested_id"]
        rows = [cell for cell in self.cells(run) if cell["consumption_review"] is not None]
        group = [cell for cell in rows if cell["entry"] == previous["entry"] and cell["suggested_id"] == key]

        def calculate(cells):
            return difference(key, [(cell["consumption_review"],
                                     cell_label_stack(cell) if cell["status"] == CellStatus.LABELED else None)
                                    for cell in cells])

        old = calculate([previous if cell["id"] == previous["id"] else cell for cell in group])
        new = calculate(group)
        saved = self._run(run, "consumed_json", "consumption_untracked")
        if saved is None:
            raise ValueError(message_text("engine.unique.run_missing"))
        consumed, untracked = saved
        pending = bool(untracked) or any(cell["status"] != CellStatus.LABELED for cell in rows)
        return _load(consumed), old, new, pending

    # Corrections with evidence: save the run and evidence in one transaction or save neither.
    def _correct(self, evidence: str, params: tuple, write_run: Callable[[], object] | None = None) -> int | None:
        """Saves correction evidence and, using `write_run`, the corrected run in one transaction.

        The evidence UPDATE opens the transaction and matches only the expected state (`... AND status = ?`).
        Repeating the same correction changes nothing. `write_run` saves the run and closes the transaction with
        its commit (`RunStore.save` or `update_run`, which commit only at the end). Any failure rolls back
        both writes, so there is no "edited profit with evidence still to update".
        Returns the evidence's `lastrowid` (the row ID for an INSERT)."""
        self.db.commit()  # Pending work from earlier stays out of this transaction.
        try:
            cursor = self.db.execute(evidence, params)
            if cursor.rowcount != 1:
                raise StaleCorrection(message_text("engine.quality.correction_stale"))
            if write_run is not None and write_run() is False:
                raise ValueError(message_text("engine.unique.run_missing"))
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise
        self._changed()
        return cursor.lastrowid

    def label_cell(self, cell_id: int, at: datetime, item_id: str, quantity: int, unit: float | None,
                   write_run: Callable[[], object] | None = None, *, stack: Stack | None = None) -> None:
        """Save the cell label, together with the map change when it affects loot or cost."""
        if cell_id < 0:
            self._extra_status(cell_id, CellStatus.PENDING, CellStatus.LABELED, quantity)
            return
        self._correct(
            """UPDATE unknown_cells SET status = ?, item_id = ?, label_quantity = ?, label_unit = ?, label_stack = ?,
                      changed_at = ?
               WHERE id = ? AND status = ?""",
            (CellStatus.LABELED.value, item_id, quantity, unit, json.dumps(stack_json(stack)) if stack else None,
             _utc(at), cell_id, CellStatus.PENDING.value), write_run)

    def dismiss_cell(self, cell_id: int, at: datetime) -> None:
        if cell_id < 0:
            self._extra_status(cell_id, CellStatus.PENDING, CellStatus.DISMISSED)
            return
        self._correct("UPDATE unknown_cells SET status = ?, changed_at = ? WHERE id = ? AND status = ?",
                      (CellStatus.DISMISSED.value, _utc(at), cell_id, CellStatus.PENDING.value))

    def restore_cell(self, cell_id: int, was: str, at: datetime, write_run: Callable[[], object] | None = None,
                     *, run: RunKey | None = None, consumption: bool = False) -> None:
        """Cell returned to review. `write_run` removes the item the label added to the map."""
        if run is None and (found := self.cell(cell_id)) is not None:
            run = found["started_at"], found["seed"]
        if cell_id < 0:
            self._extra_status(cell_id, was, CellStatus.PENDING)
        else:
            self._correct(
                """UPDATE unknown_cells SET status = ?, item_id = NULL, label_quantity = NULL, label_unit = NULL, label_stack = NULL,
                          changed_at = ? WHERE id = ? AND status = ?""",
                (CellStatus.PENDING.value, _utc(at), cell_id, was), write_run)
        if run is not None and not consumption:
            self.wrote(run, 1)

    def _extra_status(self, cell_id, was, status, quantity=None):
        parameters = pending_evidence.replacement(pending_evidence.find(self.db, cell_id), was, status, quantity)
        if parameters is None:
            raise StaleCorrection(message_text("engine.quality.correction_stale"))
        self._correct("UPDATE settings SET value = ? WHERE key = ? AND value = ?", parameters)

    def set_manual_base(self, read_id: int, manual_read_id: int | None, loot: Inventory | None,
                        was: int | None, write_run: Callable[[], object], *,
                        run: RunKey | None = None, entry: int = 0, reviews=()) -> None:
        """Manually selected baseline (or return to automatic with None). `was`: previously saved choice."""
        added = 0

        def write():
            nonlocal added
            if run is not None:
                if manual_read_id is None and was is not None:
                    self._retire_manual_reviews(run, entry)
                elif reviews:
                    added = self._manual_reviews(manual_read_id, run, entry, reviews)
            return write_run()

        self._correct(
            "UPDATE inventory_reads SET manual_read_id = ?, manual_loot_json = ? WHERE id = ? AND manual_read_id IS ?",
            (manual_read_id, dump_inventory(loot) if loot is not None else None, read_id, was), write)
        if added and run is not None:
            self.wrote(run, added)

    def _manual_reviews(self, read_id, run, entry, reviews):
        existing = {cell["suggested_id"]: cell for cell in self.cells(run)
                    if cell["entry"] == entry and cell["suggested_id"] and cell["consumption_review"] is None
                    and not cell["confidence_only"]}
        added, groups = 0, {}
        for cell in reviews:
            groups.setdefault(cell.pending_item_id, []).append(cell)
        for item, group in groups.items():
            if (primary := existing.get(item)) is None:
                self.add_unknowns(read_id, run, entry, [(c.row, c.col, 0, "") for c in group], commit=False,
                                  suggestions=[(item, c.name) for c in group],
                                  confidence_only=frozenset(range(1, len(group))), manual=True)
                added += len(group)
            else:
                slot = primary["row"], primary["col"]
                if slot[0] < 0:
                    slot = group[0].row, group[0].col
                added += pending_evidence.add_cells(self.db, primary["id"],
                                                    [(c.row, c.col, "") for c in group
                                                     if c.row >= 0 and (c.row, c.col) != slot], manual=True)
        return added

    def _retire_manual_reviews(self, run, entry):
        rows = self.db.execute("""
            SELECT c.id, c.status, manual.key IS NOT NULL FROM unknown_cells AS c
            LEFT JOIN settings AS manual ON manual.key = ? || c.id AND manual.value = '1'
            WHERE c.run_started_at = ? AND c.run_seed = ? AND c.entry = ?
                AND c.suggested_id IS NOT NULL AND c.consumption_review IS NULL
        """, (pending_evidence.MANUAL, *run, entry)).fetchall()
        for cell_id, status, manual_parent in rows:
            if manual_parent and status in (CellStatus.PENDING, CellStatus.DISMISSED):
                self.db.execute("DELETE FROM unknown_cells WHERE id = ?", (cell_id,))
                self.db.execute("DELETE FROM settings WHERE key IN (?, ?)",
                                (f"{pending_evidence.MANUAL}{cell_id}", f"{pending_evidence.CELLS}{cell_id}"))
            else:
                pending_evidence.retire_manual(self.db, cell_id)
