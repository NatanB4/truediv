"""Engine loop components and input threads (F8: unexpected errors must not crash the engine).

The 50 ms loop (`Engine.run` in engine.py) wraps each phase in the `Guard` (engine_guard.py). Unexpected
errors go to truediv.log with their type and traceback, the UI gets a generic message, and the next iteration
runs normally. The phases it calls live here: Client.txt events (one at a time), return capture, and
database writing, which rolls back failed transactions and retries maps that did not save. The
input threads are also here: stdin from the overlay and the daily sync.
"""

from collections.abc import Iterable, Iterator
from contextlib import nullcontext
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from functools import partial
import json
import logging
import os
import queue
import sqlite3
import sys
import threading
import time
from typing import Callable

from truediv.messages import message_text, say
from truediv import capture_status as status
from truediv.db_trouble import disk_full, passes
from truediv.engine_guard import DB_BUSY, DISK_FULL, stack
from truediv.engine_late import HELD_RELOG_SETTING
from truediv.log_watcher import AreaGenerated, AreaLoaded, GameExited, is_map
from truediv.runs import Location
from truediv.windows_capture import WindowsInventory

READ_BYTES = 65536
MAX_LINE_BYTES = 1 << 20  # The largest overlay command is a few KB. Any longer line is discarded.
TOO_BIG, NOT_JSON, NOT_OBJECT = "acima do teto de tamanho", "não é JSON", "não é um objeto JSON"
BACKUP_WAITS = 600.0  # How long a daily backup waits for a pending return.
QUIT_COPY_SECONDS = 3.0  # Deadline after the quit request for the backup that was waiting for the return (the app gives the engine 8 s).
SHIFT_SETTING = "clock_shift"  # [start, seed, seconds] for the map that started before a clock jump.
_LOG = logging.getLogger(__name__)
SAVED_LATE = message_text("engine.error.saved_late")


