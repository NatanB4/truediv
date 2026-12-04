"""Unexpected engine error (F8 from the 28/11 audit): log the type and traceback and keep the engine running.

Previously, any unexpected exception in a command, a main loop iteration, or a thread
brought the engine down (or silently killed the thread). On restart, the current map entry showed as
unread, and a full disk sent the engine into a crash loop. Now:
- `Guard.run` guards one engine step (a command or loop phase). Errors go to truediv.log with the
  type and traceback, and the UI receives a generic message on the existing channel (`{"type": "error"}`) or the
  disk-full message. The same error in the same place (the loop runs every 50 ms) is logged again only after
  `REPEAT_SECONDS`, with a repeat count. Every caught error leaves a traceback in the log. Database or
  disk problems (locked, full, inaccessible, or unreadable) are reported by their proper names (`db_trouble.py`).
- `keep_running` does the same for one pass through a thread's loop. The error is logged with its traceback, and the thread
  continues to the next pass without dying and leaving the feature stopped forever.
- `route_logging` routes modules' `logging` warnings (feeds, threads) to truediv.log through the engine
  queue (threads do not write to protocol stdout), and `install_thread_hook` logs the traceback of
  any thread that still dies.
"""

from collections.abc import Callable
from datetime import datetime
import logging
from pathlib import Path
import threading
import time
import traceback

from truediv.messages import MessageText, message_text
from truediv.db_trouble import Trouble, classify, disk_full  # noqa: F401 - Re-export `disk_full`.

_LOG = logging.getLogger(__name__)

GENERIC = message_text("engine.error.unexpected")
COMMAND_FAILED = message_text("engine.command.failed")
DISK_FULL = message_text("engine.error.disk_full")
DB_BUSY = message_text("engine.error.db_busy")
COMMAND_BUSY = message_text("engine.command.db_busy")
DB_UNAVAILABLE = message_text("engine.error.db_unavailable")
DB_CORRUPT = message_text("engine.error.db_corrupt")
SHARED = (DISK_FULL, DB_BUSY, DB_UNAVAILABLE, DB_CORRUPT)  # The same problem observed in several places.
REPEAT_SECONDS = 60.0


def stack(error: BaseException) -> str:
    return "".join(traceback.format_exception(error)).rstrip()


def note(db_path: Path, text: str) -> None:
    """Appends a line to the local log when no engine is available to log it."""
    try:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with (db_path.parent / "truediv.log").open("a", encoding="utf-8") as stream:
            stream.write(f"{datetime.now().astimezone():%Y-%m-%d %H:%M:%S%z} {text}\n")
    except OSError:
        return  # Logging failure must not hide the command exception.


def validation_message(error: ValueError, fallback: MessageText, log: Callable) -> MessageText:
    """Shows explicit engine validation errors and keeps all other details in the local log."""
    text = error.args[0] if error.args else None
    if isinstance(text, MessageText):
        return text
    log(f"{fallback}\n{stack(error)}", show=False)
    return fallback


def message_for(error: BaseException, message: MessageText, *, command: bool = False) -> MessageText:
    """The reason displayed in the UI: disk full or database locked, inaccessible, or unreadable. Otherwise, `message`.
    A player command (`command`) is rejected before making changes if the database is locked (`engine_commands`)."""
    kind = classify(error)
    if kind is Trouble.FULL or disk_full(error):
        return DISK_FULL
    if kind is Trouble.BUSY:
        return COMMAND_BUSY if command else DB_BUSY
    if kind is Trouble.CORRUPT:
        return DB_CORRUPT
    return DB_UNAVAILABLE if kind is Trouble.UNAVAILABLE and not command else message


