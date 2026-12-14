"""Area, login and death events from PoE 2 Client.txt, read incrementally.

In every client language, area, scene, and loading lines are fixed in English. Death lines are
translated (phrases in `truediv/log_phrases.py`)."""

from collections import deque
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
import logging
from os import fstat
import re
from pathlib import Path
import time
from typing import Callable

from truediv.area_classification import AreaKind, classify_area, is_town as is_town
from truediv.log_clock import LogClock
from truediv.log_phrases import death_name

_LOG = logging.getLogger(__name__)


_CLIENT = re.compile(r'^([0-9/]+ [0-9:]+) \d+ \w+ \[\w+ Client (\d+)\] (.*)$')
_AREA = re.compile(r'Generating level (\d+) area "([^"]+)" with seed (\d+)$')
_SCENE = re.compile(r'\[SCENE\] Set Source \[(.+)\]$')
_LOADED = re.compile(r'\[LOADING SCREEN\] \((.+)\) Duration = (\d+(?:\.\d+)?) seconds$')
_LOGIN = re.compile(r'Connected to [a-z0-9-]+\.login\.pathofexile2\.com in [0-9]+ms\.')


def is_map(area: str) -> bool:
    return classify_area(area) is AreaKind.MAP


def is_hideout(area: str) -> bool:
    return classify_area(area) is AreaKind.HIDEOUT


def is_subarea(area: str) -> bool:
    return classify_area(area) is AreaKind.SUBAREA


def stays_inside(instance: tuple[str, int] | None, area: str, seed: int) -> bool:
    """Moving from map `instance` to `area` stays in that instance when entering the same map again (returning
    from a subarea, respawning after death, or reopening the game on the map) or one of its subareas."""
    return instance is not None and ((area, seed) == instance or is_subarea(area))


@dataclass(frozen=True)
class AreaGenerated:
    """The game started loading an area. The previous area ended here."""

    at: datetime
    area: str
    seed: int
    # Area level ("Generating level 79 ..."): the map level in maps. The Hideout is always 65.
    level: int | None = None


@dataclass(frozen=True)
class AreaLoaded:
    """Area loading finished and the character is in the area."""

    at: datetime
    area: str
    seed: int
    # Loading screen duration logged by the game itself ("Duration = 9.65 seconds").
    loading_seconds: float | None = None


@dataclass(frozen=True)
class Death:
    at: datetime
    name: str


@dataclass(frozen=True)
class GameExited:
    """Client exit detected by the OS or by a PID change in the log."""

    at: datetime


@dataclass(frozen=True)
class LoginConnected:
    """The client connected to the login server."""

    at: datetime
    logged_at: datetime | None = None  # Original Client.txt time, even when LogClock adjusts at.


LogEvent = AreaGenerated | AreaLoaded | Death | GameExited | LoginConnected


@dataclass(frozen=True)
class HideoutArrival:
    pid: int
    map_area: str
    map_seed: int


class ArrivalEnd(StrEnum):
    AREA_GENERATED = "area_generated"
    PID_CHANGED = "pid_changed"
    LOG_REBUILD = "log_rebuild"


def _timestamp(text: str) -> datetime:
    # The log records local time without a time zone. astimezone() attaches the local zone.
    return datetime.strptime(text, "%Y/%m/%d %H:%M:%S").astimezone()


ENTRIES_KEPT = 32  # Saved map entries (most recent).
MAX_LOADING_SECONDS = 900.0  # A loading screen longer than this indicates a damaged line, so no measurement.
MAX_INTEGER = 2**63 - 1  # Largest integer the database can store. A seed or level above it indicates a damaged line.


def _loading(text: str) -> float | None:
    seconds = float(text)
    return seconds if seconds <= MAX_LOADING_SECONDS else None


