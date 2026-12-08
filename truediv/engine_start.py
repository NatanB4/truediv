"""Engine startup and shutdown: handling resources that cannot open, and closing everything without hiding the error that stopped the engine.

- Database locked by another program, inaccessible, or a backup that will not fit: the engine **waits** and retries,
  reporting the reason without exiting with an error (Electron used to give up on the fifth exit and ask for reinstall). Failure to open
  does not imply corruption. Only corrupt databases or those from newer apps exit with the specific code (`db_recovery`).
  A full disk reported by the database itself (SQLITE_FULL) propagates without waiting. A read-only database goes through `refuses` first.
- Waiting happens before building the engine. `open_store` **proves it can write** on a dedicated connection that always closes. Building and
  tearing down the engine on each attempt left connections with open transactions (blocking the next attempt even after the other
  program exited), threads, models in memory, and one backup per attempt. An engine that still does not finish
  setting up closes what it opened (`discard`), and startup makes at most one `pre_migration` backup.
- Any other startup error writes its traceback to `truediv.log` (engine QA, M1) and exits as before.
- On exit, each component closes in its own `try`. One failure does not stop the others (the database closes last) or replace
  the exception that stopped the engine.
"""

from collections.abc import Callable, Iterable
import gc
import logging
from pathlib import Path
import queue
import sqlite3
import time
from typing import TypeVar

from truediv.messages import message_text
from truediv import db_recovery, db_schema
from truediv.db_backup import BackupBusy, BackupDamaged, BackupError
from truediv.db_trouble import Trouble, classify, disk_full
from truediv.engine_guard import note, stack
from truediv.store import RunStore

_LOG = logging.getLogger(__name__)

PROVE_SECONDS = 0.25  # Lock wait for each write probe.
WAIT_SECONDS = 2.0  # Time between attempts to open.
CHECK_SECONDS = 0.1  # The quit request is handled promptly, even while waiting.
WAITING = {
    Trouble.BUSY: message_text("engine.startup.wait_busy"),
    Trouble.FULL: message_text("engine.startup.wait_full"),
    Trouble.UNAVAILABLE: message_text("engine.startup.wait_unavailable"),
}
NOT_STARTED = message_text("engine.startup.failed")
Built = TypeVar("Built")


class MigrationBackupDamaged(Exception):
    """A copy required before startup schema changes failed its integrity check."""


def waits(error: BaseException) -> Trouble | None:
    """Problem type, if it warrants waiting at startup (for a pre-migration backup, use its underlying reason)."""
    while isinstance(error, BackupError) and error.__cause__ is not None and classify(error) not in WAITING:
        error = error.__cause__
    kind = Trouble.BUSY if isinstance(error, BackupBusy) else classify(error)
    return kind if kind in WAITING else None


def prove_writable(path: Path) -> None:
    """Actually writes to the database (its existing schema version) on a separate connection. Write locks, read locks,
    a full disk, and lack of permission surface here before the engine exists. A database from a newer app remains
    untouched for `RunStore` to reject."""
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=PROVE_SECONDS, isolation_level=None)
    try:
        if db_schema.version(db) > db_schema.SCHEMA_VERSION:
            return
        db.execute("BEGIN EXCLUSIVE")
        db.execute(f"PRAGMA user_version = {db_schema.version(db)}")
        db.execute("COMMIT")
    finally:
        db.close()  # Roll back anything that was not committed.


class OneCopyStore(RunStore):
    """`RunStore` that makes at most one `pre_migration` backup per launch, no matter how often the database must be opened.
    Rotation keeps few backups, and one per attempt would remove the earlier ones."""

    def __init__(self, path: Path, copies: list[Path]) -> None:
        self._copies = copies
        super().__init__(path)

    def backup(self, kind: str = "pre_migration") -> Path:
        if kind != "pre_migration":
            return super().backup(kind)
        if not any(copy.exists() for copy in self._copies):
            try:
                self._copies.append(super().backup(kind))
            except BackupError as error:
                cause = error.__cause__
                if isinstance(error, BackupDamaged) or isinstance(cause, BackupDamaged) or (
                        cause is not None and classify(cause) is Trouble.CORRUPT):
                    raise MigrationBackupDamaged from error
                raise
        return self._copies[-1]


def open_store(path: Path, copies: list[Path] | None = None) -> RunStore:
    """Database for which writing has already been verified. `copies`: backups already made on this startup."""
    db_recovery.check_before_write(path)
    prove_writable(path)
    return OneCopyStore(path, [] if copies is None else copies)


def discard(engine, store: RunStore | None) -> None:
    """Engine that did not finish setting up. Releases threads and the database. Nothing raises here."""
    steps = []
    if engine is not None:
        steps.append(("o leitor de únicos", engine._close_reader))
    if store is not None:
        steps.append(("o banco", lambda: close_store(store)))
    close_all(steps, _LOG.warning)


def open_when_possible(build: Callable[[], Built], emit: Callable[[dict], None], commands: queue.Queue,
                       sleep: Callable[[float], None] = time.sleep,
                       refuses: Callable[[BaseException], bool] = lambda error: False) -> Built | None:
    """Retries `build()` while the problem is transient. Incoming commands stay queued in order.
    Returns `None` if the overlay requested exit in the meantime. Other errors propagate, as do those `refuses` will not wait for."""
    told = None
    while True:
        try:
            return build()
        except Exception as error:  # noqa: BLE001 - Handle only transient failures here. Re-raise the rest.
            kind = waits(error)
            full = kind is Trouble.FULL and isinstance(error, sqlite3.Error)
            if kind is None or full or refuses(error):
                raise
        gc.collect()  # An engine that was built contains circular references. Free it from memory now.
        if kind is not told:
            told = kind
            emit({"type": "db_wait", "kind": kind.value, **WAITING[kind].fields})
            emit({"type": "log", **WAITING[kind].fields})
        waited = 0.0
        while waited < WAIT_SECONDS:
            if _asked_to_quit(commands):
                return None
            sleep(CHECK_SECONDS)
            waited += CHECK_SECONDS


def _asked_to_quit(commands: queue.Queue) -> bool:
    with commands.mutex:  # Peek only. Removing commands and requeueing at the end put them behind later arrivals.
        return any(isinstance(message, dict) and message.get("cmd") == "quit" for message in commands.queue)


def failed(db_path: Path, error: BaseException, emit: Callable[[dict], None]) -> None:
    """Error that prevented startup. Traceback in the log, with the correct reason on screen if the disk is full."""
    note(db_path, f"O motor não subiu: {type(error).__name__}\n{stack(error)}")
    emit({"type": "log", **(WAITING[Trouble.FULL] if disk_full(error) else NOT_STARTED).fields})


def close_all(steps: Iterable[tuple[str, Callable[[], object]]], log: Callable[[str], None]) -> None:
    """Closes each component in its own `try`. Nothing raises here because an error in `finally` would replace the exception that stopped the engine."""
    for name, step in steps:
        try:
            step()
        except Exception as error:  # noqa: BLE001 - Log the stack trace and continue shutting down the other components.
            try:
                log(f"Ao fechar, {name} falhou: {type(error).__name__}\n{stack(error)}")
            except Exception:  # noqa: BLE001 - The log is also closing.
                pass


def close_store(store) -> None:
    """Closes the database without leaving an open transaction. Uncommitted work rolls back, as on a crash."""
    try:
        store.db.rollback()
    except sqlite3.Error:
        pass
    store.close()
