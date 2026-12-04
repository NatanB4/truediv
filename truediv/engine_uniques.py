"""The part of `Engine` for unidentified uniques. Stores pieces from each map return, shows them on the dashboard,
and replaces `unique_unidentified` with the player-selected `unique:<name>` key, with undo.

The name is valid only if it is in the unique catalog (`UniqueReader.label_item`). Free text is rejected. The price
uses the active quote when the choice is made, with provenance (`Pricing.reprice)), and does not change afterward.
"""

from datetime import datetime
import sqlite3

from truediv.messages import message_text, say
from truediv import base_choice
from truediv.contracts import UNIDENTIFIED_UNIQUE_KEY
from truediv.engine_guard import message_for, validation_message
from truediv.quality_store import RunKey
from truediv.runs import Inventory, Spot, Stack, counted
from truediv.quotes import resized
from truediv.unique_picks import UNIQUE_PREFIX, PickStatus, new_pieces, translate

UNIQUE_COMMANDS = {"unique_identify", "unique_unidentify"}
KEPT_READS = 8  # Pieces from recent readings, for comparing the return with the baseline.


def unique_spots(pieces) -> tuple[Spot, ...]:
    """Uniques with or without names, from positioned pieces (`return_view.Piece`). RunTracker matches the same
    piece between baseline and return by outline even if the reader gave it a different key (loot_diff.held)."""
    return tuple(Spot(piece.cells, piece.key) for piece in pieces
                 if piece.key == UNIDENTIFIED_UNIQUE_KEY or (piece.key or "").startswith(UNIQUE_PREFIX))