class AreaWatcher:
    def __init__(self) -> None:
        self.pid = None
        self.area = None
        self.scene = None
        self.loaded = False
        self.loaded_at: datetime | None = None
        self.map_origin = None
        self.arrival: HideoutArrival | None = None
        # Map whose instance contains the current area (the map itself or the parent of a subarea). None outside it.
        self.instance: tuple[str, int] | None = None
        self._entering = False  # The loading area is a map entry from outside its instance.
        # Map entries (time, area, seed) seen in this game process, including in the history read on
        # startup, and time of the first line read to show how far back that history goes.
        self.entries: deque[tuple[datetime, str, int]] = deque(maxlen=ENTRIES_KEPT)
        self.first_at: datetime | None = None
        self.last_at: datetime | None = None  # Timestamp of the client's last line.

    def entries_in(self, shift: timedelta, now: datetime) -> list[tuple[datetime, str, int]]:
        """Historical map entries on the timeline of a map opened before a clock jump (`now`: current time
        on that timeline). Entries from before the clock moved backward are excluded because their timestamps exceed a later
        line's timestamp or would be in the future."""
        found, limit = [], self.last_at
        for at, area, seed in reversed(self.entries):
            if at - shift > now or (limit is not None and at > limit):
                break
            found.append((at - shift, area, seed))
            limit = at
        return found[::-1]

    def feed(self, line: str) -> LogEvent | None:
        client = _CLIENT.fullmatch(line)
        if client is None:
            return None
        try:
            at = _timestamp(client[1])
        except ValueError:  # Impossible timestamp (damaged line or cut in half). Ignore the line.
            return None
        pid, message = int(client[2]), client[3]
        if pid != self.pid:
            self.__init__()
            self.pid = pid
        self.first_at, self.last_at = self.first_at or at, at

        if _LOGIN.fullmatch(message):
            return LoginConnected(at, logged_at=at)

        area = _AREA.fullmatch(message)
        if area is not None and max(int(area[1]), int(area[3])) > MAX_INTEGER:
            return None  # Damaged line. The map could not be saved to the database.
        if area is not None:
            origin = self.instance if self.loaded else None  # Where the player left from: the map or the subarea's parent map.
            self.area = (area[2], int(area[3]))
            self.scene = None
            self.loaded = False
            self.loaded_at = None
            self.arrival = None
            self.map_origin = origin
            self._entering = is_map(self.area[0]) and origin != self.area
            self.instance = self.area if is_map(self.area[0]) else origin if stays_inside(origin, *self.area) else None
            return AreaGenerated(at, *self.area, int(area[1]))

        scene = _SCENE.fullmatch(message)
        if scene is not None:
            # Scene names pair up loading lines. Only an area line changes the area.
            self.scene = scene[1]
            return None

        name = death_name(message)  # The only line that changes with the client language (log_phrases.py).
        if name is not None:
            return Death(at, name)

        loaded = _LOADED.fullmatch(message)
        if self.area is None or self.loaded or loaded is None or loaded[1] != self.scene:
            return None
        self.loaded = True
        self.loaded_at = at
        if self.map_origin and is_hideout(self.area[0]):
            self.arrival = HideoutArrival(pid, *self.map_origin)
        if self._entering:
            self.entries.append((at, *self.area))
        return AreaLoaded(at, *self.area, _loading(loaded[2]))


REPLAY_MAX_BYTES = 256 * 1024  # Large recreated files only reconstruct state over this recent window.
STARTUP_MAX_BYTES = 8 * 1024 * 1024  # A quiet Hideout can have several megabytes of chat after the last area line.
_HEAD_BYTES = 64


