"""Backups and restoration for the TrueDiv database (`truediv.db`). Everything stays local.

- Backups use SQLite's backup API for consistency even while the engine writes, without copying an open
  database file. The backup goes to a `.partial` file, is checked
  (`PRAGMA integrity_check`), and only then gets the final name. If the operation fails partway (error,
  full disk), the partial file is removed.
- Types: `daily` (one per day, the first of the day), `manual` (on request), `pre_migration`
  (before migrating the schema), and `pre_restore` (the current database before restoring another one).
- Daily rotation: the 7 most recent (one per day) plus one per week from the older copies for
  the following 4 weeks. Before migration and before restore: the 5 most recent of each type.
  On-request backups: the last 20 in the order created. The daily backup runs
  rotation for all types even when the write fails. The other types run their own
  rotation. Each type needs a valid backup before excess backups are removed.
- Restore: checks the backup (integrity and a schema version no newer than the app),
  saves the current database as `pre_restore`, and replaces its contents through the backup API (in
  a SQLite transaction, so a failure leaves the current database intact). Requires the engine to be stopped. The capture folder
  is not restored with the backup. Restored protection and retention never delete more than the current database would allow.

Usage: python -m truediv.db_backup [--db data/truediv.db] list | backup | restore ARQUIVO [--yes]
"""

import argparse
from contextlib import closing, suppress
from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
import os
from pathlib import Path
import re
import sqlite3
import time

from truediv.messages import MessageText, message_text, say
from truediv import engine_lock, price_reliability, retention
from truediv.db_schema import SCHEMA_VERSION
from truediv.db_trouble import Trouble, classify, disk_full

_LOG = logging.getLogger(__name__)
_LOG.addHandler(logging.NullHandler())  # The engine configures logging. The CLI displays only the user message.
KINDS = ("daily", "manual", "pre_migration", "pre_restore")
KEEP_DAILY = 7
KEEP_WEEKLY = 4
KEEP_OTHER = 5
KEEP_MANUAL = 20
_MARK_STEP_NS = 2 * 10**9  # Smallest timestamp granularity a file can have on any disk (FAT).
# Leftovers from a backup (`.partial`) or a replacement (`.staged.partial`), along with the SQLite sidecar files. Remove
# only when old. An ongoing backup or restore from another process, such as the CLI, is newer than this.
_LEFTOVER = re.compile(r"^truediv-\d{8}-\d{6}-(?:daily|manual|pre_migration|pre_restore)(?:\.staged)?\.partial(?:-journal|-wal|-shm)?$")
LEFTOVER_SECONDS = 6 * 3600
_NAME = re.compile(r"^truediv-(\d{8}-\d{6})-(daily|manual|pre_migration|pre_restore)\.db$")


class BackupError(Exception):
    """The backup or restore did not run. Nothing was replaced."""


class BackupBusy(BackupError):
    """No backup was made because another program holds the database lock."""


class BackupDamaged(BackupError):
    def __init__(self, message: str, schema: int | None):
        super().__init__(message)
        self.schema = schema


class BackupTooNew(BackupError):
    def __init__(self, schema: int):
        super().__init__(f"cópia de uma versão mais nova do app (esquema {schema} > {SCHEMA_VERSION})")
        self.schema = schema


STEP_PAGES = 256  # A backup with a deadline checks the time every 1 MB (4 KB pages).
TEMPORARY = (".partial", ".restoring")  # Temporary filenames for backup and restore.
BUSY = "banco travado por outro programa"
CHANGED = "outro programa gravou no banco durante a restauração; nada foi trocado, tente de novo"
NO_TIME = "não coube no prazo de fechar o app"
_COPY_FAILED = "cópia não feita"
_TEMPORARY_COPY = "arquivo temporário de uma cópia ou restauração, não uma cópia"
_MISSING_COPY = "cópia não encontrada"
_EMPTY_COPY = "cópia vazia"
_CORRUPT_COPY = "cópia corrompida (integrity_check)"
_APPLY_FAILED = "não foi possível aplicar a cópia"
_RESTORE_BUSY = f"{BUSY}; nada foi trocado, tente de novo"
LOCK_SECONDS = 2.0  # Wait for another program's lock during backup.
_BUSY = (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)

