"""Engine UI state (`{"type": "state"}`) without a database dependency for capture (A2 from engine QA).

State combines what is in memory (location, current map, capture, message) with database reads
for the UI only (confidence, strategies, session, notices). When another program locked the database, those
reads failed and brought down return capture with them, because it publishes state before capturing. Now:
- A failed database read is contained. The UI gets in-memory values on top of the last complete state (or
  empty-database values if none exists yet), with `db_busy: true` for a lock. Any other database error goes to
  the log with its traceback and to the UI under the correct name (`engine_guard.message_for`).
- After a lock, publishing avoids the database for `DB_RETRY_SECONDS`. The engine does not stall on each
  iteration, and the UI keeps receiving state every `STATE_SECONDS`. A successful write ends the interval.
- The engine connection waits at most `DB_BUSY_MS` for the lock (sqlite3 defaults to 5 s per query).
"""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
import sqlite3
import time
from typing import Callable

from truediv import capture_status as capture_view
from truediv.engine_records import record_fields
from truediv.confidence import Level, combine
from truediv.coverage import RunState, in_seal
from truediv.db_trouble import Trouble, classify
from truediv.engine_late import KnownStrategy
from truediv.log_watcher import is_map
from truediv.map_stock import map_stock
from truediv.payloads import baseline_read_at, display_area, free_cells_state
from truediv.quality_store import CellStatus
from truediv.runs import Inventory, Location, Run, value_of
from truediv.stats import period_stats, session_stats
from truediv.windows_capture import DEFAULT_INVENTORY_KEY

STATE_SECONDS = 1.0
DB_RETRY_SECONDS = 5.0  # Database locked. Wait this long before touching it again.
DB_BUSY_MS = 1000  # Maximum wait for a database lock on each engine query.


def _less_sure(node: object) -> object:
    """Same period, with every firm rate marked "~". Data saved later may include unread cells."""
    if isinstance(node, dict):
        return {key: Level.APPROX.value if key == "rate_level" and value == Level.FIRM else _less_sure(value)
                for key, value in node.items()}
    return [_less_sure(value) for value in node] if isinstance(node, (list, tuple)) else node


def _key(payload: dict) -> tuple:
    return payload["started_at"], payload["seed"]