class ClientTail:
    """Reads only new bytes and retains incomplete lines between polls.

    History read at startup only reconstructs state, without generating events. The log may disappear, get
    locked, or be truncated or recreated with the game open. Failure becomes `status` (for the overlay) instead of
    an exception. A small recreated file is read from the beginning without clearing the current transition
    (e.g. the player left the map, the log was recreated, and the Hideout return arrives). Live event timestamps go
    through `LogClock` so an implausible log time or a clock jump cannot distort map time. With `live=False`, callers
    can replay a historical file by appending its lines in order.
    """

    def __init__(self, path: Path, clock: Callable[[], datetime] | None = None,
                 mono: Callable[[], float] = time.monotonic, *, live: bool = False) -> None:
        self.path = path
        self.clock = clock or (lambda: datetime.now().astimezone())
        self.times = LogClock(self.clock, mono, live=live)
        self.watcher = AreaWatcher()
        self.arrival_ended_by: ArrivalEnd | None = None
        self.offset = 0
        self.identity = None
        self.head = b""
        self.partial = b""
        self.events: list[LogEvent] = []
        self.ready = False  # The file has been read once (at startup).
        self.status = "waiting"  # reading | missing | denied | error | waiting
        self.since = self.clock()  # When the current status began.
        self.last_data_at: datetime | None = None  # Last time new bytes arrived in the current file.
        self.bad_lines: dict[str, int] = {}  # Lines the reader could not handle, by error type.
        self.poll(initial=True)

    def _set_status(self, status: str) -> None:
        if status != self.status:
            self.status, self.since = status, self.clock()

    def poll(self, *, initial: bool = False) -> HideoutArrival | None:
        try:
            self._poll(initial=initial or not self.ready)
        except OSError as error:
            self._set_status("missing" if isinstance(error, FileNotFoundError)
                             else "denied" if isinstance(error, PermissionError) else "error")
            return self.watcher.arrival  # A transient failure does not clear the current return.
        self._set_status("reading")
        return self.watcher.arrival

    def _poll(self, *, initial: bool) -> None:
        self.times.tick()
        previous_pid, previous_at = self.watcher.pid, self.watcher.last_at
        previous_arrival = self.watcher.arrival
        with self.path.open("rb") as stream:
            stat = fstat(stream.fileno())
            identity = (stat.st_dev, stat.st_ino)
            head = stream.read(len(self.head)) if self.head else b""
            reset = not initial and (self.identity != identity or stat.st_size < self.offset or head != self.head)
            rebuild = initial or (reset and stat.st_size > REPLAY_MAX_BYTES)
            if rebuild:
                self.watcher = AreaWatcher()
                self.partial = b""
                limit = STARTUP_MAX_BYTES if initial else REPLAY_MAX_BYTES
                start = max(0, stat.st_size - limit)
                if start:
                    stream.seek(start - 1)
                    if stream.read(1) != b"\n":
                        stream.readline(limit)  # Skip a partial first line without reading beyond the snapshot.
                else:
                    stream.seek(0)
                self.offset = stream.tell()
            elif reset:  # Truncated or recreated. Read from the beginning and preserve transition state.
                self.partial = b""
                self.offset = 0
            if rebuild or reset:
                self.identity = identity
                stream.seek(0)
                self.head = stream.read(min(_HEAD_BYTES, stat.st_size))
            elif len(self.head) < _HEAD_BYTES and stat.st_size > len(self.head):
                stream.seek(0)
                self.head = stream.read(min(_HEAD_BYTES, stat.st_size))
            stream.seek(self.offset)
            data = stream.read(stat.st_size - self.offset)
            self.offset = stream.tell()
        self.ready = True
        if data:
            self.last_data_at = self.clock()
        elif rebuild or reset:
            self.last_data_at = None
        *lines, self.partial = (self.partial + data).split(b"\n")
        for line in lines:
            pid, last_at = self.watcher.pid, self.watcher.last_at
            arrival = self.watcher.arrival
            try:
                event = self.watcher.feed(line.rstrip(b"\r").decode("utf-8", errors="replace"))
            except Exception as error:  # noqa: BLE001 - Log the stack trace (F8), skip the line, and keep tailing.
                self._bad_line(error)
                continue
            if not rebuild:  # History only reconstructs state, without producing area events.
                self._pid_change(pid, last_at)
                if arrival is not None and self.watcher.arrival is None:
                    self.arrival_ended_by = (ArrivalEnd.PID_CHANGED if pid != self.watcher.pid
                                             else ArrivalEnd.AREA_GENERATED)
                if event is not None:
                    self.events.append(replace(event, at=self.times.fix(event.at, reread=reset)))
        self.times.read()
        if rebuild:
            self.watcher.arrival = None
            if previous_arrival is not None:
                self.arrival_ended_by = (ArrivalEnd.PID_CHANGED if self.watcher.pid not in (None, previous_pid)
                                         else ArrivalEnd.LOG_REBUILD)
            self.events.clear()
            self._pid_change(previous_pid, previous_at)
            self.times.history(self.watcher.last_at)

    def _pid_change(self, previous: int | None, last_at: datetime | None) -> None:
        if last_at is not None and self.watcher.pid is not None and previous != self.watcher.pid:
            self.events.append(GameExited(self.times.fix(last_at, reread=True)))

    def _bad_line(self, error: Exception) -> None:
        """A line the log reader could not process. Logs a traceback for the first occurrence of each error
        type. Later occurrences only increment a count (one count line every 100) to avoid filling the log."""
        kind = type(error).__name__
        count = self.bad_lines[kind] = self.bad_lines.get(kind, 0) + 1
        if count == 1:
            _LOG.error("Linha do Client.txt ignorada por erro inesperado no leitor do log.", exc_info=error)
        elif count % 100 == 0:
            _LOG.error("Linhas do Client.txt ignoradas por %s: %d até agora.", kind, count)

    def drain(self) -> list[LogEvent]:
        events, self.events = self.events, []
        return events
