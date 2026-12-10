"""The part of `Engine` that manages player sessions: startup, new, resume, rename, and delete.

Rules in `truediv/sessions.py`. A new session starts fresh. Its
tracker does not inherit the last grid read, so profit starts at 0 and the
next inventory reading becomes the baseline.
"""

from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from copy import copy
from datetime import datetime, timedelta
import sqlite3

from truediv.messages import MessageText, message_text
from truediv import coverage
from truediv.engine_capture import _Passive
from truediv.engine_guard import stack
from truediv.run_check import READABLE, aware, unreadable
from truediv.runs import RunTracker
from truediv.sessions import (ACTIVE_SETTING, MAX_NAME, OPEN_CHOICES, OPEN_MODES, OPEN_RECENT_CHOICES,
                              OPEN_RECENT_DEFAULT, OPEN_RECENT_SETTING, OPEN_SETTING, SessionError, SessionStore,
                              clean_session_name, log_boundaries, migrate, session_identity)

SESSION_COMMANDS = {"sessions", "session_new", "session_rename", "session_activate", "session_delete",
                    "session_open_choice", "session_open_mode", "session_open_recent"}


def _now() -> datetime:
    return datetime.now().astimezone()


class SessionsMixin:
    """Uses `store`, `tracker`, `costs`, `stats`, `emit`, `log`, and `publish` from `Engine`."""

    def _open_sessions(self) -> None:
        """On startup, migrates the database, finds the previous session, and applies the remembered choice."""
        self.sessions = SessionStore(self.store)
        quality = getattr(self, "quality", None)
        if quality is not None:  # Each map's cells for review count toward its profit level (run_level.py).
            self.tracker.levels.cells = quality.counts
        self.tracker.levels.open_since = lambda: self.store.db.level.open_since()  # Same as for the badge (league.py).
        self.tracker.levels.reliability = self.store.db.level.reliability
        migrate(self.store, log_boundaries([self.log_path.with_suffix(".log.1"), self.log_path]))
        self.session_prompt: dict | None = None
        # Resumed without prompting because it was recent. The dashboard shows a notice for a few seconds with "Start new".
        self.session_resumed: dict | None = None
        saved = self.store.setting(ACTIVE_SETTING)
        previous = self.sessions.get(int(saved)) if saved and saved.isdigit() else None
        previous = previous or next(iter(self.sessions.list()), None)
        self.session_id: int | None = None
        if previous is None or (previous["maps"] == 0 and previous["ended_at"] is None):
            with self._session_change(close=False):
                now = _now()
                session_id = previous["id"] if previous else self.sessions.create(None, now, self._league_now())
                self.store.set_setting(ACTIVE_SETTING, str(session_id))
            self.session_id = session_id
            return
        if previous["maps"] and self.open_mode == "new":
            self.session_id = previous["id"]
            self._settle(previous["id"], self.sessions.runs(previous["id"]), keep=False)  # It closes here.
            self._start_session(None)
            return
        self._continue(previous["id"])  # "Resume" is the safe path while the prompt is unanswered.
        if previous["maps"] and self.open_mode == "ask":
            last = self._last_activity(previous["id"])
            recent = self.open_recent
            if recent and last is not None and _now() - last < timedelta(minutes=recent):
                self.session_resumed = {**session_identity(previous), "last_at": last.isoformat()}
                return
            self.session_prompt = {**session_identity(previous), **self._active_session_numbers()}

    def _active_session_numbers(self) -> dict:
        # Match the session screen's rounding by adding the current map after summing closed maps.
        closed, live = coverage.scope_figures(self.store.db, self.tracker, self.session_id, self.session_id, _now())
        sums = coverage.totals(closed)
        return {"maps": sums["runs"] + sums["unreadable"] + int(live is not None),
                "profit_divine": sums["loot_divine"] + (live.profit if live is not None else 0.0),
                "unreadable": sums["unreadable"],
                "profit_level": coverage.profit_level((sums["profit_level"], live.level if live is not None else None))}

    def _last_activity(self, session_id: int) -> datetime | None:
        """Last moment with a map in the session (end of the last map, or its start if it did not close)."""
        row = self.store.db.execute(
            f"""SELECT COALESCE(ended_at, started_at) AS activity_at
                FROM runs WHERE session_id = ? AND {READABLE}
                ORDER BY run_instant(CAST(activity_at AS BLOB)) DESC, activity_at DESC LIMIT 1""",
            (session_id,)).fetchone()
        return aware(row[0]) if row else None

    @property
    def open_recent(self) -> int:
        """Minutes for resuming without a prompt (0 = always ask)."""
        saved = self.store.setting(OPEN_RECENT_SETTING)
        return int(saved) if saved and saved.isdigit() and int(saved) in OPEN_RECENT_CHOICES else OPEN_RECENT_DEFAULT

    @property
    def open_mode(self) -> str:
        mode = self.store.setting(OPEN_SETTING)
        return mode if mode in OPEN_MODES else "ask"

    def session_info(self) -> dict | None:
        if self.session_id is None:
            return None
        return {**self.sessions.identity(self.session_id), "open_mode": self.open_mode,
                "open_recent": self.open_recent}

    def _league_now(self) -> str | None:
        """Current league, to save with the starting session (when `Engine` includes league support)."""
        desk = getattr(self, "league", None)
        return desk.active_id if desk is not None else None

    def _reset_passive(self) -> None:
        """Clears the passive reader cache so the same grid can become a baseline in a new or switched session."""
        if getattr(self, "_passive", None) is not None:
            self._passive = _Passive()  # All fields, including any added later.

    def _fresh_tracker(self, *, keep_capture: bool = False) -> RunTracker:
        """Tracker with nothing inherited from the old session. Only the in-game location carries over."""
        previous = self.tracker
        tracker = RunTracker(getattr(self, "_map_cost", self.costs.entry_cost), getattr(self, "_league_tag", None))
        tracker.area, tracker.location = previous.area, previous.location
        tracker.levels.cells, tracker.levels.open_since = previous.levels.cells, previous.levels.open_since
        tracker.levels.reliability = previous.levels.reliability
        tracker.unreadable = previous.unreadable  # Switching leagues keeps the same session.
        self._reset_passive()
        if not keep_capture:
            self.capture_status = None
            self._held_snapshot = self._held_partial_snapshot = None
        return tracker

    @contextmanager
    def _session_change(self, *, close: bool) -> Iterator[None]:
        with getattr(self, "_db_time", nullcontext)():
            # The probe already tried the queue. A map with a pending return can only be saved with its reading.
            if close and getattr(self, "_late_reads", None):
                self._flush_late(strict=True)
            with self.store.transaction():
                if close:
                    self._close_current(_now())
                yield

    def _close_current(self, now: datetime) -> None:
        save_shift = getattr(self, "_save_shift", None)
        if save_shift is not None:
            save_shift()
        # Only the last map can change on closing. The live tracker stays intact until the switch is confirmed.
        closing = copy(self.tracker)
        closing.runs = self.tracker.runs[-2:]
        if closing.current is not None:
            closing.runs[-1] = copy(closing.current)
        closing.close_session(now)
        pending = self.__dict__.get("_unsaved", {})
        for run in closing.runs:
            self.store.save(run, self.session_id)
            key = (run.started_at, run.seed)
            self.store.after_commit(lambda key=key: pending.pop(key, None))
        if self.session_id is not None:
            self.sessions.set_ended(self.session_id, now)

    def _start_session(self, name: str | None, *, close: bool = True, remember: bool = False) -> None:
        """Closes the active session (if `close`) and opens an empty new one."""
        with self._session_change(close=close):
            now = _now()
            session_id = self.sessions.create(name, now, self._league_now())
            self.store.set_setting(ACTIVE_SETTING, str(session_id))
            if remember:
                self.store.set_setting(OPEN_SETTING, "new")
        tracker = self._fresh_tracker()
        tracker.unreadable = 0
        self.session_id, self.tracker = session_id, tracker
        self.log(f"Sessão ativa: #{self.session_id} (nova).", show=False)

    def _continue(self, session_id: int, *, close: bool = False) -> None:
        """Activates a session: its maps return to the tracker without the previous grid reading."""
        if not close:  # At startup, recovery applies to a map left open by the previous engine.
            runs = self.sessions.runs(session_id)
            self._settle(session_id, runs, keep=True)
        with self._session_change(close=close):
            if close:
                runs = self.sessions.runs(session_id)
            lost = len(unreadable(self.store.db, session_id))
            self.store.set_setting(ACTIVE_SETTING, str(session_id))
            if not self.sessions.set_ended(session_id, None):
                raise SessionError(message_text("engine.session.missing"))
            if close:
                self._settle(session_id, runs, keep=True, strict=True)
        tracker = self._fresh_tracker()
        tracker.runs, tracker.unreadable = runs, lost
        tracker.session_started = runs[0].started_at if runs else None
        tracker.version += 1
        self.session_id, self.tracker = session_id, tracker
        self.log(f"Sessão ativa: #{self.session_id} (continuada).", show=False)

    def _settle(self, session_id: int, runs: list, keep: bool, *, strict: bool = False) -> None:
        """Map left open in the session because the engine closed without ending it. Flag the entry without a read return
        and close the map window at the last observed instant (`QualityMixin._settle_open_run`)."""
        settle = getattr(self, "_settle_open_run", None)
        if settle is not None:
            settle(runs, session_id, keep, strict=strict)

    def _session_id(self, message: dict) -> int:
        value = message.get("id")
        if not isinstance(value, int) or isinstance(value, bool) or self.sessions.get(value) is None:
            raise SessionError(message_text("engine.session.missing"))
        return value

    @staticmethod
    def _session_name(message: dict) -> str:
        name = clean_session_name(message.get("name"))
        if not name or len(name) > MAX_NAME:
            raise SessionError(message_text("engine.session.name_invalid", maximum=MAX_NAME))
        return name

    def _session_command(self, command: str, message: dict) -> None:
        try:
            if command == "session_delete":
                notice, remaining = self._delete_session(message)
            else:
                notice, remaining = self._apply_session_command(command, message), None
        except SessionError as error:  # Validation goes to the player. Other errors do not reach here raw.
            self.emit({"type": "error", **error.args[0].fields})
            return
        if notice:
            self.session_resumed = None  # The "continuing" notice applies only until the player changes sessions.
            self.emit({"type": "notice", **notice.fields})
            self.stats.invalidate()
            self.publish(force=True)
        sessions = self.sessions.list() if remaining is None else remaining
        for session in sessions:
            if session["id"] == self.session_id:
                session.update(self._active_session_numbers())
                break
        self.emit({"type": "sessions", "sessions": sessions, "active": self.session_id})

    def _closed_receipt(self, session_id: int | None) -> None:
        """Receipt for the closed session when `Engine` includes receipt support (ReceiptMixin)."""
        receipt = getattr(self, "_receipt_after_close", None)
        if receipt is not None and session_id is not None:
            receipt(session_id)

    def _delete_session(self, message: dict) -> tuple[MessageText | None, list[dict] | None]:
        session_id = self._session_id(message)
        active = session_id == self.session_id
        # F10: confirmation applies to the marker and, if files are to be deleted, to the displayed protection setting.
        preview = getattr(self, "_forget_preview", None)
        counts = preview(session_id) if preview is not None else {}
        deletes = counts.get("crops") or counts.get("previews") or (counts.get("captures") and not counts["protected"])
        mark = counts.get("mark")
        agreed = (message.get("confirm") is True and mark is not None and message.get("mark") == mark
                  and (not deletes or message.get("protected") is counts["protected"]))
        deleted = self._forget_session(session_id, mark) if agreed else None
        if deleted is None:  # The marker was missing or changed between the check and the lock.
            counts = preview(session_id) if preview is not None else {}
            self.emit({"type": "session_forget_preview", "id": session_id, "again": True, **counts})
            return None, None
        if active:
            try:
                self._start_session(None, close=False)
            except Exception as error:  # noqa: BLE001 - Deletion was already confirmed. Log the failure.
                trouble = getattr(self, "db_trouble", None)
                if isinstance(error, sqlite3.Error) and trouble is not None:
                    trouble(error)
                self.log(f"Erro ao criar sessão após exclusão: {type(error).__name__}\n{stack(error)}", show=False)
                return message_text("engine.session.deleted_start_failed"), deleted["sessions"]
        return message_text("engine.session.deleted"), None

    def _apply_session_command(self, command: str, message: dict) -> MessageText | None:
        if command == "sessions":
            return None
        if command == "session_new":
            closed = self.session_id
            self._start_session(self._session_name(message) if message.get("name") else None)
            self.session_prompt = None
            self._closed_receipt(closed)
            return message_text("engine.session.started")
        if command == "session_rename":
            session_id, name = self._session_id(message), self._session_name(message)
            self.sessions.rename(session_id, name)
            return message_text("engine.session.renamed")
        if command == "session_activate":
            session_id = self._session_id(message)
            if session_id != self.session_id:
                self._continue(session_id, close=True)
            self.session_prompt = None
            return message_text("engine.session.activated")
        if command == "session_open_mode":
            value = message.get("value")
            if value not in OPEN_MODES:
                raise SessionError(message_text("engine.session.open_mode_invalid"))
            self.store.set_setting(OPEN_SETTING, value)
            return message_text("engine.session.open_preference_saved")
        if command == "session_open_recent":
            value = message.get("value")
            if not isinstance(value, int) or isinstance(value, bool) or value not in OPEN_RECENT_CHOICES:
                raise SessionError(message_text("engine.session.open_mode_invalid"))
            self.store.set_setting(OPEN_RECENT_SETTING, str(value))
            return message_text("engine.session.open_preference_saved")
        if command == "session_open_choice":
            choice = message.get("choice")
            if choice not in OPEN_CHOICES:
                raise SessionError(message_text("engine.session.open_choice_invalid"))
            if self.session_prompt is None:
                return None  # Already answered (double click or late response). Do not create another session.
            remember = message.get("remember") is True
            if choice == "new":
                closed = self.session_id
                self._start_session(None, remember=remember)
                self.session_prompt = None
                self._closed_receipt(closed)
                return message_text("engine.session.started")
            if remember:
                self.store.set_setting(OPEN_SETTING, choice)
            self.session_prompt = None
            return message_text("engine.session.continued")
        return None
