"""Unidentified uniques for each map and the name selected by the player (`unique_picks` table, v5).

The reader marks a unique without a reliable name with the key `contracts.UNIDENTIFIED_UNIQUE_KEY` and no value.
Each piece added to a map's loot gets a row here with reader suggestions (`candidates`, which
may all be wrong). When the player chooses a name, the row becomes "named" and stores both stacks
swapped in the loot: the unidentified stack that was removed and the new `unique:<name>` stack, with the quote at the time.
Undo reverses the swap using those same stacks.

The count of unidentified items in loot is authoritative. An old map (or one whose baseline changed manually) may have
pieces without rows, and the player can still choose without suggestions.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from enum import StrEnum
import json

from truediv import db_schema
from truediv.contracts import UNIDENTIFIED_UNIQUE_KEY, UnidentifiedUnique
from truediv.quality_store import QualityStore, RunKey, _legible as legible
from truediv.quotes import Stack, combined, removed, stack_from_json, stack_json

UNIQUE_PREFIX = "unique:"
MAX_CANDIDATES = 4


class PickStatus(StrEnum):
    PENDING = "pending"  # Visible, waiting for the player to supply a name.
    NAMED = "named"  # The player chose a name. Loot now has `unique:<name>` in place of the unidentified item.


def _utc(at: datetime) -> str:
    return at.astimezone(UTC).isoformat()


def _same_piece(a: UnidentifiedUnique, b: UnidentifiedUnique) -> bool:
    return (a.row, a.col, a.width, a.height, a.candidates[:1]) == (b.row, b.col, b.width, b.height, b.candidates[:1])


def new_pieces(after: tuple, base: tuple, gained: int) -> list[UnidentifiedUnique]:
    """The `gained` return pieces that count as loot: first those absent from the baseline (each baseline piece matches
    at most once). If there are too few (player moved inventory items), fill in with other return pieces."""
    left, fresh, kept = list(base), [], []
    for piece in after:
        match = next((i for i, old in enumerate(left) if _same_piece(piece, old)), None)
        if match is None:
            fresh.append(piece)
        else:
            kept.append(left.pop(match))
    return (fresh + kept)[:max(gained, 0)]


def translate(inventory: dict, named: list[tuple[str, Stack, Stack]]) -> dict:
    """Inventory with unidentified pieces replaced with selected names (one per piece, in order)."""
    unknown = inventory.get(UNIDENTIFIED_UNIQUE_KEY)
    if unknown is None or not named:
        return inventory
    result = dict(inventory)
    for item_id, stack, gone in named[:unknown.quantity]:
        left = result.get(UNIDENTIFIED_UNIQUE_KEY)
        if left is None:
            break
        rest = removed(left, gone)
        if rest is None:
            del result[UNIDENTIFIED_UNIQUE_KEY]
        else:
            result[UNIDENTIFIED_UNIQUE_KEY] = rest
        result[item_id] = combined(result[item_id], stack) if item_id in result else stack
    return result


class UniquePicks:
    """`unique_picks` rows in the same SQLite database as runs. Loot swaps and the row are written in the same
    transaction (`QualityStore._correct`), so both are saved or neither is saved."""

    def __init__(self, quality: QualityStore) -> None:
        self.quality = quality
        self.db = quality.db
        db_schema.ensure_unique_pick_tables(self.db)  # Database opened without RunStore (demo, tests).
        self._pending: dict[RunKey, list[dict]] | None = None
        self._seen = -1

    @property
    def version(self) -> int:
        return self.quality.version

    def add_pieces(self, run: RunKey, entry: int | None, pieces: list[UnidentifiedUnique], *, commit: bool = True) -> None:
        for piece in pieces:
            self.db.execute(
                """INSERT INTO unique_picks (run_started_at, run_seed, entry, row, col, width, height, candidates_json,
                                             confidence) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (*run, entry, piece.row, piece.col, piece.width, piece.height,
                 json.dumps(list(piece.candidates[:MAX_CANDIDATES]), ensure_ascii=False), piece.confidence))
        if commit:
            self.db.commit()
        if pieces:
            self.quality._changed()

    def get(self, pick_id: object) -> dict | None:
        if not isinstance(pick_id, int) or isinstance(pick_id, bool):
            return None
        rows = self.db.execute(
            """SELECT id, run_started_at, run_seed, entry, row, col, width, height, candidates_json, confidence, status,
                      item_id, stack_json, removed_json FROM unique_picks WHERE id = ?""", (pick_id,)).fetchall()
        return next(iter(legible(rows, _record)), None)

    def pending(self, run: RunKey) -> list[dict]:
        """Visible pieces for a map in the order added (cache rebuilds on every change)."""
        if self._pending is None or self._seen != self.version:
            rows = self.db.execute(
                """SELECT id, run_started_at, run_seed, entry, row, col, width, height, candidates_json, confidence, status,
                          item_id, stack_json, removed_json FROM unique_picks WHERE status = ? ORDER BY id""",
                (PickStatus.PENDING.value,)).fetchall()
            found: dict[RunKey, list[dict]] = {}
            for row in rows:
                record = _record(row)
                found.setdefault((record["started_at"], record["seed"]), []).append(record)
            self._pending, self._seen = found, self.version
        return self._pending.get(run, [])

    def named(self, run: RunKey, entry: int | None = None) -> list[tuple[str, Stack, Stack]]:
        """Swaps already made for a map (requested entry first, then swaps without an entry): (key, added, removed)."""
        rows = self.db.execute(
            """SELECT entry, item_id, stack_json, removed_json FROM unique_picks
               WHERE run_started_at = ? AND run_seed = ? AND status = ? ORDER BY id""",
            (*run, PickStatus.NAMED.value)).fetchall()
        rows = [r for r in rows if r[0] == entry] + [r for r in rows if r[0] is None and entry is not None]
        return legible(rows, lambda r: (r[1], stack_from_json(json.loads(r[2])), stack_from_json(json.loads(r[3]))))

    def name(self, pick_id: int, at: datetime, item_id: str, stack: Stack, gone: Stack,
             write_run: Callable[[], object]) -> None:
        """Pending piece → named, together with the map's updated loot."""
        self.quality._correct(
            """UPDATE unique_picks SET status = ?, item_id = ?, stack_json = ?, removed_json = ?, changed_at = ?
               WHERE id = ? AND status = ?""",
            (PickStatus.NAMED.value, item_id, json.dumps(stack_json(stack)), json.dumps(stack_json(gone)), _utc(at),
             pick_id, PickStatus.PENDING.value), write_run)

    def name_new(self, run: RunKey, at: datetime, item_id: str, stack: Stack, gone: Stack,
                 write_run: Callable[[], object]) -> int:
        """Piece without a row (old map or changed baseline). Create the row with its name in the swap's transaction."""
        return self.quality._correct(
            """INSERT INTO unique_picks (run_started_at, run_seed, status, item_id, stack_json, removed_json, changed_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (*run, PickStatus.NAMED.value, item_id, json.dumps(stack_json(stack)), json.dumps(stack_json(gone)),
             _utc(at)), write_run)

    def unname(self, pick_id: int, at: datetime, write_run: Callable[[], object]) -> None:
        """Undo: piece returns to pending with the same suggestions, and the loot swap is reversed."""
        self.quality._correct(
            """UPDATE unique_picks SET status = ?, item_id = NULL, stack_json = NULL, removed_json = NULL, changed_at = ?
               WHERE id = ? AND status = ?""",
            (PickStatus.PENDING.value, _utc(at), pick_id, PickStatus.NAMED.value), write_run)


def _record(row: tuple) -> dict:
    (pick_id, started_at, seed, entry, r, c, w, h, candidates, confidence, status, item_id, new, gone) = row
    return {"id": pick_id, "started_at": started_at, "seed": seed, "entry": entry, "row": r, "col": c, "width": w,
            "height": h, "candidates": json.loads(candidates or "[]"), "confidence": confidence, "status": status,
            "item_id": item_id, "stack": stack_from_json(json.loads(new)) if new else None,
            "removed": stack_from_json(json.loads(gone)) if gone else None}