class LoopMixin:
    """Uses `tail`, `tracker`, `store`, `session_id`, `log`, and the capture parts of `Engine`, as well as
    the commands' `_engine_guard`."""

    _pending_since: float | None = None
    _copy_waited = False  # The daily backup waited for a return. If the app closes first, back up on exit.
    _shift_saved: str | None = None
    _marked_at: tuple | None = None
    _resumed_run = None  # Map from before the app closed that is on a timeline with a clock jump.

    def _arrival_guarded(self, arrival, desktop: WindowsInventory) -> None:
        """Captures the return. An unexpected error before the reading reaches the tracker leaves the entry pending,
        sets the capture state to failed (as with expected errors), and propagates to `Guard`."""
        try:
            self._on_arrival(arrival, desktop)
        except Exception:
            if self.tracker.pending:
                self._return_failed(status.READ_ERROR)
            raise

    def _check_game_exit(self) -> bool:
        if not self.health.game_exited():
            return False
        self._feed_event(GameExited(self.tail.times.now()))
        self._engine_guard.run("gravação do fim do processo do jogo", self._persist)
        return True

    def _feed_log(self, save: bool = True) -> None:
        """New Client.txt events. Without `save`, return capture is next. Before it, save only what does not
        wait for the database (`_save_proven`). The caller saves the rest afterward."""
        self._engine_guard.run("contagem dos mapas por gravar", self._mark_saved)
        events, moved = self.tail.drain(), self._follow_clock()
        opened = len(self.tracker.runs)
        for event in events:  # An unexpected error in one event does not affect the others (F8).
            where = f"evento do Client.txt ({type(event).__name__})"
            moved += self._engine_guard.run(where, self._feed_in_time, event, moved, default=timedelta(0))
        if not events:
            return
        # The batch may close the previous map and open several others at once.
        runs = self.tracker.runs[max(opened - 1, 0):]
        self._queue_maps(runs)
        if save:
            self._persist()
        else:
            self._engine_guard.run("gravação antes da captura", self._save_proven, runs)

    def _save_proven(self, runs: list) -> None:
        """Saves what the log already proved (time, entry, and return) before capture, because it takes seconds and the engine can
        die partway through. Never waits for locks. Unwritten data silently waits for `_persist` after capture,
        which retries and reports a reason. A map whose return is waiting for the database waits with it, and all maps wait for
        the tablet counts."""
        if self._strategy is not None and self._strategy.changed:
            return
        waiting = {id(late.back.run) for late in self._late_reads if late.back is not None}

        def save_map(run):
            self._save_map(run, self.session_id)
            self.__dict__.get("_unsaved", {}).pop((run.started_at, run.seed), None)

        saves = [partial(save_map, run) for run in runs if not run.historical_open and id(run) not in waiting]
        db = self.store.db
        with self._db_time():  # Disk delays count against the evidence for a return.
            timeout = db.execute("PRAGMA busy_timeout").fetchone()[0]
            db.execute("PRAGMA busy_timeout = 0")
            try:
                for save in [self._save_shift, *saves]:
                    try:
                        save()
                    except Exception as error:  # noqa: BLE001 - Keep capturing. `_persist` retries the write.
                        self._undo()
                        detail = "" if passes(error) else "\n" + stack(error)
                        self.log(f"Gravação antes da captura: {type(error).__name__}. Fica para depois.{detail}", show=False)
                        if passes(error):
                            break
            finally:
                db.execute(f"PRAGMA busy_timeout = {timeout}")

    def _follow_clock(self) -> timedelta:
        """Windows clock jumped with a map open. It stays on its own timeline. Without a map, use the new time.
        Returns the jump that stopped applying (events already read have the old time)."""
        times = self.tail.times
        runs = self.tracker.runs  # A closed map can still be reentered. Its clock jump waits.
        waits = bool(runs) and (runs[-1] is self._resumed_run or self.tracker._closed_for_restart)
        released = times.release() if self.tracker.current is None and not waits else timedelta(0)
        self.tracker.clock_shift = times.shift
        return released

    def _feed_in_time(self, event, moved: timedelta) -> timedelta:
        """One event, at the correct time. For a new map after a clock jump, close the previous one at the old time and start the new one
        at the new time. Returns the jump that stopped applying (following events in the batch advance with it)."""
        event = replace(event, at=event.at + moved)
        run, shift = self.tracker.current, self.tracker.clock_shift
        new = isinstance(event, AreaLoaded) and is_map(event.area) and not self.tracker._instance_loading
        if new and shift:  # The same map again (open, or closed with the app) continues on its own timeline.
            same = run or self.tracker._closed_map(event.area, event.seed, event.at)
            new = same is None or (same.area, same.seed) != (event.area, event.seed)
        if not shift or not new:
            self._feed_event(event)
            return timedelta(0)
        self._feed_event(replace(event, at=event.at + shift))
        if run is not None and run.ended_at is not None:
            run.ended_at = event.at
        self.tail.times.release()
        self.tracker.clock_shift, self._resumed_run = timedelta(0), None
        return shift

    def _feed_event(self, event) -> None:
        """One Client.txt event. If the tracker raises midway through the event, its state may be only partially updated.
        It takes the conservative path (`RunTracker.lost_track`, coordinator's decision in F8) instead of
        continuing with an invalid baseline or return. Failure to read when leaving the Hideout dirties the baseline
        (which never becomes loot), and the event goes on to the tracker."""
        if isinstance(event, GameExited):
            self.log("Processo do jogo encerrado.", show=False)
            self._finish_focus_wait()
            self._return_image = self.capture_status = None
            self._reset_passive()
        elif isinstance(event, (AreaGenerated, AreaLoaded)):
            self.log(f"Log do jogo: {type(event).__name__} {event.area} (seed {event.seed})", show=False)
        if isinstance(event, AreaGenerated) and (self.tracker.location is Location.HIDEOUT or self.tracker.relog_town):
            try:
                self._leave_hideout()  # An open inventory with an unread change determines the baseline.
            except Exception as error:  # noqa: BLE001 - Logged with the stack trace. The baseline is no longer valid.
                self._engine_guard.report("leitura ao sair do Hideout", error)
                self.tracker.inventory_moved()
        previous_transition = self.tracker.unclassified_transition
        previous_relog = self.tracker.relog_at
        can_confirm_relog = self.tracker.relog_can_confirm
        held_run = self.tracker.current if can_confirm_relog is not None else None
        hideout_reload = isinstance(event, AreaLoaded) and self.tracker._hideout_reload
        try:
            resolved = self.tracker.feed(event)
        except Exception as error:  # noqa: BLE001 - Log the stack trace and put the tracker in a safe state.
            self._engine_guard.report(f"evento do Client.txt ({type(event).__name__})", error)
            self.tracker.lost_track()
            resolved = None
        if self.tracker.entry_base_restored:
            self._log_attempt({"event": "base_restored"})
        if previous_relog is not self.tracker.relog_at:
            entered_other_map = (can_confirm_relog is True and held_run is not None and isinstance(event, AreaLoaded)
                                 and self.tracker.location is Location.MAP
                                 and self.tracker.current is not held_run)
            self._finish_relog_snapshot(resolved, held_run, entered_other_map=entered_other_map)
            if self.tracker.relog_at is not None:
                self._finish_focus_wait()
                self._return_image = None
                self._reset_passive()
        transition = self.tracker.unclassified_transition
        if transition is not None and transition is not previous_transition:
            self.log(f"Unclassified transition in Client.txt: {transition[1]}", show=False)
        if hideout_reload:
            self._finish_focus_wait()
            self._return_image = None
            self._reset_passive()
        reason = ("hideout_reload" if hideout_reload else
                  "other_area" if self.tracker.location is Location.OTHER else "map_exit")
        self._track_base(reason)

    def _queue_maps(self, runs: list) -> None:
        pending = self.__dict__.setdefault("_unsaved", {})  # Survives tracker replacement.
        for run in runs:
            if not run.historical_open:
                pending[(run.started_at, run.seed)] = (run, self.session_id)

    def _persist(self) -> None:
        """Saves tracker maps and pending database writes. A database write failure (full disk, lock, or I/O error)
        does not crash the engine. The transaction rolls back, the error and traceback go to the log, the UI receives the reason,
        and the write is retried (`_retry_writes`), each map with its own session even after the tracker is replaced
        (F8). Skip attempts while the lock remains held, since each one would wait for it."""
        self._queue_maps(self.tracker.runs[-2:])
        quiet = getattr(self, "db_quiet", None)
        if quiet is None or not quiet():
            self._write_pending()
        elif self._unsaved or self._late_reads:
            self._write_failed = True
            self._engine_guard.tell(DB_BUSY)  # What was read waits, and the player knows why.

    def _write_pending(self) -> None:
        with getattr(self, "_db_time", nullcontext)():
            self._write_waiting()

    def _save_shift(self) -> None:
        """Clock jump associated with the last map, so the reopened app can recognize the map (`_resume_clock`)."""
        times, runs = getattr(self.tail, "times", None), self.tracker.runs
        value = None
        if times is not None and times.shift and runs:
            value = json.dumps([runs[-1].started_at.isoformat(), runs[-1].seed, times.shift.total_seconds()])
        if value != self._shift_saved:
            self.store.set_setting(SHIFT_SETTING, value)
            self.store.after_commit(lambda: setattr(self, "_shift_saved", value))

    def _resume_clock(self, run) -> None:
        """Engine reopened with `run` as the last map. If it started before a jump, it stays on its own timeline."""
        self._shift_saved = self.store.setting(SHIFT_SETTING)
        try:
            started, seed, seconds = json.loads(self._shift_saved or "null")
            shift = timedelta(seconds=float(seconds))
        except (TypeError, ValueError, OverflowError):
            return
        if (started, seed) == (run.started_at.isoformat(), run.seed):
            self.tail.times.resume(shift)
            self._resumed_run = run

    def _write_waiting(self) -> None:
        try:
            self._save_shift()
        except sqlite3.Error as error:
            self._db_failed("salto do relógio", error)  # While the database is locked, the rest would wait for the same lock.
            if passes(error):
                self._write_failed = True
                return
        waited = bool(self._late_reads) or self.__dict__.get("_write_failed", False)
        stopped = not self._flush_late()  # Readings first. A return reading is saved along with its map.
        failed, error = {}, None
        for key, (run, session_id) in self.__dict__.get("_unsaved", {}).items():
            if stopped:
                failed[key] = (run, session_id)
                continue
            try:
                self._save_map(run, session_id)
            except Exception as problem:  # noqa: BLE001 - Keep saving other maps if one fails. Log the stack trace (F8).
                self._undo()
                failed[key], error = (run, session_id), problem
                stopped = passes(problem)  # Locked or full. The rest would wait for the same thing.
        self._unsaved = failed
        self._write_failed = bool(failed or self._late_reads)
        if error is not None:
            self._db_failed("gravação no banco", error)
        elif not self._write_failed:
            recovered = getattr(self, "db_recovered", None)
            if recovered is not None:
                recovered()
            if waited:
                self.log("O que esperava o banco foi gravado.", show=False)
                self.emit({"type": "notice", **SAVED_LATE.fields})

    def _save_map(self, run, session_id: int | None) -> None:
        tracker = self.tracker
        held = None
        if run is tracker.current and tracker.has_held_return:
            at = tracker.relog_logged_at
            held = json.dumps([run.started_at.isoformat(), run.seed, run.entries, run.missing_segments, at.isoformat()])
        save_held = held is not None and held != self.__dict__.get("_held_relog_saved")
        with self.store.transaction() if save_held else nullcontext():
            if save_held:
                self.store.set_setting(HELD_RELOG_SETTING, held)
                self.store.after_commit(lambda: setattr(self, "_held_relog_saved", held))
            self._save_reviewable_run(run, session_id)
        self.__dict__.setdefault("_saved_maps", {})[(run.started_at, run.seed)] = hash(repr(run))

    def _mark_saved(self) -> None:
        """Before the maps change: everything outside the pending queue is already in the database (read from it or saved by the loop
        or a command). This only counts what is missing (`_missing_maps`) and never skips a write."""
        now, saved = (self.tracker, self.tracker.version), self.__dict__.setdefault("_saved_maps", {})
        if now != self._marked_at:
            waiting, self._marked_at = self.__dict__.get("_unsaved", {}), now
            saved.update({key: hash(repr(run)) for run in self.tracker.runs[-2:]
                          if (key := (run.started_at, run.seed)) not in waiting})

    def _missing_maps(self) -> int:
        """Maps with pending writes. `_unsaved` alone cannot tell, because it includes the last two whether changed or not."""
        saved, waiting = self.__dict__.get("_saved_maps", {}), self.__dict__.get("_unsaved", {})
        missing = {key for key, (run, _) in waiting.items() if saved.get(key) != hash(repr(run))}
        returns = [late.back.run for late in self._late_reads if late.back is not None]  # The return is waiting for the database.
        return len(missing | {(run.started_at, run.seed) for run in returns})

    def _persist_waiting(self) -> None:
        """Saves any pending database writes now."""
        strategy = self._strategy
        if self.__dict__.get("_unsaved") or self._late_reads or (strategy is not None and strategy.changed):
            self._write_pending()

    def _retry_writes(self) -> None:
        """Loop iteration: once the post-failure interval has elapsed, retry pending writes without
        waiting for another game event."""
        if self.mono() >= self._next_write:
            self._persist_waiting()

    def _return_first(self) -> bool:
        """The daily backup waits for the return to be read (it blocks the loop), but with a limit, so someone who never opens
        the inventory in the Hideout still gets a backup."""
        now = self.mono()
        if not self.tracker.pending:
            self._pending_since = None
        elif self._pending_since is None:
            self._pending_since = now
        waits = self._pending_since is not None and now - self._pending_since < BACKUP_WAITS
        self._copy_waited |= waits
        return waits

    def _daily_backup(self, busy: bool) -> None:
        with getattr(self, "_db_time", nullcontext)():
            self._make_daily_backup(busy)

    def _make_daily_backup(self, busy: bool) -> None:
        """Daily database backup, with one log line per reason (retries every minute). If there is no space for it,
        notify the player, since the backup is the recovery option if the database goes bad."""
        self._copy_note(self._backup_job.tick(time.monotonic(), busy))

    def _copy_note(self, note: str | None) -> None:
        if not note or note == self.__dict__.get("_backup_note"):
            return
        self._backup_note = note
        self.log(note, show=False)
        if disk_full(self._backup_job.error):
            self._engine_guard.tell(DISK_FULL)

    def _quit(self) -> None:
        """Exit: closes and saves the open map even during a lock. Reports anything that failed to save."""
        asked = time.monotonic()
        self._engine_guard.run("contagem dos mapas por gravar", self._mark_saved)
        self._engine_guard.run("comando quit", self.tracker.close_session, datetime.now().astimezone())
        self._persist()
        self._persist_waiting()
        maps, reads = self._missing_maps(), len(self._late_reads)
        if maps or reads:
            self.log(f"Saída com {maps} mapa(s) e {reads} leitura(s) sem gravar no banco.", show=False)
        if maps:
            self.emit({"type": "error", **say("engine.error.quit_unsaved", maps=maps)})
        if self._copy_waited:
            self._engine_guard.run("cópia diária do banco", self._copy_on_quit, asked + QUIT_COPY_SECONDS)

    def _copy_on_quit(self, until: float) -> None:
        """The backup that was waiting for a return, with no loop to block. If a write is pending, a locked database would only delay it."""
        if self._unsaved or self._late_reads or self.store.db.in_transaction or time.monotonic() >= until:
            return self.log("Cópia diária do banco não feita ao fechar: o banco não gravou tudo a tempo.", show=False)
        self._copy_note(self._backup_job.last(until))