_RESTORE_REFUSALS = {
    CHANGED: "engine.backup.restore_changed",
    _APPLY_FAILED: "engine.backup.restore_apply_failed",
    _MISSING_COPY: "engine.backup.restore_missing",
    _TEMPORARY_COPY: "engine.backup.restore_temporary",
    _EMPTY_COPY: "engine.backup.restore_empty",
    _CORRUPT_COPY: "engine.backup.restore_corrupt",
    BUSY: "engine.backup.restore_busy",
    _RESTORE_BUSY: "engine.backup.restore_busy_retry",
    _COPY_FAILED: "engine.backup.restore_save_failed",
    f"{_COPY_FAILED}: {BUSY}": "engine.backup.restore_save_busy",
}


def restore_failure(error: BackupError) -> dict:
    """Preserves known refusal reasons. Logs the cause of any other failure."""
    if isinstance(error, BackupTooNew):
        return say("engine.backup.restore_too_new", schema=error.schema, supported_schema=SCHEMA_VERSION)
    reason = error.args[0] if len(error.args) == 1 else None
    code = _RESTORE_REFUSALS.get(reason) if isinstance(reason, str) else None
    return say(code or "engine.backup.restore_failed")


def report_manual_failure(error: BaseException) -> MessageText:
    """Logs the exception being handled and returns the backup message for the user."""
    _LOG.warning("Cópia manual do banco não feita.", exc_info=True)
    if disk_full(error):
        return message_text("engine.backup.copy_disk_full")
    cause: BaseException | None = error
    while cause is not None:
        if isinstance(cause, BackupBusy) or classify(cause) is Trouble.BUSY:
            return message_text("engine.backup.copy_busy")
        cause = cause.__cause__
    return message_text("engine.backup.copy_failed")


def copy_database(source: sqlite3.Connection, target: sqlite3.Connection, seconds: float = LOCK_SECONDS,
                  until: float | None = None) -> None:
    """Backup through SQLite's backup API, with a wait limit. Python's `Connection.backup` retries indefinitely
    while another program holds the lock. The daily backup used to stop the whole engine until release. With `until`
    (from `time.monotonic`), the whole backup has a deadline. It advances in chunks and gives up when time is up."""
    deadline = time.monotonic() + seconds

    def give_up(status: int, _remaining: int, _total: int) -> None:
        if status in _BUSY and time.monotonic() >= deadline:
            raise BackupBusy(BUSY)
        if until is not None and time.monotonic() >= until:
            raise BackupError(NO_TIME)

    source.backup(target, pages=-1 if until is None else STEP_PAGES, progress=give_up, sleep=0.05)


@dataclass(frozen=True)
class Backup:
    path: Path
    kind: str
    at: datetime

    @property
    def size(self) -> int:
        return self.path.stat().st_size


def folder_for(db_path: Path) -> Path:
    return db_path.parent / "backups"


def list_backups(folder: Path) -> list[Backup]:
    """Backups in the folder from newest to oldest (files not matching the pattern are ignored)."""
    found = []
    for path in folder.glob("truediv-*.db") if folder.exists() else []:
        match = _NAME.match(path.name)
        if match:
            with suppress(ValueError):  # Filename resembles a backup but has no valid date.
                found.append(Backup(path, match.group(2), datetime.strptime(match.group(1), "%Y%m%d-%H%M%S")))
    return sorted(found, key=lambda b: (b.at, b.path.name), reverse=True)


def schema_version(path: Path) -> int:
    # `with sqlite3.connect()` only commits and leaves the connection open. On Windows, rotation could not remove an open
    # file afterward. Close the connection explicitly.
    db = _readonly(path)
    try:
        return int(db.execute("PRAGMA user_version").fetchone()[0])
    finally:
        db.close()


def _readonly(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)


def _check(path: Path, until: float | None = None) -> int:
    """The backup opens, passes integrity_check, and uses a schema version the app knows."""
    version = None
    try:
        db = _readonly(path)
        try:
            if until is not None:
                db.set_progress_handler(lambda: time.monotonic() >= until, 10_000)
            version = int(db.execute("PRAGMA user_version").fetchone()[0])
            # SQLite treats an empty file as a new database with zero pages.
            if db.execute("PRAGMA page_count").fetchone()[0] == 0:
                raise BackupDamaged(_EMPTY_COPY, None)
            result = db.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            db.close()
    except sqlite3.Error as error:
        if until is not None and time.monotonic() >= until:
            raise BackupError(NO_TIME) from error
        if classify(error) is Trouble.CORRUPT:
            raise BackupDamaged(_CORRUPT_COPY, version) from error
        raise BackupError(f"cópia ilegível ({type(error).__name__})") from error
    if result != "ok":
        raise BackupDamaged(_CORRUPT_COPY, version)
    if version > SCHEMA_VERSION:
        raise BackupTooNew(version)
    return version


