"""Overlay commands (engine stdin): session, history, costs, community pricing, and quotes."""

from contextlib import contextmanager
from datetime import datetime
import sqlite3

from truediv.messages import message_text, say
from truediv import community as community_prices
from truediv import command_input, coverage, map_drops, price_cycle, price_reliability, unreadable_runs
from truediv.costs import InvalidProfile, profile_reply_fields
from truediv.engine_league import LEAGUE_COMMANDS
from truediv.engine_quality import QUALITY_COMMANDS, cell_reply_fields
from truediv.engine_receipts import RECEIPT_COMMANDS
from truediv.engine_backups import BACKUP_COMMANDS, backup_reply_fields
from truediv.engine_notices import NOTICE_COMMANDS
from truediv.engine_records import record_fields
from truediv.engine_data import DATA_COMMANDS
from truediv.engine_guard import COMMAND_BUSY, COMMAND_FAILED, Guard, validation_message
from truediv.engine_sessions import SESSION_COMMANDS
from truediv.engine_uniques import UNIQUE_COMMANDS
from truediv.league import scope_name
from truediv.period_totals import PeriodTotalsMixin
from truediv.reading_records import ui_language
from truediv.runs import Stack
from truediv.stats import period_starts
from truediv.store import ANY_LEAGUE

COST_COMMANDS = {"profile_save", "profile_delete", "profile_activate", "run_cost", "tablet_new", "tablet_restore"}
LOOT_COMMANDS = {"loot_exclude", "loot_restore"}  # "Not a drop" and its undo action.
# Only read data (or only download prices), so they do not need the database write lock. Everything else writes.
READ_COMMANDS = {"state", "history", "stats", "catalog", "sessions", "run_check", "capture_health", "backups", "data_usage",
                 "support_preview", "support_bundle", "session_receipt", "session_csv", "session_forget_preview",
                 "ui_language", map_drops.COMMAND, price_cycle.COMMAND} | unreadable_runs.READ_COMMANDS | price_reliability.READ_COMMANDS