@dataclass(frozen=True)
class SyncProgress:
    added: int
    pending_icons: int


def daily_thread(sync: Callable[[], int | SyncProgress], label: str, log: Callable[[str], None], *,
                 retry_delays: tuple[int, ...] = ()) -> threading.Event:
    """Sync now, then daily. Track catalog failures and retries for pending icons independently."""
    stop = threading.Event()

    def run() -> None:
        failures = pending_retries = 0
        while not stop.is_set():
            try:
                result = sync()
                added = result.added if isinstance(result, SyncProgress) else result
                if added:
                    log(f"{label}: {added} novos.")
            except (OSError, ValueError, KeyError, TypeError) as error:
                failures += 1
                log(f"{label} indisponível ({type(error).__name__}); mantendo o cache.")
            except Exception as error:  # noqa: BLE001 - Log the unexpected error with its stack trace and keep the thread running (F8).
                failures += 1
                log(f"{label}: erro inesperado ({type(error).__name__}).\n{stack(error)}")
            else:
                failures = 0
                if isinstance(result, SyncProgress) and result.pending_icons:
                    pending_retries += 1
                    log(f"{label}: Ícones monetários pendentes ({result.pending_icons}).")
                else:
                    pending_retries = 0
            retries = failures or pending_retries
            stop.wait(retry_delays[retries - 1] if 0 < retries <= len(retry_delays) else 24 * 3600)

    threading.Thread(target=run, name=label, daemon=True).start()
    return stop