def _made_ns(item: Backup) -> int:
    """When the backup was made relative to the others. Its name uses the wall clock, which may have changed."""
    try:
        return item.path.stat().st_mtime_ns
    except OSError:
        return 0


def backup(db: sqlite3.Connection, folder: Path, kind: str, now: datetime | None = None,
           until: float | None = None) -> Path:
    """Copies the database and applies retention for the type. Returns the path or raises BackupError."""
    if kind not in KINDS:
        raise ValueError(f"tipo de cópia desconhecido: {kind}")
    return _backup_and_rotate(db, folder, kind, now or datetime.now(), until, rotation_kind=kind)


def _reserve(folder: Path, kind: str, now: datetime) -> tuple[Path, Path]:
    """Reserves the backup name without opening a partial file in use by another backup."""
    while True:
        final = folder / f"truediv-{now:%Y%m%d-%H%M%S}-{kind}.db"
        partial = final.with_suffix(".partial")
        now += timedelta(seconds=1)
        if final.exists():
            continue
        try:
            partial.touch(exist_ok=False)
        except FileExistsError:
            continue
        if not final.exists():  # It may have been published while the partial file was being reserved.
            return partial, final
        partial.unlink()


def _write_backup(db: sqlite3.Connection, folder: Path, kind: str, now: datetime,
                  until: float | None = None) -> Path:
    partial = None
    try:
        folder.mkdir(parents=True, exist_ok=True)
        partial, final = _reserve(folder, kind, now)
        with closing(sqlite3.connect(partial)) as target:
            copy_database(db, target, until=until)
        with open(partial, "rb+") as stream:
            os.fsync(stream.fileno())
        _check(partial, until)
        mark = max([partial.stat().st_mtime_ns, *(_made_ns(b) + _MARK_STEP_NS for b in list_backups(folder))])
        with suppress(OSError, OverflowError):  # The backup is still valid without the marker.
            os.utime(partial, ns=(mark, mark))
        os.replace(partial, final)
    except (sqlite3.Error, OSError, BackupError) as error:
        if partial is not None:
            with suppress(OSError):
                partial.unlink(missing_ok=True)
        detail = f": {error}" if isinstance(error, BackupError) else ""
        raise BackupError(f"{_COPY_FAILED}{detail}") from error
    return final


def _backup_and_rotate(db: sqlite3.Connection, folder: Path, kind: str, now: datetime,
                       until: float | None, *, rotation_kind: str | None) -> Path:
    made = None
    try:
        made = _write_backup(db, folder, kind, now, until)
        return made
    finally:
        _try_rotate(folder, rotation_kind, made, until)


def _retained_daily(backups: list[Backup]) -> set[Path]:
    """Daily backups to retain, with `backups` ordered newest first."""
    keep: set[Path] = set()
    days: list[str] = []
    weeks: list[tuple[int, int]] = []
    for item in backups:
        day = item.at.strftime("%Y-%m-%d")
        week = item.at.isocalendar()[:2]
        if day not in days and len(days) < KEEP_DAILY:
            days.append(day)
            keep.add(item.path)
        elif day not in days and week not in weeks and len(weeks) < KEEP_WEEKLY:
            weeks.append(week)
            keep.add(item.path)
    return keep


def _has_good_copy(kept: set[Path], made: Path | None, until: float | None) -> bool:
    if made is not None and made in kept and made.exists():  # The writer already checked this backup.
        return True
    for path in kept:
        if until is not None and time.monotonic() >= until:
            break
        with suppress(BackupError, OSError):
            if path.stat().st_size:  # SQLite opens an empty file as a new database.
                _check(path, until)
                return True
    return False