class CommandsMixin(PeriodTotalsMixin):
    """The part of `Engine` that handles commands. Uses attributes initialized in `Engine`."""

    @property
    def _engine_guard(self) -> Guard:
        """The engine's `Guard` (F8). Test engines that lack one get one using their own `log` and `emit`."""
        guard = self.__dict__.get("guard")
        if guard is None:
            guard = self.__dict__["guard"] = Guard(lambda text: self.log(text, show=False),
                                                   lambda message: self.emit({"type": "error", **message.fields}))
        return guard

    def _handle_commands(self) -> bool:
        """Handles queued commands. True when the engine should exit.

        A command raising an unexpected error does not crash the engine (F8). The error type and traceback go into
        truediv.log, the UI gets a generic error, and the next commands are handled."""
        while not self.commands.empty():
            message = self.commands.get_nowait()
            if not isinstance(message, dict):  # The overlay only sends objects. Ignore anything else.
                self.log(f"Comando ignorado: não é um objeto ({type(message).__name__}).", show=False)
                continue
            command = message.get("cmd")
            if not isinstance(command, str):
                self.log("Comando ignorado: sem nome.", show=False)
                continue
            if command == "quit":
                self._quit()
                return True
            with self._answering(command[:40], message):
                if self._engine_guard.run(f"comando {command[:40]}", self._attend, command, message,
                                          message=COMMAND_FAILED, default=False, every=True, command=True):
                    return True
        return False

    @contextmanager
    def _answering(self, command: str, request: dict):
        """While handling a command, every emitted `error` includes `cmd` so the UI knows which request it answers.
        (A database notice emitted meanwhile does not answer any request.) A UI that does not know this field works as before."""
        emit, own, guard = self.emit, "emit" in self.__dict__, self._engine_guard
        reply = backup_reply_fields(request) if command == "backup_now" else cell_reply_fields(command, request)
        reply.update(profile_reply_fields(command, request))
        if command in price_reliability.COMMANDS:
            reply.update(price_reliability.reply_fields(request))

        def tagged(message: dict) -> None:
            emit({**message, "cmd": command, **reply} if message.get("type") == "error" and not guard.telling else message)

        self.emit = tagged
        try:
            yield
        finally:
            if own:
                self.emit = emit
            else:
                del self.emit

    def _attend(self, command: str, message: dict) -> bool:
        """If another program holds the database lock, reject any write command before making changes.
        A command run halfway would close the map in memory without saving anything. A database error rolls back the transaction."""
        # Label quantity has its own validation and tells the player the limit.
        fields = {key: value for key, value in message.items() if key != "quantity"} if command == "cell_label" else message
        if command_input.out_of_range(fields):  # B1 from engine QA: cleanly rejects an integer above SQLite's limit or 1e999.
            self.log(f"Comando {command[:40]} recusado: número fora da faixa.", show=False)
            self.emit({"type": "error", **command_input.OUT_OF_RANGE.fields})
            return False
        probe = getattr(self, "_probe_write", None)
        if probe is not None and command not in READ_COMMANDS and not probe():
            self.log(f"Comando {command[:40]} recusado: banco travado por outro programa.", show=False)
            self.emit({"type": "error", **COMMAND_BUSY.fields})
            return False
        try:
            return self._dispatch(command, message)
        except sqlite3.Error as error:
            undo, trouble = getattr(self, "_undo", None), getattr(self, "db_trouble", None)
            if undo is not None:
                undo()
            if trouble is not None:
                trouble(error)
            raise

    def _dispatch(self, command: str, message: dict) -> bool:
        """One command (except `quit`). True when the engine should exit (database restored)."""
        if command == "ui_language":
            self.ui_language = ui_language(message.get("language"))
            return False
        if command in BACKUP_COMMANDS and self._backup_command(command, message):
            return True  # The database was restored. Exit without writing over it.
        if command == "reset":  # Old name for "Start new session". Same clean session.
            command = "session_new"
        if command in SESSION_COMMANDS:
            self._session_command(command, message)
        if command in unreadable_runs.COMMANDS:
            unreadable_runs.attend(self, command, message, datetime.now().astimezone())
        if command == "state":
            self.publish(force=True)
        if command in ("history", map_drops.COMMAND) and not isinstance(message.get("range", ""), str):
            self.emit({"type": "error", **say("engine.command.period_invalid")})  # B1: list or object where the name should be.
            return False
        if command == "history":
            self._history(message.get("range", "today"), message.get("session"))
        if command == "stats":
            self._stats(message.get("session"), message.get("league"))
        if command == map_drops.COMMAND:
            self._map_drops(message.get("range", "all"), message.get("session"), message.get("league"))
        if command in LEAGUE_COMMANDS:
            self._league_command(message)
        if command == "catalog":
            label = message.get("scope") == "label"  # Review: extended catalog.
            self.emit({"type": "catalog", "items": self.payloads.catalog_items(label),
                       **({"scope": "label"} if label else {})})
        if command in COST_COMMANDS:
            self._cost_command(command, message)
        if command in LOOT_COMMANDS:
            self._loot_command(command, message)
        if command in UNIQUE_COMMANDS:  # Unidentified unique's name chosen in the dashboard.
            self._unique_command(command, message)
        if command in QUALITY_COMMANDS:
            self._quality_command(command, message)
        if command in NOTICE_COMMANDS:
            self._notice_command(command, message)
        if command in DATA_COMMANDS:
            self._data_command(command, message)
        if command in RECEIPT_COMMANDS:
            self._receipt_command(command, message)
        if command in community_prices.COMMANDS:
            self.emit(self.community.handle(command, message))
            observe = getattr(self, "_observe_price_reliability", None)
            if command == "price_source" and observe is not None:
                observe()
            self.publish(force=True)
        if command in price_reliability.READ_COMMANDS or command in price_reliability.COMMANDS:
            observe = getattr(self, "_observe_price_reliability", None)
            if observe is not None:
                observe()
        if command in price_reliability.READ_COMMANDS:
            # A reply to this read passes through the same command queue as the write it follows.
            self.emit({"type": command, **price_reliability.reply_fields(message),
                       **self.payloads.price_reliability_state()})
        if command in price_reliability.COMMANDS:
            result = self.payloads.price_reliability.handle(command, message)
            if result["type"] == "price_reliability":
                self.publish(force=True)
            self.emit(result)
        if command == "inventory_key_set":  # L1: inventory key confirmed by the player.
            key, confirmed = message.get("key"), message.get("confirmed")
            if not (key is None or isinstance(key, str)) or not (confirmed is None or isinstance(confirmed, bool)):
                self.emit({"type": "error", **say("engine.capture.key_invalid")})  # M3: {"k": 1}, "yes"
                return False
            self.set_inventory_key(key, confirmed)
        if command == "set_pause_hideout":
            self._pause_hideout(message.get("on"))
        if command == price_cycle.COMMAND:
            self.emit(self.prices.request())
            self.publish(force=True)
        return False

    def _loot_command(self, command: str, message: dict) -> None:
        """Marks (or unmarks) a map loot item as "not a drop".

        Read loot remains saved. The flag removes the item from profit, statistics, and
        future readings of that map. The tracker saves its own run. Other runs are saved
        directly to the database."""
        started_at, seed, item_id = message.get("started_at"), message.get("seed"), message.get("item_id")
        if not (isinstance(started_at, str) and command_input.is_int(seed) and isinstance(item_id, str)):
            self.emit({"type": "error", **say("engine.loot.target_invalid")})
            return
        run = next((r for r in self.tracker.runs if r.started_at.isoformat() == started_at and r.seed == seed), None)
        found = (run.loot, run.excluded) if run else self.store.run_loot(started_at, seed)
        if found is None or item_id not in found[0]:
            self.emit({"type": "error", **say("engine.loot.item_missing")})
            return
        excluded = [key for key in found[1] if key != item_id]
        if command == "loot_exclude":
            excluded.append(item_id)
        if run:
            before, run.excluded = run.excluded, excluded
            try:
                self.store.save(run, self.session_id)
            except BaseException:  # Nothing was saved, so restore the map in memory as well.
                run.excluded = before
                raise
            self.tracker.version += 1
        else:
            self.store.set_excluded(started_at, seed, excluded)
        self.stats.invalidate()  # Map profit changed. History rebuilds the run automatically because the row changed.
        name = self.payloads.items({item_id: Stack(1, 0.0)})[0]["name"]
        if command == "loot_exclude":
            self.emit({"type": "notice", "item_id": item_id, **say("engine.loot.excluded", name=name),
                       "undo": {"cmd": "loot_restore", "started_at": started_at, "seed": seed, "item_id": item_id}})
        else:
            self.emit({"type": "notice", "item_id": item_id, **say("engine.loot.restored", name=name)})
        self.publish(force=True)

    def _cost_command(self, command: str, message: dict) -> None:
        try:
            notice = self.costs.handle(command, message, self.tracker)
        except InvalidProfile as error:
            # An expected validation error is shown to the player. Other errors do not reach here raw.
            self.emit({"type": "error", **error.args[0].fields,
                       **({"component_index": error.component_index} if error.component_index is not None else {})})
            return
        undo, self.costs.undo = self.costs.undo, None
        self.emit({"type": "notice", **notice.fields, **profile_reply_fields(command, message), **({"undo": undo} if undo else {})})
        self.stats.invalidate()  # A closed run's cost may have changed.
        self.tracker.version += 1
        self.publish(force=True)

    def _pause_hideout(self, on: object) -> None:
        try:
            notice = self.stats.set_pause_hideout(on)
        except ValueError as error:
            text = validation_message(error, message_text("engine.stats.pause_failed"), self.log)
            self.emit({"type": "error", **text.fields})
            return
        self.emit({"type": "notice", **notice.fields})
        self.publish(force=True)

    def _scope(self, session: object) -> int | None:
        """Request `session` → session ID. "all" = all sessions. Missing or invalid = active session."""
        if session == "all":
            return None
        return command_input.strict_id(session) or self.session_id

    def _history(self, period: str, session: object = None) -> None:
        now = datetime.now().astimezone()
        since = period_starts(now).get(period)
        scope = self._scope(session)
        start = since.isoformat() if since else None
        # `runs` and `total`: the list contains only the most recent maps. The dashboard warns when the limit is exceeded. The UI
        # numbers count all maps in the period: `totals` and `older` (truediv/period_totals.py).
        page = self._history_page(start, scope, now)
        page["runs"] = [record_fields(self, run) for run in page["runs"]]
        self.emit({"type": "history", "range": period, "session": "all" if scope is None else scope, **page})

    def _history_runs(self, since: str | None, scope: int | None) -> list[dict]:
        """All stored maps as payloads, without the list limit (receipt and CSV)."""
        return self._live_runs(self.history.runs(since, scope), datetime.now().astimezone())

    def _live_runs(self, runs: list[dict], now: datetime) -> list[dict]:
        """The active session's open map comes from the database with no end and its last saved time. The tracker knows
        its time and whether it is waiting, partial, or confirmed (the same rule as `state.current`)."""
        current = self.tracker.current
        if current is None:
            return runs
        key = (current.started_at.isoformat(), current.seed)
        state = coverage.run_state(current.missing_segments, closed=False, live=True, waiting=self.tracker.waiting)
        seconds = self.tracker.map_seconds_now(now)
        return [self._live_record(run, state, seconds) if (run["started_at"], run["seed"]) == key else run for run in runs]

    def _live_record(self, record: dict, state: coverage.RunState, seconds: float) -> dict:
        """Open map with state and time from the tracker and the confidence corresponding to that state (QualityMixin)."""
        live = {**record, "state": state.value, "seconds": seconds}
        confidence = getattr(self, "_confidence", None)
        return {**live, "confidence": confidence(live)} if confidence is not None and "confidence" in live else live

    def _league_scope(self, league: object) -> object:
        """Request `league` → database filter. Missing = current league (truediv/league.py)."""
        desk = getattr(self, "league", None)
        return desk.scope(league) if desk is not None else ANY_LEAGUE

    def _stats(self, session: object, league: object = None) -> None:
        """Period statistics for another session (or all sessions) and a league. The active session's statistics go in `state`."""
        scope = self._scope(session)
        wanted = self._league_scope(league)
        now = datetime.now().astimezone()
        periods = self.stats.periods(scope, self.tracker, now, scope == self.session_id, league=wanted)
        self.emit({"type": "stats", "session": "all" if scope is None else scope, "periods": periods,
                   "league": scope_name(wanted), "leagues": self.stats.leagues(scope, self.tracker)})

    def _map_drops(self, period: str, session: object, league: object = None) -> None:
        """What each map drops (F6) for the requested session, period, and league."""
        since = period_starts(datetime.now().astimezone()).get(period)
        scope = self._scope(session)
        wanted = self._league_scope(league)
        start, run = since.isoformat() if since else None, self.tracker.current
        reliability = self.payloads.price_reliability
        maps = map_drops.map_drops(self.store, self.payloads.items, start, scope, wanted,
                                  reliable=reliability.confirmed if reliability is not None else None)
        # `outside`: how many maps were left out of the table and why. An empty table does not say "no closed maps".
        outside = map_drops.left_out(self.store, start, scope, wanted,
                                     (run.started_at.isoformat(), run.seed) if run else None)
        self.emit({"type": map_drops.COMMAND, "range": period, "session": "all" if scope is None else scope,
                   "league": scope_name(wanted), "maps": maps, "outside": outside})