class Dropped:
    """Discarded overlay lines, by reason. Only log the count (the first and every hundredth), never the contents,
    which could include the player's session name, price, or path."""

    def __init__(self) -> None:
        self.counts: dict[str, int] = {}

    def __call__(self, why: str) -> None:
        count = self.counts[why] = self.counts.get(why, 0) + 1
        if count == 1 or count % 100 == 0:
            _LOG.warning("Linha do overlay descartada: %s (%d até agora).", why, count)


def pipe_lines(read: Callable[[], bytes], dropped: Callable[[str], None] = lambda why: None) -> Iterator[bytes]:
    """Lines (without line endings) returned by `read` in chunks until it returns empty. The last line can lack a line ending.
    A line longer than `MAX_LINE_BYTES` is discarded in full without saving it, and the next line is returned normally."""
    line, dropping = bytearray(), False
    while chunk := read():
        *ends, rest = chunk.split(b"\n")
        for end in ends:
            if not dropping and len(line) + len(end) <= MAX_LINE_BYTES:
                yield bytes(line + end)
            else:
                dropped(TOO_BIG)
            line.clear()
            dropping = False
        dropping = dropping or len(line) + len(rest) > MAX_LINE_BYTES
        if dropping:
            line.clear()
        else:
            line += rest
    if dropping:
        dropped(TOO_BIG)
    if line:
        yield bytes(line)