def rotate(folder: Path, now: datetime | None = None, *, kind: str | None = None,
           made: Path | None = None, until: float | None = None, retry: Path | None = None) -> list[Path]:
    """Removes excess backups by type when at least one retained backup of that type is valid."""
    backups = list_backups(folder)
    removed = []
    for current in (KINDS if kind is None else (kind,)):
        named = [b for b in backups if b.kind == current]
        ordered = sorted(named, key=_made_ns, reverse=True)
        if current == "daily":
            keep = _retained_daily(named) | _retained_daily(ordered)
        else:
            ceiling = KEEP_MANUAL if current == "manual" else KEEP_OTHER
            keep = {b.path for b in ordered[:ceiling]}
        expired = [b.path for b in named if b.path not in keep]
        if expired and made not in expired and _has_good_copy(keep, made, until):
            for path in expired:
                if until is not None and time.monotonic() >= until:
                    return removed
                if retry is not None and path.resolve() == retry:
                    continue
                path.unlink(missing_ok=True)
                removed.append(path)
    if kind is not None:
        return removed
    for leftover in folder.glob("truediv-*.partial*") if folder.exists() else []:  # Left over after a crash partway through (and the -journal).
        if until is not None and time.monotonic() >= until:
            break
        with suppress(OSError):
            if _LEFTOVER.match(leftover.name) and time.time() - leftover.stat().st_mtime > LEFTOVER_SECONDS:
                leftover.unlink()
    return removed


def _try_rotate(folder: Path, kind: str | None, made: Path | None, until: float | None = None,
                retry: Path | None = None) -> None:
    """A cleanup failure does not change the result of the write."""
    try:
        rotate(folder, kind=kind, made=made, until=until, retry=retry.resolve() if retry is not None else None)
    except OSError:
        _LOG.warning("A limpeza das cópias antigas falhou.", exc_info=True)


def daily(db: sqlite3.Connection, folder: Path, now: datetime | None = None,
          until: float | None = None) -> Path | None:
    """Creates a daily backup if today's does not exist yet, then rotates. Returns the new backup."""
    now = now or datetime.now()
    if any(b.kind == "daily" and b.at.date() == now.date() for b in list_backups(folder)):
        return None
    return _backup_and_rotate(db, folder, "daily", now, until, rotation_kind=None)


class DailyJob:
    """Engine daily backup: checks every minute and backs up outside maps, once per day.
    A failure (full disk, permissions) only logs a message. The engine keeps running."""

    CHECK_SECONDS = 60.0

    def __init__(self, db: sqlite3.Connection, folder: Path) -> None:
        self.db, self.folder, self.next_check = db, folder, 0.0
        self.error: Exception | None = None  # Why the last attempt did not make a backup.

    def tick(self, now_mono: float, busy: bool) -> str | None:
        if busy or now_mono < self.next_check:
            return None
        self.next_check = now_mono + self.CHECK_SECONDS
        return self._make()

    def last(self, until: float) -> str | None:
        """Last chance before the app closes, with a deadline (from `time.monotonic`)."""
        return self._make(until=until)

    def _make(self, **limit: float) -> str | None:
        previous = self.error
        self.error = None
        try:
            made = daily(self.db, self.folder, **limit)
        except (BackupError, OSError, sqlite3.Error) as error:
            self.error = error
            cause = error.__cause__ or error
            last_cause = (previous.__cause__ or previous) if previous is not None else None
            if type(cause) is not type(last_cause) or str(cause) != str(last_cause):
                _LOG.warning("Falha na cópia diária do banco.", exc_info=True)
            if isinstance(error, BackupError):
                return f"Cópia diária do banco não feita: {error}"
            return f"Cópia diária do banco: a limpeza das cópias antigas falhou ({type(error).__name__}: {error})."
        return f"Cópia diária do banco: {made.name}" if made else None


def restore(db_path: Path, chosen: Path, now: datetime | None = None, *, market: price_reliability.Market | None = None) -> Path:
    """Replaces the database with the backup, saving the current database as `pre_restore` first. Returns that saved copy.

    The engine must be stopped (the caller checks). On failure, raises BackupError and leaves the current database intact."""
    chosen = Path(chosen)
    if any(mark in chosen.name.lower() for mark in TEMPORARY):  # Windows paths are case-insensitive.
        raise BackupError(_TEMPORARY_COPY)
    if not chosen.exists():
        raise BackupError(_MISSING_COPY)
    _check(chosen)
    folder = folder_for(db_path)
    current = sqlite3.connect(db_path, timeout=LOCK_SECONDS)
    saved = None
    restored = False
    try:
        try:
            seen = _version(current)
        except sqlite3.OperationalError as error:
            raise BackupBusy(BUSY) from error
        saved = _write_backup(current, folder, "pre_restore", now or datetime.now())
        staged = saved.with_suffix(".staged.partial")  # Rotation removes leftovers from a crash partway through.
        try:
            _stage(chosen, staged, current, market)
            if _version(current) != seen:  # Another program wrote to the database. The saved copy and prepared keys are no longer valid.
                raise BackupError(CHANGED)
            source = _readonly(staged)
            try:
                _hold(current)
                if _version(current) != seen:  # Last check, now with the lock held. No writes can occur before replacement finishes.
                    raise BackupError(CHANGED)
                copy_database(source, current)  # Writes in one destination transaction: all or nothing.
                restored = True
            finally:
                source.close()
        except (sqlite3.Error, OSError) as error:
            raise BackupError(_APPLY_FAILED) from error
        finally:
            with suppress(OSError):  # File in use. Rotation cleans up the leftover.
                staged.unlink(missing_ok=True)
    finally:
        current.close()
        # Keep the selected backup until used. If replacement fails, it remains available for another attempt.
        _try_rotate(folder, "pre_restore", saved, retry=None if restored else chosen)
    return saved


