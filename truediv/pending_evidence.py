"""Reading slots and extra review cells stored in settings."""

from dataclasses import dataclass, replace
from enum import StrEnum
import json
import sqlite3

SLOTS = "review_slots:"
CELLS = "review_cells:"
MANUAL = "review_manual:"
RETURN = "review_return:"
ESTIMATED_RETURN = ":estimated"
STACK = "review_stack:"
_GROUP = 64  # The original format left index 63 unused.
_EXTENDED = 256  # A group can hold cells from the return and two possible baselines.


class CellStatus(StrEnum):
    PENDING = "pending"  # Waiting for the player.
    LABELED = "labeled"  # The player confirmed the cell's item or quantity.
    DISMISSED = "dismissed"  # The player excluded the cell from the calculation.


def extra_id(parent_id: int, index: int) -> int:
    if index < _GROUP - 1:
        return -(parent_id * _GROUP + index)
    return -((parent_id * _EXTENDED + index) * _GROUP + _GROUP - 1)


def extra_index(cell_id: int) -> tuple[int, int]:
    parent_id, index = divmod(-cell_id, _GROUP)
    return divmod(parent_id, _EXTENDED) if index == _GROUP - 1 else (parent_id, index)


@dataclass(frozen=True)
class Cell:
    row: int
    col: int
    image: str
    status: str = "pending"
    quantity: int | None = None
    manual: bool | None = None  # None denotes evidence written before its baseline was tracked.


def slots(db, read_id):
    row = db.execute("SELECT value FROM settings WHERE key = ?", (f"{SLOTS}{read_id}",)).fetchone()
    if row is None:
        return {}
    try:
        value = json.loads(row[0])
        if not isinstance(value, dict) or any(not isinstance(positions, list) or any(
                not isinstance(pos, list) or len(pos) != 2 or not all(type(n) is int for n in pos)
                or not (0 <= pos[0] < 5 and 0 <= pos[1] < 12) for pos in positions)
                for positions in value.values()):
            raise ValueError
        return value
    except (ValueError, TypeError) as error:
        raise sqlite3.DataError("posições de revisão ilegíveis") from error


def save_slots(db, read_id, positions):
    if positions:
        db.execute("INSERT INTO settings VALUES (?, ?)", (f"{SLOTS}{read_id}", json.dumps(positions)))


def cells(raw):
    try:
        group = [Cell(*cell) for cell in json.loads(raw)]
        if len(group) >= _EXTENDED or any(not isinstance(c.image, str) or c.status not in ("pending", "labeled", "dismissed", "retired")
                                      or (c.status == "labeled" and (type(c.quantity) is not int or c.quantity <= 0))
                                      for c in group):
            raise ValueError
        return group
    except (ValueError, TypeError):
        return [Cell(-1, -1, "")]  # Unreadable evidence stays pending.


def encoded(group):
    return json.dumps([(c.row, c.col, c.image, c.status, c.quantity, c.manual) for c in group], ensure_ascii=False)


def write_cells(db, parent_id, group):
    db.execute("""INSERT INTO settings VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value""",
               (f"{CELLS}{parent_id}", encoded(group)))


def add_cells(db, parent_id, extra, *, manual=False):
    if not extra:
        return 0
    key = f"{CELLS}{parent_id}"
    row = db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    group = cells(row[0]) if row else []
    known = {(c.row, c.col): i for i, c in enumerate(group)}
    added = 0
    for r, c, image in extra:
        index = known.get((r, c))
        if index is None:
            known[(r, c)] = len(group)
            group.append(Cell(r, c, image, manual=manual))
            added += 1
        elif group[index].status == "retired":
            group[index] = replace(group[index], status="pending", quantity=None, manual=manual)
            added += 1
    if added:
        write_cells(db, parent_id, group)
    return added


def retire_manual(db, parent_id):
    key = f"{CELLS}{parent_id}"
    row = db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    if row is None:
        return set()
    group = cells(row[0])
    updates = [replace(cell, status="retired") if cell.manual is True else cell for cell in group]
    # Keep the indices of surviving corrections stable for outstanding Undo commands.
    if updates != group:
        db.execute("UPDATE settings SET value = ? WHERE key = ?", (encoded(updates), key))
    return {index for index, cell in enumerate(updates, start=1) if cell.status == "retired"}


def groups(db, run=None, parent_id=None):
    where, values = "", ()
    if run is not None:
        where, values = "AND c.run_started_at = ? AND c.run_seed = ?", run
    elif parent_id is not None:
        where, values = "AND c.id = ?", (parent_id,)
    return db.execute(f"""
        SELECT c.id, c.read_id, c.run_started_at, c.run_seed, c.entry, c.suggested_id, c.suggested_name, s.value
        FROM unknown_cells AS c JOIN settings AS s ON s.key = ? || c.id
        WHERE s.key GLOB ? {where} ORDER BY c.id
    """, (CELLS, CELLS + "*", *values)).fetchall()


def values_of(db, parent_ids, read_ids):
    parents = json.dumps(parent_ids)
    return db.execute("""SELECT key, value FROM settings WHERE key IN (
        SELECT ? || value FROM json_each(?) UNION ALL SELECT ? || value FROM json_each(?)
        UNION ALL SELECT ? || value FROM json_each(?) UNION ALL SELECT ? || value || ? FROM json_each(?)) ORDER BY key""",
                      (CELLS, parents, STACK, parents, RETURN, json.dumps(read_ids),
                       RETURN, ESTIMATED_RETURN, json.dumps(read_ids))).fetchall()


def as_dict(parent, index, cell):
    parent_id, _, started_at, seed, entry, item_id, name, _ = parent
    return {"id": extra_id(parent_id, index), "entry": entry, "started_at": started_at, "seed": seed,
            "row": cell.row, "col": cell.col, "quantity": 0, "image": cell.image, "status": cell.status,
            "item_id": item_id, "suggested_id": item_id, "suggested_name": name, "label_quantity": cell.quantity,
            "label_unit": 0.0, "label_stack": None, "waystone": False, "consumption_review": None, "confidence_only": True}


def find(db, cell_id):
    parent_id, index = extra_index(cell_id)
    row = next(iter(groups(db, parent_id=parent_id)), None)
    if row is None:
        return None
    group = cells(row[-1])
    return (row, index, group) if index < len(group) and group[index].status != "retired" else None


def replacement(found, was, status, quantity=None):
    if found is None:
        return None
    row, index, group = found
    if group[index].status != was:
        return None
    group[index] = replace(group[index], status=status, quantity=quantity)
    return encoded(group), f"{CELLS}{row[0]}", row[-1]


def delete_orphans(db):
    for prefix, table in ((SLOTS, "inventory_reads"), (RETURN, "inventory_reads"),
                          (CELLS, "unknown_cells"), (MANUAL, "unknown_cells"), (STACK, "unknown_cells")):
        db.execute(f"""DELETE FROM settings WHERE key GLOB ? AND NOT EXISTS
            (SELECT 1 FROM {table} WHERE id = CAST(substr(settings.key, ?) AS INTEGER))""",
                   (prefix + "*", len(prefix) + 1))
