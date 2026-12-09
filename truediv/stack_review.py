"""Evidence and lot accounting for a pending stack on one map entry."""

from dataclasses import dataclass, replace
import json
from math import isclose
from typing import TYPE_CHECKING

from truediv import pending_evidence as evidence
from truediv.loot_diff import merge
from truediv.messages import message_text
from truediv.pending_evidence import CellStatus
from truediv.quotes import Inventory, Stack, resized, stack_from_json, stack_json, usable_unit, whole
from truediv.run_check import BROKEN

if TYPE_CHECKING:
    from truediv.quality_store import EntryRead

BASE, RETURN = "base", "return"
Slot = tuple[int, int]
ReturnStacks = dict[str, tuple[int, tuple[Slot, ...]]]
COUNT_KEY = "stack_unverified"


@dataclass(frozen=True)
class Unverified:
    item_id: str | None
    lot: Stack | None
    count: int
    damaged: bool = False


def save_return(db, read_id: int, stacks: ReturnStacks | None, *, estimated: bool = False) -> None:
    if stacks is not None:
        db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (f"{evidence.RETURN}{read_id}", json.dumps(stacks)))
        if estimated:
            db.execute("INSERT OR REPLACE INTO settings VALUES (?, '1')", (f"{evidence.RETURN}{read_id}{evidence.ESTIMATED_RETURN}",))


def estimated_return(db, read_id: int) -> bool:
    """The reconstructed return can use an estimated grid even if the passive reading was validated."""
    return db.execute("SELECT 1 FROM settings WHERE key = ?", (f"{evidence.RETURN}{read_id}{evidence.ESTIMATED_RETURN}",)).fetchone() is not None


def _slot(value) -> Slot:
    r, c = value
    if type(r) is not int or type(c) is not int or not (0 <= r < 5 and 0 <= c < 12):
        raise ValueError
    return r, c


def read_return(db, read_id: int) -> ReturnStacks | None:
    row = db.execute("SELECT value FROM settings WHERE key = ?", (f"{evidence.RETURN}{read_id}",)).fetchone()
    if row is None:
        return None
    try:
        stacks = {}
        for key, (count, slots) in json.loads(row[0]).items():
            if type(count) is not int or count < 0 or not isinstance(slots, list):
                return None
            stacks[key] = count, tuple(_slot(slot) for slot in slots)
        return stacks
    except (AttributeError, TypeError, ValueError):
        return None


@dataclass(frozen=True)
class Review:
    base_read_id: int | None
    # Index zero is the primary. Following indices match the extras in review_cells in order.
    sides: tuple[tuple[str, int | None], ...] = ()
    quote: Stack | None = None  # Saved even for zero gain, so a base change uses the same quote.
    lot: Stack | None = None   # Exactly what this group currently contributes to the run.
    legacy_labels: tuple[int, ...] = ()
    damaged: bool = False

    def side(self, index: int) -> str | None:
        if index < len(self.sides):
            side, read_id = self.sides[index]
            if side == RETURN or read_id is not None and read_id == self.base_read_id:
                return side
        return None

    def visible(self, index: int) -> bool:
        return not self.sides or self.side(index) is not None


def address(cell_id: int) -> tuple[int, int]:
    if cell_id >= 0:
        return cell_id, 0
    parent, extra = evidence.extra_index(cell_id)
    return parent, extra + 1


def side_record(side: str, base_read_id: int | None) -> tuple[str, int | None]:
    return side, base_read_id if side == BASE else None


def _lot(raw) -> Stack | None:
    if raw is None:
        return None
    if not whole(raw):
        raise ValueError
    return stack_from_json(raw)