class UniquesMixin:
    """Uses `picks` (UniquePicks), `quality`, `tracker`, `store`, `community`, `payloads`, and `unique_reader`."""

    # Reading.
    def _keep_unidentified(self, read_id: int, pieces: tuple) -> None:
        """Unidentified pieces from the reading just saved (populated in engine_reading.py)."""
        kept = self.__dict__.setdefault("_unidentified_reads", {})
        kept[read_id] = tuple(pieces)
        while len(kept) > KEPT_READS:
            kept.pop(next(iter(kept)))

    def _add_unidentified(self, read_id: int, back) -> None:
        """Map return with an unidentified unique in the loot: one row per new piece, in the open transaction."""
        kept = self.__dict__.get("_unidentified_reads", {})
        pieces = self._new_unidentified(kept.get(read_id, ()), kept.get(back.base_ref, ()), back)
        self.picks.add_pieces((back.run.started_at.isoformat(), back.run.seed), back.entry, pieces, commit=False)

    @staticmethod
    def _new_unidentified(after: tuple, base: tuple, back) -> list:
        """Unidentified pieces from the return that are loot (none if there are no uniques to confirm)."""
        stack = back.loot.get(UNIDENTIFIED_UNIQUE_KEY)
        return new_pieces(after, base, stack.quantity) if stack is not None else []

    def _unidentified(self, payload: dict) -> list[dict]:
        """Visible pieces for a map, matching the loot count (pieces without rows have no suggestions)."""
        quantity = next((item["quantity"] for item in payload.get("loot", []) if item["id"] == UNIDENTIFIED_UNIQUE_KEY), 0)
        if not quantity:
            return []
        rows = self.picks.pending((payload["started_at"], payload["seed"]))[:quantity]
        shown = [{"id": row["id"], "candidates": row["candidates"], "confidence": row["confidence"],
                  "row": row["row"], "col": row["col"]} for row in rows]
        return shown + [{"id": None, "candidates": [], "confidence": None, "row": None, "col": None}
                        for _ in range(quantity - len(shown))]

    def _through_names(self, key: RunKey, entry: int | None, inventory: Inventory) -> Inventory:
        """Loot for an entry as it appears in the map, with chosen names replacing unidentified ones."""
        picks = getattr(self, "picks", None)
        return translate(inventory, picks.named(key, entry)) if picks is not None else inventory

    # Commands.
    def _unique_command(self, command: str, message: dict) -> None:
        try:
            notice = self._u_identify(message) if command == "unique_identify" else self._u_unidentify(message)
        except ValueError as error:  # Invalid input. The expected message is sent to the player.
            text = validation_message(error, message_text("engine.unique.invalid_data"), self.log)
            self.emit({"type": "error", **text.fields})
            return
        except (sqlite3.Error, OSError) as error:  # The UI never gets a raw error. Details stay in the log.
            self.log(f"Nome do único não gravado: {type(error).__name__}.", show=False)
            text = message_for(error, message_text("engine.unique.save_failed"), command=True)
            self.emit({"type": "error", **text.fields})
            return
        self.emit(notice)
        self.stats.invalidate()  # The map's profit changed.
        self.tracker.version += 1
        self.publish(force=True)

    def _unique_target(self, item_id: object) -> tuple[str, str, float]:
        """(key, name, value) for a catalog unique. Anything else is rejected."""
        reader = getattr(self, "unique_reader", None)
        if reader is None:
            raise ValueError(message_text("engine.unique.catalog_loading"))
        found = reader.label_item(item_id) if isinstance(item_id, str) and item_id.startswith(UNIQUE_PREFIX) else None
        if found is None or item_id == UNIDENTIFIED_UNIQUE_KEY:
            raise ValueError(message_text("engine.unique.choose_item"))
        return item_id, found[0], found[1]

    def _counted_loot(self, key: RunKey) -> Inventory:
        run = next((r for r in self.tracker.runs if (r.started_at.isoformat(), r.seed) == key), None)
        if run is not None:
            return run.counted_loot
        state, found = self.quality.run_state(key), self.store.run_loot(*key)
        if state is None or found is None:
            raise ValueError(message_text("engine.unique.run_missing"))
        return counted(state[0], found[1])

    def _raw_loot(self, key: RunKey) -> Inventory:
        """Saved map loot (including "not a drop" items). Replacement happens here."""
        run = next((r for r in self.tracker.runs if (r.started_at.isoformat(), r.seed) == key), None)
        if run is not None:
            return run.loot
        state = self.quality.run_state(key)
        if state is None:
            raise ValueError(message_text("engine.unique.run_missing"))
        return state[0]

    def _u_identify(self, message: dict) -> dict:
        key = self._run_key(message)
        item_id, name, unit = self._unique_target(message.get("item_id"))
        loot = self._counted_loot(key)
        unknown = loot.get(UNIDENTIFIED_UNIQUE_KEY)
        if unknown is None:
            raise ValueError(message_text("engine.unique.none_to_name"))
        pick_id, pending = message.get("id"), self.picks.pending(key)
        if pick_id is None and len(pending) >= unknown.quantity:
            pick_id = pending[0]["id"]  # Every piece has a row. Use the first visible one.
        if pick_id is not None:
            pick = self.picks.get(pick_id)
            if pick is None or (pick["started_at"], pick["seed"]) != key:
                raise ValueError(message_text("engine.unique.piece_missing"))
            if pick["status"] != PickStatus.PENDING:
                raise ValueError(message_text("engine.unique.already_named"))
        stack = self.community.pricing.reprice({item_id: Stack(1, unit)})[item_id]
        gone = resized(unknown, 1)
        at, made = datetime.now().astimezone(), [pick_id]

        def evidence(write):
            if pick_id is None:  # Piece without a row (old map or replacement baseline). Create the row in the same transaction.
                made[0] = self.picks.name_new(key, at, item_id, stack, gone, write)
            else:
                self.picks.name(pick_id, at, item_id, stack, gone, write)

        self._change_run(
            key, lambda run_loot, missing, stale: (
                base_choice.swap_entry_loot(run_loot, {UNIDENTIFIED_UNIQUE_KEY: gone}, {item_id: stack}), missing, stale),
            evidence)
        pick_id = made[0]
        return {"type": "notice", **say("engine.unique.named", name=name),
                "undo": {"cmd": "unique_unidentify", "id": pick_id, "item_id": UNIDENTIFIED_UNIQUE_KEY}}

    def _u_unidentify(self, message: dict) -> dict:
        pick = self.picks.get(message.get("id"))
        if pick is None or pick["status"] != PickStatus.NAMED:
            raise ValueError(message_text("engine.unique.already_unnamed"))
        key, item_id, stack, gone = (pick["started_at"], pick["seed"]), pick["item_id"], pick["stack"], pick["removed"]
        present = self._raw_loot(key).get(item_id)
        if present is None or present.quantity < stack.quantity:  # The manually replaced baseline already removed the piece from the loot.
            raise ValueError(message_text("engine.unique.base_changed"))
        self._change_run(
            key, lambda run_loot, missing, stale: (
                base_choice.swap_entry_loot(run_loot, {item_id: stack}, {UNIDENTIFIED_UNIQUE_KEY: gone}), missing, stale),
            lambda write: self.picks.unname(pick["id"], datetime.now().astimezone(), write))
        return {"type": "notice", **say("engine.unique.name_removed")}