def _hold(db: sqlite3.Connection) -> None:
    """Locks the database until the connection closes (`locking_mode` EXCLUSIVE), preventing reads or writes from the last
    check until replacement finishes. If another program holds the database, raises BackupBusy without replacing anything."""
    db.execute("PRAGMA locking_mode = EXCLUSIVE")
    try:
        db.execute("BEGIN EXCLUSIVE")
    except sqlite3.OperationalError as error:
        raise BackupBusy(_RESTORE_BUSY) from error
    db.commit()  # The lock remains held. In EXCLUSIVE mode it is released only when the connection closes.


def _version(db: sqlite3.Connection) -> int:
    """Changes when another connection writes to the database (PRAGMA data_version)."""
    return int(db.execute("PRAGMA data_version").fetchone()[0])


def _stage(chosen: Path, staged: Path, current: sqlite3.Connection, market: price_reliability.Market | None) -> None:
    """Prepare the backup with safe capture settings and checked price confirmations before the atomic replacement."""
    try:
        keys = retention.capture_keys(current)
    except sqlite3.Error:
        keys = None  # The current database does not specify. Keep protection on in case of doubt.
    staged.unlink(missing_ok=True)
    source, target = _readonly(chosen), sqlite3.connect(staged)
    try:
        copy_database(source, target)
        retention.keep_after_restore(target, keys)
        price_reliability.revalidate_restored(target, market)
        target.commit()
    finally:
        source.close()
        target.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cópias de segurança do banco do TrueDiv.")
    parser.add_argument("--db", type=Path, default=Path("data/truediv.db"))
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="lista as cópias")
    sub.add_parser("backup", help="faz uma cópia agora")
    restore_cmd = sub.add_parser("restore", help="restaura uma cópia (guarda o banco atual antes)")
    restore_cmd.add_argument("file", type=Path)
    restore_cmd.add_argument("--yes", action="store_true", help="não perguntar")
    args = parser.parse_args(argv)
    folder = folder_for(args.db)
    if args.command == "list":
        for item in list_backups(folder):
            print(f"{item.at:%Y-%m-%d %H:%M:%S}  {item.kind:<13} esquema {schema_version(item.path)}  "
                  f"{item.size / 1024:.0f} KB  {item.path}")
        return 0
    if args.command == "backup":
        try:
            with closing(sqlite3.connect(args.db)) as db:
                print(backup(db, folder, "manual"))
        except (BackupError, sqlite3.Error) as error:
            print(report_manual_failure(error))
            return 1
        return 0
    lock = engine_lock.hold()  # Hold the lock until finished so neither the app nor another restore can change the database partway through.
    if lock is None:
        print("Feche o TrueDiv antes de restaurar (o motor está aberto).")
        return 2
    try:
        return _restore_command(args, folder)
    finally:
        lock.release()


def _restore_command(args: argparse.Namespace, folder: Path) -> int:
    chosen = args.file if args.file.is_absolute() or args.file.exists() else folder / args.file
    if not args.yes:
        answer = input(f"Restaurar {chosen.name}? O banco atual será guardado antes. Digite SIM: ")
        if answer.strip().upper() != "SIM":
            print("Nada foi feito.")
            return 1
    try:
        saved = restore(args.db, chosen)
    except BackupError as error:
        print(f"Restauração não feita: {error}")
        return 1
    print(f"Restaurado. O banco anterior ficou em {saved}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
