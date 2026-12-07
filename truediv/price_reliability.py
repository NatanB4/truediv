"""Confirm the source and Divine unit price of a currently effective uncertain quote."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
import sqlite3
from typing import TYPE_CHECKING

from truediv.contracts import UNIDENTIFIED_UNIQUE_KEY
from truediv.db_schema import version
from truediv.messages import say
from truediv.quotes import Lot, QuoteKey, Stack, price_reason, quote_key
from truediv.run_check import sound_unit

if TYPE_CHECKING:
    from truediv.store import RunStore


Scope = tuple[str, str]
Market = Callable[[Scope], Lot | None]
COMMANDS = {"price_confirm", "price_unconfirm"}
READ_COMMANDS = {"price_confirmation_status"}


def reply_fields(message: dict) -> dict:
    request = message.get("price_request_id")
    return {"price_request_id": request} if isinstance(request, str) and len(request) == 36 else {}


def _stored_key(source: str, unit: str) -> QuoteKey | None:
    try:
        amount = float(unit)
    except (TypeError, ValueError):
        return None
    return (source, amount) if isinstance(source, str) and source and sound_unit(amount) else None


@dataclass(frozen=True)
class Confirmation:
    key: QuoteKey
    observed: QuoteKey | None


def _closed_confirmations(db: sqlite3.Connection) -> Iterator[tuple[Scope, Confirmation]]:
    for league, item, unit, source, observed_source, observed_unit in db.execute("""
            SELECT league, item_id, unit, quote_source, observed_source, observed_unit
            FROM price_confirmations WHERE observation_open=0"""):
        key = _stored_key(source, unit)
        observed = _stored_key(observed_source, observed_unit)
        missing = observed_source is None and observed_unit is None
        if key is not None and (missing or observed == key):
            yield (league, item), Confirmation(key, observed)


def _write_observation(db: sqlite3.Connection, scope: Scope, key: QuoteKey,
                       current: QuoteKey | None, *, opened: bool) -> None:
    source, unit = (current[0], str(float(current[1]))) if current is not None else (None, None)
    db.execute("""UPDATE price_confirmations SET observed_source=?, observed_unit=?, observation_open=?
        WHERE league=? AND item_id=? AND unit=? AND quote_source=?""",
               (source, unit, int(opened), *scope, str(key[1]), key[0]))


def revalidate_restored(db: sqlite3.Connection, market: Market | None = None) -> None:
    """Refresh eligible confirmations in the staged restore before it replaces the live database."""
    if version(db) < 17:  # Earlier schemas cannot authorize a confirmation on startup.
        return
    for scope, row in _closed_confirmations(db):
        current = quote_key(market(scope)) if market is not None else None
        if current != row.observed:
            _write_observation(db, scope, row.key, current, opened=False)


class PriceReliability:
    def __init__(self, store: RunStore, market: Market) -> None:
        self.store, self.market = store, market
        self.revision = 0
        self._rows = dict(_closed_confirmations(store.db))
        self._pending: dict[Scope, QuoteKey | None] = {}
        if self._rows:
            # Arm the checkpoint before relying on a confirmation. After an interruption SQLite cannot tell
            # whether an observation failed to commit, so open checkpoints cannot restore trust.
            with self.store.transaction():
                self._checkpoint(1)

    def _checkpoint(self, opened: int) -> None:
        self.store.db.executemany("""UPDATE price_confirmations SET observation_open=?
            WHERE league=? AND item_id=? AND unit=? AND quote_source=?""",
                                  ((opened, *scope, str(row.key[1]), row.key[0]) for scope, row in self._rows.items()))

    def _saved(self, scope: Scope) -> Confirmation | None:
        row = self._rows.get(scope)
        if row is None or scope not in self._pending:
            return row
        observed = self._pending[scope]
        return replace(row, observed=observed) if observed is None or observed == row.key else None

    def confirmed(self, league: str | None, item: str) -> QuoteKey | None:
        row = self._saved((league, item)) if league is not None else None
        return row.observed if row is not None else None

    def listed(self) -> list[dict]:
        entries = []
        for league, item in sorted(self._rows):
            row = self._saved((league, item))
            if row is not None:
                entries.append({"league": league, "item_id": item, "source": row.key[0], "unit": row.key[1],
                                "active": row.observed is not None})
        return entries

    def actions(self, league: str, item: str, stack: Stack) -> list[dict]:
        if item == UNIDENTIFIED_UNIQUE_KEY or not stack.lots:
            return []
        saved = self._saved((league, item))
        if saved is not None and any(quote_key(lot) == saved.key for lot in stack.lots):
            return [{"league": league, "source": saved.key[0], "unit": saved.key[1], "confirmed": True,
                     "active": saved.observed is not None}]
        if not any(lot.unit is not None and price_reason(lot) for lot in stack.lots):
            return []
        current = self.market((league, item))
        key = quote_key(current)
        if key is None or not price_reason(current) or not any(quote_key(lot) == key and price_reason(lot) for lot in stack.lots):
            return []
        return [{"league": league, "source": key[0], "unit": key[1], "confirmed": False}]

    def observe(self, league: str | None, *, persist: bool = True) -> None:
        for scope, row in self._rows.items():
            current = quote_key(self.market(scope)) if scope[0] == league else None
            self._observe(scope, row, current)
        if persist and self._pending:
            with self.store.transaction():
                self._write_observations()
            self._apply_observations()

    def _observe(self, scope: Scope, row: Confirmation, current: QuoteKey | None) -> None:
        previous = self._pending.get(scope, row.observed)
        # Preserve the first mismatching quote until its lapse can commit, even if the market reverts.
        if current == previous or (previous is not None and previous != row.key):
            return
        if current == row.observed:
            self._pending.pop(scope, None)
        else:
            self._pending[scope] = current
        self.revision += 1

    def _write_observations(self) -> None:
        for scope, current in self._pending.items():
            key = self._rows[scope].key
            _write_observation(self.store.db, scope, key, current, opened=current is None or current == key)

    def _apply_observations(self) -> None:
        for scope, current in self._pending.items():
            row = self._rows[scope]
            if current is None or current == row.key:
                self._rows[scope] = replace(row, observed=current)
            else:
                del self._rows[scope]
        self._pending.clear()

    def close(self) -> None:
        if self._rows:
            with self.store.transaction():
                self._write_observations()
                self._checkpoint(0)

    def _confirm(self, scope: Scope, key: QuoteKey) -> bool:
        # Match the item's current uncertain quote (league, source and value), regardless of visible maps.
        current = self.market(scope)
        if scope[1] == UNIDENTIFIED_UNIQUE_KEY or current is None or quote_key(current) != key or not price_reason(current):
            return False
        if self.confirmed(*scope) == key:
            return True
        source, unit = key
        stored_unit = str(float(unit))
        with self.store.transaction():
            self.store.db.execute("DELETE FROM price_confirmations WHERE league=? AND item_id=?", scope)
            self.store.db.execute("""INSERT INTO price_confirmations
                (league, item_id, unit, feed_unit, quote_source, observed_source, observed_unit, observation_open)
                VALUES (?, ?, ?, ?, ?, ?, ?, 1)""", (*scope, stored_unit, stored_unit, source, source, stored_unit))
        self._rows[scope] = Confirmation(key, key)
        self._pending.pop(scope, None)
        self.revision += 1
        return True

    def _unconfirm(self, scope: Scope, key: QuoteKey) -> None:
        row = self._rows.get(scope)
        if row is not None and row.key == key:
            with self.store.transaction():
                self.store.db.execute("""DELETE FROM price_confirmations
                    WHERE league=? AND item_id=? AND unit=? AND quote_source=?""", (*scope, str(float(key[1])), key[0]))
            del self._rows[scope]
            self._pending.pop(scope, None)
            self.revision += 1

    def handle(self, command: str, message: dict) -> dict:
        league, item, unit, source = (message.get("league"), message.get("item_id"),
                                      message.get("unit"), message.get("source"))
        ok = False
        if (isinstance(league, str) and 0 < len(league) <= 100 and isinstance(item, str) and 0 < len(item) <= 512
                and isinstance(source, str) and 0 < len(source) <= 32 and sound_unit(unit)
                and "started_at" not in message and "seed" not in message):
            scope, key = (league, item), (source, float(unit))
            if command == "price_unconfirm":
                self._unconfirm(scope, key)
                ok = True
            else:
                ok = self._confirm(scope, key)
        fields = reply_fields(message)
        if not ok:
            return {"type": "error", **say("engine.price.confirmation_failed"), **fields}
        return {"type": "price_reliability", **fields}