class Guard:
    """One per engine. `log` writes to truediv.log, and `notify` sends the message to the UI."""

    def __init__(self, log: Callable[[str], None], notify: Callable[[MessageText], None],
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._log, self._notify, self._clock = log, notify, clock
        self._seen: dict[tuple[str, str], tuple[float, int]] = {}  # (location, type) -> (next log time, repeat count)
        self._told: dict[str, float] = {}  # Database warning -> time until it can repeat.
        self.telling = False  # The database warning going out now is independent of the command currently being handled.

    def report(self, where: str, error: BaseException, message: MessageText = GENERIC, *, every: bool = False,
               command: bool = False) -> None:
        """`every`: logs and notifies every time (player commands always get a response). Without it, the same error
        at the same location repeats only after `REPEAT_SECONDS` (phases of the 50 ms loop)."""
        key, now = (where, type(error).__name__), self._clock()
        due, repeats = self._seen.get(key, (0.0, 0))
        if now < due and not every:
            self._seen[key] = (due, repeats + 1)
            return
        self._seen[key] = (now + REPEAT_SECONDS, 0)
        again = f" (repetiu {repeats}x desde o último registro)" if repeats else ""
        self._log(f"Erro inesperado em {where}: {type(error).__name__}{again}\n{stack(error)}")
        text = message_for(error, message, command=command)
        if every or text not in SHARED:
            self._notify(text)
        else:
            self.tell(text)

    def tell(self, text: MessageText) -> None:
        """Database or disk warning, at most one per `REPEAT_SECONDS`. The same lock is found in several
        places (UI, reading, map, cost), but the player sees one problem."""
        now = self._clock()
        if now >= self._told.get(text, 0.0):
            self._told[text] = now + REPEAT_SECONDS
            self.telling = True
            try:
                self._notify(text)
            finally:
                self.telling = False

    def settled(self) -> None:
        """The database problem cleared. The next one is reported immediately."""
        self._told.clear()

    def run(self, where: str, step: Callable, *args, message: MessageText = GENERIC, default=None, every: bool = False,
            command: bool = False):
        """`step(*args)`. An unexpected error goes to `report` and returns `default`."""
        try:
            return step(*args)
        except Exception as error:  # noqa: BLE001 - Log the exception type and stack trace (F8) and keep the engine running.
            self.report(where, error, message, every=every, command=command)
            return default


def keep_running(step: Callable[[], object], name: str) -> None:
    """One pass through a thread's loop. Log an unexpected error with its traceback and keep looping."""
    try:
        step()
    except Exception:  # noqa: BLE001 - Log the stack trace (logging.exception) and keep the thread running.
        _LOG.exception("%s: erro inesperado; tenta de novo na próxima volta.", name)


class _QueueHandler(logging.Handler):
    """`logging` warnings → text (with traceback, if any) in the queue the engine loop writes to the log."""

    sink: Callable[[str], None] | None = None

    def emit(self, record: logging.LogRecord) -> None:
        sink = self.sink
        if sink is None:
            return
        try:
            sink(self.format(record))
        except Exception:  # noqa: BLE001 - Logging itself failed. Fall back to standard logging.
            self.handleError(record)


_HANDLER = _QueueHandler(logging.WARNING)
_HANDLER.setFormatter(logging.Formatter("%(name)s: %(message)s"))


def route_logging(sink: Callable[[str], None]) -> None:
    """Warnings (WARNING and above) from `truediv.*` modules go to `sink`. Calling again only changes the destination."""
    _HANDLER.sink = sink
    logger = logging.getLogger("truediv")
    if _HANDLER not in logger.handlers:
        logger.addHandler(_HANDLER)


def install_thread_hook() -> None:
    """A thread dying from an unexpected error leaves its traceback in the engine log in addition to the usual stderr."""
    if getattr(threading.excepthook, "_truediv", False):
        return
    previous = threading.excepthook

    def hook(args: threading.ExceptHookArgs) -> None:
        if args.exc_type is not SystemExit:
            name = args.thread.name if args.thread else "?"
            _LOG.critical("Thread %s parou por erro inesperado.", name,
                          exc_info=(args.exc_type, args.exc_value, args.exc_traceback))
        previous(args)

    hook._truediv = True  # type: ignore[attr-defined]
    threading.excepthook = hook