def _stdin_lines(dropped: Callable[[str], None]) -> Iterator[bytes]:
    """Stdin lines read directly from the descriptor (`os.read`). Avoid `sys.stdin.buffer` because it holds a lock during
    a blocking read, and Python crashes the process (0xC0000005) if that lock is still held at exit,
    as it always is with Electron's pipe open (G4)."""
    try:
        fd = sys.stdin.fileno()
    except (AttributeError, OSError, ValueError):  # No stdin, or stdin without a descriptor. Nothing to listen to.
        return
    yield from pipe_lines(lambda: os.read(fd, READ_BYTES), dropped)


def stdin_reader(commands: queue.Queue, stream: Iterable[bytes | str] | None = None) -> None:
    """Overlay commands, one JSON per line. Ignore a line that is not a JSON object or is nested too deeply to read.
    If the pipe closes or reading fails permanently, the engine receives `quit`, so it never stays alive without listening
    to the overlay (F8)."""
    dropped = Dropped()
    try:
        for raw in stream if stream is not None else _stdin_lines(dropped):
            if not raw.strip():
                continue
            try:
                message = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
            except (ValueError, RecursionError):  # Invalid UTF-8 or JSON, or too deeply nested. Only this line is affected.
                dropped(NOT_JSON)
                continue
            if isinstance(message, dict):
                commands.put(message)
            else:
                dropped(NOT_OBJECT)
    finally:
        commands.put({"cmd": "quit"})  # The overlay closed the pipe, or reading from the pipe failed.
