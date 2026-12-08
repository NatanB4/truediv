"""Engine state for startup checks (W6) and the engine-stopped or log-inaccessible notice (L16).

All data comes from passive sources: Client.txt itself (path, whether it opens, when it grew, and PID of
the client writing it) and an OS query to check whether the PID is still alive. Nothing reads game memory.
"""

from __future__ import annotations

from datetime import datetime
import time

from truediv import game_access
from truediv.messages import message_text, say
from truediv.log_watcher import ClientTail, is_hideout
from truediv.screen_doctor import ScreenDoctor
from truediv.windows_capture import inventory_vk

_ALIVE_TTL = 5.0  # Seconds between OS queries about the game process.


def _iso(at: datetime | None) -> str | None:
    return at.isoformat() if at else None


class Health:
    """Builds `state.health`. Tests can inject `alive`."""

    def __init__(self, tail: ClientTail, offline: bool, alive=None, clock=time.monotonic):
        self.tail, self.offline, self.clock = tail, offline, clock
        self.alive = self._logged_process_alive if alive is None else alive
        self.inventory_key: str | None = None  # Player-confirmed key (None: unconfirmed).
        self.doctor = ScreenDoctor()  # Why the engine cannot see the game (screen_doctor.py).
        self._game: tuple[int | None, float, bool | None] = (None, -_ALIVE_TTL, None)
        self._seen_alive: int | None = None

    def _logged_process_alive(self, pid: int | None) -> bool | None:
        return game_access.process_alive(pid, logged_at=self.tail.watcher.last_at,
                                         seen_alive=pid is not None and pid == self._seen_alive)

    def _game_running(self, pid: int | None) -> bool | None:
        last_pid, at, running = self._game
        now = self.clock()
        if pid != last_pid or now - at >= _ALIVE_TTL:
            if pid != last_pid:
                self._seen_alive = None
            running = self.alive(pid)
            if running is True:
                self._seen_alive = pid
            self._game = (pid, now, running)
        return running

    @property
    def game_running(self) -> bool | None:
        return self._game_running(self.tail.watcher.pid)

    def game_exited(self) -> bool:
        """Confirmed exit of a client observed running. An inconclusive query does not end the map."""
        pid = self.tail.watcher.pid
        if pid is not None and self.game_running is False and pid == self._seen_alive:
            self._seen_alive = None
            return True
        return False

    def payload(self) -> dict:
        tail = self.tail
        pid = tail.watcher.pid
        return {
            "log": {
                "path": str(tail.path),
                "status": tail.status,
                "ok": tail.status == "reading",
                "since": _iso(tail.since),
                "last_data_at": _iso(tail.last_data_at),
                # Log timestamps replaced by engine timestamps, and Windows clock jumps (log_clock.py).
                "times_fixed": tail.times.fixed,
                "clock_jumps": tail.times.jumps,
            },
            "game": {"pid": pid, "running": self.game_running},
            "inventory_key": {"key": self.inventory_key, "confirmed": self.inventory_key is not None},
            "offline": self.offline,
            "screen": self.doctor.payload(),
        }

    def see(self, guard, desktop, window: int, frame) -> None:
        """Passive reading frame. Only valid when this game process wrote the Hideout entry. After the game reopens,
        the engine still assumes it is in the Hideout, and the black screen is its startup. Errors here never interrupt the reading."""
        watcher = self.tail.watcher
        if watcher.loaded and watcher.area and is_hideout(watcher.area[0]):
            guard.run("verificação da tela", self.doctor.frame, desktop, window, frame)

    def check_screen(self) -> None:
        """Loop iteration: the screen notice ends with the game (query the process only when there is a notice)."""
        pid = self.tail.watcher.pid
        self.doctor.check(pid, self._game_running(pid) if self.doctor.problem else None)


class InventoryKeyMixin:
    """The part of `Engine` for the inventory key (L1). Uses `store`, `health`, `_desktop`, `emit`, `log`, and `publish`."""

    def _apply_inventory_key(self) -> None:
        """Capture gets only the key the player confirmed. Without confirmation, nothing is sent."""
        set_key = getattr(self._desktop, "set_key", None)
        if set_key:
            set_key(self.health.inventory_key)

    def set_inventory_key(self, key: object, confirmed: object) -> None:
        """Settings command: saves the key only with player confirmation. None disables keypresses."""
        if key is None or confirmed is not True:
            name = None
        elif inventory_vk(key) is None:
            self.emit({"type": "error", **say("engine.capture.key_not_allowed")})
            return
        else:
            name = str(key).strip().upper()
        self.store.set_setting("inventory_key", name)
        self.health.inventory_key = name
        self._apply_inventory_key()
        if name is not None:
            self._unconfirmed_returns = 0
        self.log(message_text("engine.capture.key_confirmed", key=name) if name else message_text("engine.capture.key_disabled"))
        self.publish(force=True)