def decode(raw) -> Review:
    try:
        data = json.loads(raw)
        base = data["base_read_id"]
        sides = tuple((side, read) for side, read in data["sides"])
        labels = tuple(data.get("legacy_labels", ()))
        if (base is not None and (type(base) is not int or base <= 0)
                or any(side not in (BASE, RETURN) or (side == RETURN and read is not None)
                       or (side == BASE and (type(read) is not int or read <= 0)) for side, read in sides)
                or any(type(index) is not int or index < 0 for index in labels)):
            raise ValueError
        return Review(base, sides, _lot(data.get("quote")), _lot(data.get("lot")), labels)
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return Review(None, damaged=True)


def read(db, parent_id: int) -> Review | None:
    row = db.execute("SELECT value FROM settings WHERE key = ?", (f"{evidence.STACK}{parent_id}",)).fetchone()
    return decode(row[0]) if row is not None else None


def save(db, parent_id: int, review: Review) -> None:
    if not review.sides and not review.legacy_labels:
        db.execute("DELETE FROM settings WHERE key = ?", (f"{evidence.STACK}{parent_id}",))
        return
    raw = {"base_read_id": review.base_read_id, "sides": review.sides,
           "quote": stack_json(review.quote) if review.quote is not None else None,
           "lot": stack_json(review.lot) if review.lot is not None else None}
    if review.legacy_labels:
        raw["legacy_labels"] = review.legacy_labels
    db.execute("""INSERT INTO settings VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value""",
               (f"{evidence.STACK}{parent_id}", json.dumps(raw)))


def delta(quote: Stack, rows: list[dict], base: tuple[int, tuple[Slot, ...]], back: tuple[int, tuple[Slot, ...]]) -> Stack | None:
    """Use a label only for its own reading and position. Missing evidence does not establish a gain."""
    totals = {BASE: base[0], RETURN: back[0]}
    pending = {BASE: set(base[1]), RETURN: set(back[1])}
    for row in rows:
        side = row["stack_side"]
        slot = row["row"], row["col"]
        if slot not in pending[side] or type(row["label_quantity"]) is not int or row["label_quantity"] < 1:
            raise ValueError("Invalid stack review evidence")
        pending[side].remove(slot)
        totals[side] += row["label_quantity"]
    gain = totals[RETURN] - totals[BASE]
    if any(pending.values()):
        raise ValueError("Missing stack review evidence")
    return resized(quote, gain) if gain > 0 else None


def legacy_credit(credit: Stack, in_run: Stack | None) -> Stack:
    """Recover provenance for labels from before the full lot was saved."""
    if in_run is None or credit.lots:
        return credit
    left, lots = credit.quantity, []
    for lot in reversed(in_run.lots):
        if isclose(lot.unit or 0.0, credit.value_divine_unit, rel_tol=1e-12):
            used = min(left, lot.quantity)
            lots.append(replace(lot, quantity=used))
            left -= used
            if not left:
                return replace(credit, lots=tuple(reversed(lots)))
    return credit


def cell_label_stack(cell: dict) -> Stack:
    """Stack saved with the Waystone label. Old labels stored only the unit value."""
    if cell["label_stack"] is not None:
        try:
            return stack_from_json(json.loads(cell["label_stack"]))
        except BROKEN:
            return Stack(cell["label_quantity"], 0.0)
    return Stack(cell["label_quantity"], usable_unit(cell["label_unit"]) or 0.0)