class ScreenMixin:
    """Uses `tracker`, `payloads`, `costs`, `catalog`, `community`, `prices`, `health`, `emit`, and `log` from `Engine`."""

    mono: Callable[[], float] = staticmethod(time.monotonic)
    _sent_version = -1
    _next_state = 0.0
    _db_quiet_until = 0.0  # When the database can be touched again after a recent lock.
    _next_write = 0.0  # When failed writes are retried (`LoopMixin._retry_writes`).
    _last_state: dict | None = None  # Last complete state (at startup, only the database portion).
    _screen_trouble: Trouble | None = None  # Problem from the last database read for the UI.
    _db_spent = 0.0  # Time the UI and writes have already blocked the loop (engine_proof.py accounts for it).
    _db_timing = False

    def _run(self, run: Run, now: datetime) -> dict:
        return self._with_quality(self._run_payload(run, now))

    def _run_payload(self, run: Run, now: datetime) -> dict:
        live = run is self.tracker.current
        seconds = self.tracker.map_seconds_now(now) if live else run.map_seconds
        return record_fields(self, self.payloads.run(run, seconds, live, self.tracker.waiting))

    @contextmanager
    def _db_time(self) -> Iterator[None]:
        """Block that can wait for the database. The wait counts against return evidence (engine_proof.py)."""
        if self._db_timing:  # Nested blocks count only once.
            yield
            return
        started, self._db_timing = self.mono(), True
        try:
            yield
        finally:
            self._db_spent, self._db_timing = self._db_spent + self.mono() - started, False

    def publish_memory(self) -> None:
        """State without touching the database (before return capture, which cannot wait for it)."""
        self._sent(self._memory_state(datetime.now().astimezone()))

    def publish(self, *, force: bool = False) -> None:
        now = self.mono()
        if not force and self.tracker.version == self._sent_version and now < self._next_state:
            return
        if not self.db_quiet():
            try:
                with self._db_time():
                    state = self._state(datetime.now().astimezone())
            except sqlite3.Error as error:
                self._screen_failed(error)
            else:
                self._screen_read()
                self._last_state = state
                self._sent(state)
                return
        self._sent(self._memory_state(datetime.now().astimezone()))

    def _sent(self, state: dict) -> None:
        # Use the time after the read, so time spent waiting for a lock does not count as elapsed retry time.
        self._sent_version, self._next_state = self.tracker.version, self.mono() + STATE_SECONDS
        if self.db_quiet():
            self._next_state = min(self._next_state, self._db_quiet_until)
        self.emit(state)

    # Database problem.
    def _screen_failed(self, error: sqlite3.Error) -> None:
        self._undo()
        self.db_trouble(error)
        kind, before = classify(error), self._screen_trouble
        self._screen_trouble = kind
        if kind is not Trouble.BUSY:  # A lock is expected. Everything else comes with a traceback and a reason.
            self._engine_guard.report("estado da tela", error)
        elif before is not Trouble.BUSY:
            self.log(f"Estado da tela sem as leituras do banco ({type(error).__name__}: {error}). "
                     f"Tentando de novo a cada {DB_RETRY_SECONDS:.0f} s.", show=False)

    def _screen_read(self) -> None:
        if self._screen_trouble is not None:
            self._screen_trouble = None
            self.log("Banco de volta: o estado da tela voltou a ler o banco.", show=False)

    def db_trouble(self, error: BaseException) -> None:
        """A query or write failed. Retry failed writes after `DB_RETRY_SECONDS`. If the database is locked,
        leave it alone until then, since every query would wait for the lock."""
        self._next_write = self.mono() + DB_RETRY_SECONDS
        self._db_quiet_until = self._next_write if classify(error) is Trouble.BUSY else 0.0

    def db_recovered(self) -> None:
        """A write succeeded, ending the interval."""
        if self._next_write:  # Only after a problem. Routine writes do not reopen any notices.
            self._db_quiet_until = self._next_write = 0.0
            self._engine_guard.settled()

    def db_quiet(self) -> bool:
        return self.mono() < self._db_quiet_until

    def _queued_write_is_locked(self) -> bool:
        # Backoff controls when to try again. Only a write result resolves a known block on queued work.
        return bool(self._db_quiet_until and getattr(self, "_write_failed", False))

    # State.
    def keep_first_state(self) -> None:
        """At startup with the database newly open, get its share of the first state in case it locks first."""
        try:
            self._last_state = self._db_fields(datetime.now().astimezone())
        except sqlite3.Error:
            self._undo()  # First state uses empty-database values.

    def _state(self, now: datetime) -> dict:
        state = {**self._memory_fields(now), **self._db_fields(now), "db_busy": self._queued_write_is_locked()}
        if not (self._strategy is not None and self._strategy.changed):  # There is a pending tablet count write. Keep that count.
            self._strategy = KnownStrategy(self.store)
        return state

    def _db_fields(self, now: datetime) -> dict:
        tracker = self.tracker
        return {
            "profiles": self.costs.profiles(),
            "active_profile": self.costs.active_id(),
            # How many maps the active strategy can still cover using the last complete reading (W5).
            "map_stock": map_stock(self.costs.active_profile(), self.catalog, tracker.last_inventory,
                                   tracker.last_inventory_fresh, tracker.last_inventory_at),
            "stats": self._stats_state(now),
            "session_info": self.session_info(),
            "notices": self._notices_state(),  # Session inbox (truediv/notices.py).
            "current": self._run(tracker.runs[-1], now) if tracker.runs else None,
            "runs": [self._run(run, now) for run in reversed(tracker.runs[-30:])],
            "confidence": self._runs_confidence(tracker.runs),
        }

    def _memory_state(self, now: datetime) -> dict:
        """State without touching the database: in-memory values over the last complete state or empty-database values."""
        with self._known_levels():
            state = {**(self._last_state or self._empty_fields(now)), **self._memory_fields(now), **self._memory_runs(now),
                     "db_busy": self.db_quiet() or self._queued_write_is_locked() or self._screen_trouble is Trouble.BUSY}
            if self.session_id is None:
                state["session_info"] = None
            return state

    @contextmanager
    def _known_levels(self) -> Iterator[None]:
        """Each map's level in rates (run_level.py) without reading the database. Use the last cells read plus any waiting for a write.
        With no complete state, or if anything changed after those cells were read, no map counts as firm."""
        levels, quality = self.tracker.levels, getattr(self, "quality", None)
        if quality is None:
            yield
            return
        before, (known, current) = levels.cells, quality.known_counts()
        cells = dict(known)
        for run in (late.back.run for late in self._late_reads if late.back is not None):
            key, pending = (run.started_at.isoformat(), run.seed), CellStatus.PENDING.value
            found = known.get(key, {})
            cells[key] = {**found, pending: found.get(pending, 0) + self._late_cells(key)}
        last = self._last_state
        levels.cells = lambda: cells
        levels.read = current and last is not None and (last["session_info"] or {}).get("id") == self.session_id
        try:
            yield
        finally:
            levels.cells, levels.read = before, True

    def _empty_fields(self, now: datetime) -> dict:
        """Database-only values as in an empty database, so the first state is complete even while the database is locked."""
        started = self.tracker.session_started
        league = self.league.active_id
        return {"profiles": [], "active_profile": None, "map_stock": None, "confidence": None,
                "notices": {"open": 0, "items": []},
                "session_info": {"id": self.session_id, "name": "", "open_mode": "ask", "open_recent": 0},
                "stats": {"pause_hideout": False, "session": session_stats(self.tracker, now, False),
                          "periods": period_stats([], [], False, now, started), "league": league, "leagues": []}}

    def _memory_fields(self, now: datetime) -> dict:
        tracker = self.tracker
        inventory = tracker.last_inventory
        unpriced = sum(stack.unpriced for stack in inventory.values()) if inventory is not None else 0
        has_value = inventory is not None and (not unpriced or unpriced < sum(stack.quantity for stack in inventory.values()))
        return {
            "type": "state",
            "location": tracker.location.value,
            "area": display_area(tracker.area),
            "price_source": self.community.mode,
            "prices": self.prices.status(),
            **self.payloads.price_reliability_state(),
            "league": self._league_state(),  # Current league, confirmed or unconfirmed (truediv/league.py).
            "session": tracker.session_stats(now),
            "baseline_read_at": baseline_read_at(tracker),
            "capture": self._visible_capture(now),
            "developer_records": bool(getattr(getattr(self, "reading_records", None), "developer", None)),
            "developer_records_refused": getattr(self, "developer_records_refused", False),
            "reading_previews_pending": getattr(self, "reading_previews_pending", 0),
            "reading_records_revision": getattr(getattr(self, "reading_records", None), "revision", 0),
            **dict(zip(("free_cells", "free_cells_at"), free_cells_state(tracker))),
            "session_prompt": self.session_prompt,
            "session_resumed": self.session_resumed,
            "session_loot": self._session_loot(),
            "label_upload": self.label_upload_on,
            "inventory_value": value_of(inventory) if has_value else None,
            "inventory_unpriced": bool(unpriced),
            "exalted_per_divine": self.catalog.snapshot().exalted_per_divine,
            "divine_icon": self.payloads.icon("divine"),
            **self._message.fields,
            "health": self._health_state(),
            "db_pending": len(self.__dict__.get("_unsaved") or ()) + len(self._late_reads),  # Maps and readings waiting to be saved.
        }

    def _visible_capture(self, now: datetime) -> dict | None:
        """Shows the entry's baseline in a map, and the return reading or next baseline in the Hideout."""
        tracker, capture = self.tracker, self.capture_status or {}
        location = tracker.location
        art_reload = capture_view.ITEM_ART_RELOAD if getattr(self, "_item_art_reload", False) else None
        if tracker.awaiting_character and tracker.relog_can_confirm is not None:
            reason = capture_view.RELOG_RETURN if tracker.relog_can_confirm else capture_view.RETURN_UNPROVEN
            pending = capture_view.capture_state("pending", tracker.relog_at, return_pending=True, reason=reason)
            if tracker.has_held_return and tracker.entry_base_at is None:
                pending["missing_base"] = capture_view.BASE_LOST_ON_RESTART if tracker.entry_resumed else capture_view.NO_BASE
            return pending
        entering = location is Location.LOADING and tracker._heading is not None and is_map(tracker._heading[0])
        if tracker._in_map or entering:
            base_at = tracker.entry_base_at if tracker._in_map else tracker.baseline_at
            reason = None
            if base_at is None:
                reason = art_reload or (capture_view.BASE_LOST_ON_RESTART if tracker.entry_resumed else capture_view.NO_BASE)
            elif tracker._in_map and capture.get("reason") == capture_view.RELOG_ABANDONED:
                reason = capture_view.RELOG_ABANDONED
            return capture_view.capture_state("map", tracker.since or now, base_at=base_at,
                                              reason=reason)
        if location is Location.OTHER and is_map(tracker.area or ""):
            return capture_view.capture_state("map", tracker.since or now, reason=art_reload or capture_view.NO_BASE)
        if tracker.pending:
            if tracker.unclassified_transition is not None:
                at, _ = tracker.unclassified_transition
                return capture_view.capture_state("pending", at, return_pending=True,
                                                  reason=capture_view.UNCLASSIFIED_TRANSITION)
            if capture.get("return_pending") or capture.get("reason") in capture_view.TOOLTIP_REASONS:
                if art_reload and capture.get("phase") == "pending" and capture.get("reason") in {None, capture_view.NO_BASE}:
                    return {**capture, "reason": art_reload}
                return capture
            return capture_view.capture_state("pending", tracker.since or now, return_pending=True, reason=art_reload)
        if location is not Location.HIDEOUT:
            return None
        if capture.get("phase") in {"reading", "waiting"}:
            return capture
        if art_reload and not tracker.last_inventory_fresh:
            pending = capture_view.capture_state("pending", tracker.since or now, reason=art_reload)
        elif capture.get("phase") == "failed" and getattr(self, "_capture_run_key", None) and not tracker.last_inventory_fresh:
            pending = capture
        elif capture.get("phase") == "pending" and not capture.get("return_pending"):
            pending = capture
        elif tracker.last_inventory_fresh:
            if capture.get("phase") in {"base", "done"}:
                return capture
            return capture_view.capture_state("base", tracker.last_inventory_at or now,
                                              items=len(tracker.last_inventory or {}), base_at=tracker.last_inventory_at)
        else:
            pending = capture_view.capture_state("pending", tracker.since or now, reason=capture_view.NO_BASE)
        return {**pending, "base_lost": True} if not tracker.last_inventory_fresh and tracker.last_inventory_at else pending

    def _known(self) -> tuple[dict, bool, bool]:
        """Cells per map known in memory, whether the last state belongs to this session, and whether nothing was saved since it
        was read. Without both conditions (a saved cell the UI has not read or state from another session),
        the map data in the database is unknown and nothing is firm."""
        quality, last = getattr(self, "quality", None), self._last_state
        known, current = quality.known_counts() if quality is not None else ({}, True)
        same = last is not None and (last["session_info"] or {}).get("id") == self.session_id
        if last is None:  # With no complete state, only use what this process has saved since the last read.
            return quality.written() if quality is not None else {}, False, False
        return known, same, same and current

    def _memory_runs(self, now: datetime) -> dict:
        """Maps in memory with confidence recomputed without the database. Visible cells are those last read plus cells
        waiting for the database (a map absent from the database has only the latter). Without reliable data (`_known`), the
        database's map data is unknown (unread cell, dismissed notice), so neither maps nor the session are firm."""
        known_cells, same, current = self._known()
        blind = not current
        before = {_key(payload): payload for payload in (self._last_state or {}).get("runs") or []}

        def run(item: Run) -> dict:
            payload = self._run_payload(item, now)
            known = before.get(_key(payload)) or {}
            old = known.get("confidence") or {}
            cells = known_cells.get(_key(payload), {})
            pending = cells.get(CellStatus.PENDING.value, 0) + self._late_cells(_key(payload))
            manual = {_key(payload)} if old.get("manual_base") else set()
            counts = {**cells, CellStatus.PENDING: pending}
            sure = self._confidence(payload, manual, counts)
            if sure["level"] == Level.FIRM:
                firm.add(_key(payload))
            if blind and sure["level"] == Level.FIRM:
                sure = {**sure, "level": Level.APPROX.value}
            return {**payload, "confidence": sure, "unknown_pending": pending, "unidentified": known.get("unidentified", [])}

        tracker = self.tracker
        firm: set[tuple] = set()  # Maps that would be firm with the available information, before marking uncertain ones "~".
        runs = [run(item) for item in reversed(tracker.runs[-30:])]
        return {"current": runs[0] if runs else None, "runs": runs, **self._memory_totals(runs, known_cells, same, blind, firm)}

    def _memory_totals(self, runs: list[dict], known_cells: dict, same: bool, blind: bool, firm: set[tuple]) -> dict:
        """Session badge and period rates without the database. Use the listed maps as shown. For older maps,
        keep the cached badge while its data still matches. If uncertain, change previously firm values to "~"."""
        tracker = self.tracker
        quality = getattr(self, "quality", None)
        kept = self.__dict__.setdefault("_confidence_cache", {}) if same else {}
        version = self._confidence_version() if same else ()
        doubt = blind or any(late.back is not None for late in self._late_reads)
        levels = {(payload["started_at"], payload["seed"]): payload["confidence"] for payload in runs}
        parts = []
        for run in tracker.runs:
            key = (run.started_at.isoformat(), run.seed)
            part, sure = levels.get(key), key in firm
            if part is None:  # Outside the list: as in the last state, or as known in memory.
                old = kept.get(run.number)
                signature = self._confidence_signature(run, version) if same else None
                if old is not None and old[0] == signature:
                    part = old[1]
                else:
                    # The manual baseline is informational on the map badge. combine uses only values, reasons, and level.
                    part = self._confidence(self.payloads.run(run, 0.0, run is tracker.current), set(), known_cells.get(key, {}))
                    if not blind and signature is not None:
                        kept[run.number] = (signature, part)
                if part["level"] == Level.FIRM:
                    sure = True
                    part = {**part, "level": Level.APPROX.value} if blind else part
            waits = run is tracker.current and tracker.waiting
            level = Level.FIRM.value if sure else part["level"]
            # Without reliable data, the waiting map is not included in the badge yet. The database decides when it returns.
            if not (waits and blind) and in_seal(RunState.WAITING if waits else RunState.CONFIRMED, level):
                parts.append(part)
        lost, cells = tracker.unreadable, quality.known_lost(self.session_id) if quality is not None else 0
        found = {"confidence": combine(parts, lost, cells) if parts or lost or cells else None}
        stats = (self._last_state or {}).get("stats")
        if stats and doubt:
            session = session_stats(tracker, datetime.now().astimezone(), stats["pause_hideout"])
            found["stats"] = {**stats, "session": session,
                              "periods": {name: _less_sure(period) for name, period in stats["periods"].items()}}
        return found

    def _health_state(self) -> dict:
        health = self.health.payload()
        health["inventory_key"]["paused"] = self._inventory_key_paused
        return {**health, "default_inventory_key": DEFAULT_INVENTORY_KEY,
                # Unique reader status: enabled, or the error type that disabled it (corrupt model, W6).
                "unique_reader": {"on": self.unique_reader is not None, "error": self.unique_reader_error},
                "catalog": self._catalog_state()}

    def _revelation(self, run: Run, loot: Inventory) -> dict:
        """Loot reveal. The reference and median come from the database and only serve the UI. Without the database,
        the reveal goes out without them and already applied loot is retained."""
        if not self.db_quiet():
            try:
                return super()._revelation(run, loot)
            except sqlite3.Error as error:
                self._db_failed("revelação do loot", error)
        return self.payloads.revelation(run, loot, 1.0, None)

    def _probe_write(self) -> bool:
        """Can the database be written now? A write command asks before changing anything. With the database
        locked, the whole command is rejected. Request the exclusive lock used at commit. A write-only lock would succeed with
        another reader, causing the command to fail halfway through. When unlocked, save queued writes before running the command."""
        db = self.store.db
        try:
            with self._db_time():
                if db.in_transaction:
                    db.commit()
                db.execute("BEGIN EXCLUSIVE")
                db.rollback()
        except sqlite3.Error as error:
            self._undo()
            if classify(error) is not Trouble.BUSY:
                return True  # This is not a lock, so the command returns its own error.
            self.db_trouble(error)
            return False
        self._persist_waiting()
        return True
