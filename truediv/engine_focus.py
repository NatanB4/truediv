"""Return from a map with the game unfocused. Wait for focus without keypresses or a time limit.

User decision (2026-11-27): capture does not give up after 3 s. Waiting runs in the engine loop
(log, commands, and state continue) and ends in four ways:
- Focus returns with the inventory closed. Follow the normal capture path (`_capture_return`).
- The passive reader reads the return (the player opened inventory).
- The player leaves the Hideout (new area in Client.txt): `failed` with `left_hideout`.
- The game closes (the process disappears): `failed` with `game_closed`.
While waiting, `state.capture` stays in phase `waiting` (`reason` = `game_unfocused`).
"""

from dataclasses import dataclass
from datetime import datetime
import time

from truediv.messages import message_text
from truediv import capture_status as status
from truediv.layout import inventory_is_open
from truediv.log_watcher import HideoutArrival
from truediv.windows_capture import WindowsInventory

# Return while the game is unfocused. Wait without a time limit (user decision, 2026-11-27) and check
# at this interval whether the game process still exists.
ALIVE_CHECK_SECONDS = 1.0


@dataclass
class _FocusWait:
    """Map return waiting for the game to regain focus. Sends no keypresses in the meantime."""

    arrival: HideoutArrival
    desktop: WindowsInventory
    ours: bool = False  # The grid TrueDiv opened may still be open.
    next_alive: float = 0.0


class FocusWaitMixin:
    """The part of `Engine` that waits for game focus on return. Uses attributes from `CaptureMixin`."""

    _focus_wait: _FocusWait | None = None

    def _wait_focus(self, arrival: HideoutArrival, desktop: WindowsInventory, ours: bool = False) -> None:
        """Game unfocused on return. Wait for focus without keypresses or a time limit."""
        self._focus_wait = _FocusWait(arrival, desktop, ours)
        at = datetime.now().astimezone()
        self.log(message_text("engine.capture.focus_wait"))
        record = status.attempt_record(at, "return", reason=status.GAME_UNFOCUSED, base_id=self.tracker.entry_base_ref,
                                       base_at=self.tracker.entry_base_at)
        self._log_focus_event(desktop, "wait", record)
        self._set_capture("waiting", at, reason=status.GAME_UNFOCUSED, base_at=self.tracker.entry_base_at)

    def _log_focus_event(self, desktop: WindowsInventory, event: str, record: dict) -> None:
        query = getattr(desktop, "foreground_exe", None)
        self._log_attempt({**record, "event": event, "foreground_exe": query() if query is not None else None})

    def _finish_focus_wait(self) -> None:
        wait, self._focus_wait = self._focus_wait, None
        if wait is not None:
            at = status._iso(datetime.now().astimezone())
            self._log_focus_event(wait.desktop, "wait_end", {"at": at, "trigger": "return"})

    def _focus_tick(self, desktop: WindowsInventory) -> None:
        """One step in waiting for focus (in the engine loop, which continues reading the log and commands).

        Cancel if the player leaves the Hideout or the game closes. Finish without capture if passive
        reading already read the return (the player opened inventory). With focus restored and the
        inventory closed, follow the normal capture path."""
        wait = self._focus_wait
        pid = wait.arrival.pid
        if self.tail.poll() is not wait.arrival:
            self._finish_focus_wait()
            self._return_interrupted()
            return
        now = time.monotonic()
        if now >= wait.next_alive:
            wait.next_alive = now + ALIVE_CHECK_SECONDS
            if not getattr(desktop, "game_alive", lambda pid: True)(pid):
                self._finish_focus_wait()
                self.log(message_text("engine.capture.focus_closed"))
                self._return_failed(status.GAME_CLOSED)
                return
        if wait.ours:
            # The open grid is the one TrueDiv opened, so passive reading does not substitute for capture. With focus restored,
            # resumed capture reads and closes only that grid. The engine keeps watching (return evidence, engine_proof.py).
            self._watch(now, True)
            if desktop.focused_window(pid):
                self._finish_focus_wait()
                self._capture_return(wait.arrival, desktop, True)
            return
        self._passive_check(desktop)  # Only reads with the game focused and the inventory opened by the player.
        if not self.tracker.pending or self.tracker.has_complete_held_return:
            self._finish_focus_wait()  # Passive reading read the return, so there is nothing to capture.
            return
        window = desktop.focused_window(pid)
        if not window or inventory_is_open(desktop.grab_grid(window)):
            return  # The player opened inventory. Passive reading reads it when it settles.
        self._finish_focus_wait()
        self._capture_return(wait.arrival, desktop, False)