class StackCorrections:
    """Stack evidence corrections used inside a QualityStore write transaction."""

    def stack_change(self, cell: dict, label: Stack | None, in_run: Inventory) -> tuple[Inventory, Inventory]:
        """After the cell write, replace this entry's saved review lot in the same transaction."""
        parent, index = address(cell["id"])
        saved = read(self.db, parent)
        run = cell["started_at"], cell["seed"]
        entry = next((e for e in self.entries(run) if e.entry == cell["entry"]), None)
        if saved is not None and saved.damaged:
            raise ValueError(message_text("engine.quality.invalid_data"))
        if saved is not None and saved.sides:
            key = cell["suggested_id"]
            review = saved if label is None else replace(saved, quote=resized(label, 1))
            fresh, unverified = self._stack_delta(parent, key, entry, review)
            review = replace(review, legacy_labels=unverified)
            old = saved.lot
        else:
            # Upgraded rows have no side evidence. Keep the label's value visible with a confidence warning.
            key = cell["item_id"]
            base = entry.active_base if entry is not None else None
            review = saved or Review(base)
            marks = set(review.legacy_labels)
            old, fresh = review.lot, review.lot
            if label is None:
                marks.discard(index)
                if index == 0:
                    old = old or legacy_credit(cell_label_stack(cell), in_run.get(key))
                    fresh = None
            else:
                marks.add(index)
                if index == 0:
                    fresh = label
            review = replace(review, legacy_labels=tuple(sorted(marks)))
        save(self.db, parent, replace(review, lot=fresh))
        return ({key: old} if old is not None else {}, {key: fresh} if fresh is not None else {})

    def _stack_delta(self, parent, key, entry, review):
        primary = self.cell(parent)
        group = next(iter(evidence.groups(self.db, parent_id=parent)), None)
        rows = ([primary] if primary is not None else []) + (self._extra_cells(group, review) if group is not None else [])
        if not rows or any(row["status"] != CellStatus.LABELED for row in rows) or review.base_read_id is None:
            return None, ()
        unverified = tuple(address(row["id"])[1] for row in rows)
        if entry is None or entry.active_base != review.base_read_id or review.quote is None:
            return None, unverified
        returned = read_return(self.db, entry.read_id)
        read = self.read_inventory(review.base_read_id)
        if returned is None or read is None:
            return None, unverified
        stack = read[1].get(key)
        slots = evidence.slots(self.db, review.base_read_id).get(key, ())
        if key in self.pending_quantities(review.base_read_id) and not slots:
            return None, unverified
        base = stack.quantity if stack is not None else 0, tuple(map(tuple, slots))
        try:
            return delta(review.quote, rows, base, returned.get(key, (0, ()))), ()
        except ValueError:
            return None, unverified

    def _stack_parents(self, run, entry):
        return self.db.execute("""
            SELECT c.id, c.row, c.col, c.status, c.suggested_id, c.item_id, c.label_quantity,
                   c.label_unit, c.label_stack, manual.key IS NOT NULL, saved.value
            FROM unknown_cells AS c
            LEFT JOIN settings AS manual ON manual.key = ? || c.id AND manual.value = '1'
            LEFT JOIN settings AS saved ON saved.key = ? || c.id
            WHERE c.run_started_at = ? AND c.run_seed = ? AND c.entry = ?
                AND c.suggested_id IS NOT NULL AND c.consumption_review IS NULL
        """, (evidence.MANUAL, evidence.STACK, *run, entry)).fetchall()

    @staticmethod
    def _manual_review(entry: "EntryRead", key: str, status: str, manual: bool, saved: Review) -> bool:
        # A key in the original loot could only get a legacy stack review from a manual baseline.
        return manual or (status == CellStatus.LABELED and not saved.sides and key in entry.loot)

    def replaceable_reviews(self, run: tuple[str, int], entry: "EntryRead", read_id: int) -> set[str]:
        """Keys that can use the new baseline instead of being blocked by legacy review rows."""
        changing = entry.active_base != read_id
        replaceable = set()
        for _, _, _, status, key, _, _, _, _, manual, raw in self._stack_parents(run, entry.entry):
            saved = decode(raw) if raw is not None else Review(None)
            if saved.sides or (changing and self._manual_review(entry, key, status, manual, saved)):
                replaceable.add(key)
        return replaceable

    def rebase_stack_reviews(self, run: tuple[str, int], entry: "EntryRead", read_id: int | None, reviews, loot: Inventory
                             ) -> tuple[Inventory, Inventory, int]:
        """Change the group's active base and account for every withdrawn or recomputed lot."""
        target = replace(entry, manual_read_id=read_id)
        changing = entry.active_base != target.active_base or read_id is None
        candidates = {}
        for cell in reviews:
            candidates.setdefault(cell.pending_item_id, []).append(cell)
        withdrawn, credited, added = {}, {}, 0
        for parent, r, c, status, key, item, quantity, unit, label_stack, manual, raw in self._stack_parents(run, entry.entry):
            saved = decode(raw) if raw is not None else Review(None)
            if saved.damaged:
                raise ValueError(message_text("engine.quality.invalid_data"))
            credit = saved.lot
            labeled = status == CellStatus.LABELED
            if not saved.sides and labeled and credit is None:
                stack = cell_label_stack({"label_quantity": quantity, "label_unit": unit, "label_stack": label_stack})
                credit = legacy_credit(stack, loot.get(item))
            if changing and self._manual_review(entry, key, status, manual, saved):
                self.db.execute("DELETE FROM unknown_cells WHERE id = ?", (parent,))
                self.db.execute("DELETE FROM settings WHERE key IN (?, ?, ?)", tuple(
                    f"{prefix}{parent}" for prefix in (evidence.MANUAL, evidence.CELLS, evidence.STACK)))
                if credit is not None:
                    withdrawn = merge(withdrawn, {(item or key): credit})
                continue
            group = candidates.pop(key, ())
            retired = evidence.retire_manual(self.db, parent) if changing else set()
            if saved.sides:
                review, fresh_cells = self._rebase_count_group(parent, (r, c), saved, target.active_base, group)
                added += fresh_cells
                fresh, unverified = self._stack_delta(parent, key, target, review)
                save(self.db, parent, replace(review, lot=fresh, legacy_labels=unverified))
                if credit != fresh:
                    if credit is not None:
                        withdrawn = merge(withdrawn, {key: credit})
                    if fresh is not None:
                        credited = merge(credited, {key: fresh})
            else:
                if group:
                    slot = (r, c) if r >= 0 else (group[0].row, group[0].col)
                    added += evidence.add_cells(self.db, parent, [(g.row, g.col, "") for g in group
                                                                       if g.row >= 0 and (g.row, g.col) != slot], manual=True)
                if changing:
                    marks = set(saved.legacy_labels) - retired
                    if labeled:
                        marks.add(0)
                    save(self.db, parent, replace(saved, lot=credit, legacy_labels=tuple(sorted(marks))))
        for key, group in candidates.items():
            self.add_unknowns(read_id, run, entry.entry, [(cell.row, cell.col, 0, "") for cell in group], commit=False,
                              suggestions=[(key, cell.name) for cell in group], confidence_only=frozenset(range(1, len(group))),
                              manual=True, stack_sides=[cell.stack_side for cell in group], base_read_id=read_id)
            added += len(group)
        return withdrawn, credited, added

    def _rebase_count_group(self, parent, primary_slot, saved, base, candidates):
        row = next(iter(evidence.groups(self.db, parent_id=parent)), None)
        extras = evidence.cells(row[-1]) if row is not None else []
        review = replace(saved, base_read_id=base)
        positions = [primary_slot, *((cell.row, cell.col) for cell in extras)]
        active = {(review.side(i), *slot) for i, slot in enumerate(positions)
                  if i == 0 or extras[i - 1].status != "retired"}
        sides, added = list(review.sides), 0
        for cell in candidates:
            position = cell.row, cell.col
            if cell.stack_side is None or (cell.stack_side, *position) in active:
                continue
            index = next((i for i, extra in enumerate(extras) if extra.status == "retired"
                          and positions[i + 1] == position and sides[i + 1][0] == cell.stack_side), len(extras))
            extra = evidence.Cell(*position, "", manual=True)
            side = side_record(cell.stack_side, base)
            if index == len(extras):
                extras.append(extra)
                sides.append(side)
                positions.append(position)
            else:
                extras[index], sides[index + 1], positions[index + 1] = extra, side, position
            added += 1
        if added:
            evidence.write_cells(self.db, parent, extras)
        review = replace(review, sides=tuple(sides))
        save(self.db, parent, review)
        return review, added
