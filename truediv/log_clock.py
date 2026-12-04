"""Live Client.txt event timestamps guarded against implausible log times and clock jumps (M2 from engine QA).

A line dated 2020 (or 2099) used to turn into years of map time and permanently distort session Div/h. A
Windows clock adjustment in the middle of a map did the same. Two safeguards:

- **Clock jump** (daylight saving time, internet synchronization, motherboard battery): Windows time moves alongside
  the monotonic clock. When their movement diverges by more than `JUMP` between reads, add the difference to `shift`.
  Until the open map ends, it stays on the timeline where it began (Windows time − `shift`), so
  its elapsed time and window do not absorb the jump. The next map starts on the new time (`release`). Save the jump
  with the map so the same map can be recognized and continue on its timeline after app restart (`resume`).
- **Implausible time on a line:** the game writes local time when the event occurs, and the engine reads it immediately afterward.
  A live line outside this window (older than the last read or in the future) is rejected in favor of engine time. The stricter rule applies
  only after the first current line. Until then (just-recreated log, history from another day), reject only future times
  and those older than the history already read. A line from a recreated file reread from the beginning may be old.

Timestamps from history read at startup do not pass through here because they do not produce events.
"""

from datetime import datetime, timedelta
import logging
from typing import Callable

JUMP = timedelta(seconds=20)  # Subsecond adjustments from internet synchronization do not count as jumps.
LATE = timedelta(minutes=2)  # Allowed delay between the game writing and the engine reading, on top of the time without a read.
FUTURE = timedelta(minutes=2)
_ZERO = timedelta(0)
_LOG = logging.getLogger(__name__)


class LogClock:
    def __init__(self, wall: Callable[[], datetime], mono: Callable[[], float]) -> None:
        self.wall, self.mono = wall, mono
        self.shift = _ZERO  # Windows time − open map timeline.
        self.jumps = 0
        self.fixed = 0  # Log timestamps replaced by engine time.
        self._wall, self._mono = wall(), mono()
        self._unread = _ZERO  # How long the log went unread. A line can be up to this old.
        self._read_at = self._mono
        self._floor: datetime | None = None  # Latest timestamp from history.
        self._floor_shift = _ZERO
        self._last: datetime | None = None  # Last accepted timestamp.
        self._last_mono = self._mono
        self._strict = False  # A current line has been seen, so the log and Windows clock are in sync.
        self._doubt = False  # The last accepted timestamp could not be verified.

    def now(self) -> datetime:
        """Now, on the open map's timeline."""
        return self.wall() - self.shift

    def tick(self) -> None:
        """Before each log read, measures the clock jump since the previous one."""
        wall, mono = self.wall(), self.mono()
        jump = (wall - self._wall) - timedelta(seconds=mono - self._mono)
        self._wall, self._mono, self._unread = wall, mono, timedelta(seconds=mono - self._read_at)
        if abs(jump) > JUMP:
            self.shift += jump
            self.jumps += 1
            _LOG.warning("O relógio do Windows saltou %.0f s: o mapa aberto segue na hora em que começou.", jump.total_seconds())

    def read(self) -> None:
        """After a successful log read."""
        self._read_at = self._mono

    def history(self, last: datetime | None) -> None:
        """Latest timestamp in history loaded at startup (no events)."""
        if last is not None and last <= self.wall() + FUTURE:
            self._floor = last

    def release(self) -> timedelta:
        """A new map starts (or no map is open). Use Windows time from here on. Returns the jump."""
        shift, self.shift = self.shift, _ZERO
        if self._last is not None:
            self._last += shift
        if self._floor is not None:
            self._floor += self._floor_shift
        self._floor_shift = _ZERO
        return shift

    def resume(self, shift: timedelta) -> None:
        """Engine reopened. The last map started before a clock jump and remains on its timeline."""
        self.shift = shift
        if self._floor is not None:  # History timestamps use Windows time.
            self._floor, self._floor_shift = self._floor - shift, shift

    def fix(self, at: datetime, reread: bool = False) -> datetime:
        """Live event timestamp on the open map's timeline. `reread`: file was reread from the beginning."""
        now, at = self.now(), at - self.shift
        if now - self._unread - LATE <= at <= now + FUTURE:
            at = self._checked(at)
        elif self._strict and not reread:
            at = self._absurd(at, now)
        else:
            low = self._last or self._floor
            if at > now + FUTURE or (low is not None and at < low - LATE):
                at = self._absurd(at, now if self._last is None else min(now, self._elapsed()))
            elif not reread:
                self._doubt = True
        self._last = at if self._last is None else max(at, self._last)  # Time never goes backward.
        self._last_mono = self._mono
        return self._last

    def _elapsed(self) -> datetime:
        return self._last + timedelta(seconds=self._mono - self._last_mono)

    def _checked(self, at: datetime) -> datetime:
        """Current line. If the previous line could not be checked and lagged behind, that line was wrong. The map
        continues from where it was placed, using the time that actually elapsed."""
        if self._doubt and not self._strict and self._last is not None:
            real = self._elapsed()
            if at - real > LATE:
                self.shift += at - real
                self._count(self._last)
                at = real
        self._strict, self._doubt = True, False
        return at

    def _absurd(self, at: datetime, instead: datetime) -> datetime:
        self._count(at)
        return instead

    def _count(self, at: datetime) -> None:
        self.fixed += 1
        if self.fixed == 1 or self.fixed % 100 == 0:
            _LOG.warning("Hora fora do esperado no Client.txt (%s): usada a hora do motor (%d até agora).",
                         at.isoformat(timespec="seconds"), self.fixed)
