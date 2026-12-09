"""Recovery for a database that fails to open (F6 from the 2026-11-28 audit). Everything stays local and nothing is deleted.

A database that could not be opened (corrupt or from a newer app version: `NewerSchemaError`) used to put the engine in
a loop. Now the engine exits with `DB_PROBLEM_EXIT` after sending a `db_problem` message with instructions. Electron
stops restarting it and displays the message in the "Engine stopped" banner. Use these commands with
TrueDiv closed:

    truediv-engine.exe db-status          (or python -m truediv.db_recovery status)
    truediv-engine.exe restore [NAME]     (or python -m truediv.db_recovery restore [NAME])
    truediv-engine.exe new-db             (or python -m truediv.db_recovery new)

- `restore` restores the named backup from `data/backups/` or, if no name is supplied, the newest backup that opens
  and this app recognizes. Candidates include the engine's daily, `pre_migration`, and `pre_restore` backups and
  the database preserved by `new-db` (or another recovery) if it opens. Without this, anyone running `new-db`
  by mistake would lose everything since the last daily backup.
- `new-db` prepares an empty database for the next engine launch.
- In both cases, the database that cannot open is preserved at `data/backups/truediv-<data>-set_aside-<motivo>.db` (with its
  `-wal`/`-shm`/`-journal` alongside it) and never deleted. Backup rotation leaves those files alone.
- For a healthy database, `restore` uses the usual path (`db_backup.restore`, which saves the current database as
  `pre_restore`).

A database left mid-write (process died or power went out, leaving a `-journal` or `-wal` alongside it) is neither
"busy" nor "corrupt". SQLite completes recovery when opened for writing. Here the database is checked in an already recovered
temporary copy (`_settled`), leaving the original untouched. Recovery on the database itself runs only when saving it aside
(`_finish_write`). Saving it means moving **one** file, so a crash cannot separate the database from data it still needs.

`restore` and `new-db` hold the engine lock until finished, so the app cannot open during replacement. Each command prints one
JSON line and exits with 0 (done), 1 (not done), or 2 (TrueDiv open).
"""

import argparse
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import datetime
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import time
from tempfile import TemporaryDirectory
from typing import BinaryIO

from truediv.messages import MessageText, message_text, say
from truediv import db_backup, db_busy, db_read_damage, db_schema, engine_lock, price_reliability, retention, wire
from truediv.db_schema import NewerSchemaError, SCHEMA_VERSION
from truediv.db_trouble import Trouble, classify, disk_full
from truediv.engine_guard import note, stack

DB_PROBLEM_EXIT = 76  # The main process recognizes this code. The database cannot open, so do not restart the engine.
SIDE_FILES = ("-wal", "-shm", "-journal")
_ASIDE = re.compile(r"^truediv-(\d{8}-\d{6})-set_aside-([a-z]+)(?:-(\d+))?\.db$")
_LOCKED = message_text("engine.recovery.busy")
_INACCESSIBLE = message_text("engine.recovery.inaccessible")


class _RecoveryRefusal(db_backup.BackupError):
    """Recovery message ready for the user, with the technical cause separate."""


def _half_written(path: Path) -> list[Path]:
    """Sidecar files left by an interrupted write."""
    sides = [path.with_name(path.name + suffix) for suffix in ("-journal", "-wal")]
    return [side for side in sides if side.exists() and side.stat().st_size]


def _finish_write(path: Path) -> None:
    """Completes the interrupted write on the database itself, as SQLite does on opening. On failure, raises BackupError
    without moving anything."""
    if not _half_written(path):
        return
    message = message_text("engine.recovery.write_incomplete")
    try:
        db = sqlite3.connect(path, timeout=1.0)
        try:
            db.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
            db.execute("PRAGMA journal_mode = DELETE")  # Data in the -wal is incorporated into the database file.
        finally:
            db.close()
    except sqlite3.Error as error:
        raise _RecoveryRefusal(message) from error
    if _half_written(path):
        raise _RecoveryRefusal(message)


@contextmanager
def _settled(path: Path) -> Iterator[Path]:
    """A file that can be read without writing to the original: either the original itself or, if an unfinished write left
    sidecar files, a temporary copy already recovered by SQLite."""
    sides = _half_written(path)
    if not sides:
        yield path
        return
    with TemporaryDirectory(prefix="truediv-recover-", dir=path.parent, ignore_cleanup_errors=True) as folder:
        copy = Path(folder) / path.name
        for side in (path, *sides):
            shutil.copy2(side, Path(folder) / side.name)
        db = sqlite3.connect(copy)
        try:
            db.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()  # Opening and reading completes recovery.
            db.execute("PRAGMA journal_mode = DELETE")  # Data in the -wal is incorporated into the database file.
        finally:
            db.close()
        yield copy


def _read_payloads(db: sqlite3.Connection) -> None:
    """quick_check may skip the contents of the last overflow page."""
    tables = db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND rootpage > 0").fetchall()
    for (name,) in tables:
        _read_table(db, name)


def _read_table(db: sqlite3.Connection, name: str) -> None:
    identifier = name.replace('"', '""')
    try:
        db.text_factory = bytes
        for _ in db.execute(f'SELECT * FROM main."{identifier}" NOT INDEXED'):
            pass
    finally:
        db.text_factory = str


def _isolated_read_damage(db: sqlite3.Connection, stream: BinaryIO) -> bool:
    """Allow startup if only reading payloads fail. Map reopening handles those readings individually."""
    db.execute("BEGIN")
    if db_schema.pending(db) or db_schema.missing_v18_columns(db):
        return False  # Schema changes require an intact backup of the entire database.
    results = [text for (text,) in db.execute(f"PRAGMA quick_check({db_read_damage.CHECK_LIMIT})")]
    if not db_read_damage.belongs_to_reads(db, stream, results):
        return False
    tables = {name for (name,) in db.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND rootpage > 0")}
    if "inventory_reads" not in tables:
        return False
    try:
        _read_table(db, "inventory_reads")
    except sqlite3.DatabaseError as error:
        if classify(error) is not Trouble.CORRUPT:
            raise
    else:
        return False
    # Check that the reading table and the index used to find readings can still enumerate keys.
    for index in ("NOT INDEXED", "INDEXED BY reads_run"):
        for _ in db.execute(f"SELECT id FROM inventory_reads {index}"):
            pass
    for name in sorted(tables - {"inventory_reads"}):
        _read_table(db, name)
    return True


def _readonly(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1.0)


def check_before_write(path: Path) -> None:
    """Validate an existing database before the engine's first write, including the write-access probe."""
    if not path.exists():
        return
    with _unlocked(path) as readable, closing(_readonly(readable)) as db:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise NewerSchemaError(f"banco no esquema {version}; este app conhece até o {SCHEMA_VERSION}")
        try:
            if db.execute("PRAGMA quick_check(1)").fetchone()[0] == "ok":
                _read_payloads(db)
                return
        except sqlite3.DatabaseError as error:
            if classify(error) is not Trouble.CORRUPT:
                raise
    # Some VFS read locks appear as damaged pages in the checks above.
    blocked = _probe(path)
    if blocked is None:
        # Close the raw file after SQLite releases its read lock (closing a descriptor can release POSIX locks).
        with _unlocked(path) as readable, readable.open("rb") as stream, closing(_readonly(readable)) as db:
            if _isolated_read_damage(db, stream):
                return
    error = sqlite3.OperationalError("Não foi possível conferir o banco antes de gravar.")
    error.sqlite_errorname = ("SQLITE_CORRUPT" if blocked is None else
                              "SQLITE_BUSY" if blocked["code"] == _LOCKED.fields["code"] else "SQLITE_CANTOPEN")
    raise error


def _unknown(error: BaseException) -> dict:
    locked = isinstance(error, BlockingIOError) or classify(error) is Trouble.BUSY
    return {"state": "unknown", "schema": None, "error": getattr(error, "sqlite_errorname", None) or type(error).__name__,
            **(_LOCKED if locked else _INACCESSIBLE).fields}


def _probe(path: Path) -> dict | None:
    try:
        db_busy.probe_exclusive(path)
    except OSError as error:
        return _unknown(error)
    return None


def _diagnose_once(db_path: Path, verify_read: bool) -> tuple[dict, bool]:
    """Diagnosis and read error indicator with both probes clear."""
    if verify_read and (blocked := _probe(db_path)) is not None:
        return blocked, False
    read_error = False
    try:
        with _unlocked(db_path) as readable:
            db = _readonly(readable)
            try:
                schema = int(db.execute("PRAGMA user_version").fetchone()[0])
                results = [text for (text,) in db.execute("PRAGMA quick_check")]
                healthy = results == ["ok"]
                if not verify_read and any(
                        "unable to get the page" in text.lower() or "error code=" in text.lower() for text in results):
                    return _unknown(BlockingIOError("SQLite could not read a page")), False
                if healthy and schema <= SCHEMA_VERSION:
                    _read_payloads(db)
            finally:
                db.close()
    except (sqlite3.DatabaseError, OSError) as error:
        name = getattr(error, "sqlite_errorname", "") or ""
        kind = classify(error)
        if kind is Trouble.BUSY:
            return _unknown(error), False
        read_error = verify_read and name in db_busy.READ_ERRORS
        found = {"state": "corrupt", "schema": None} if kind is Trouble.CORRUPT else _unknown(error)
    else:
        state = ("newer" if schema > SCHEMA_VERSION else "ok") if healthy else "corrupt"
        found = {"state": state, "schema": schema}
    if verify_read and (blocked := _probe(db_path)) is not None:
        return blocked, False
    return found, read_error


def diagnose(db_path: Path, *, verify_read: bool = False) -> dict:
    """Database diagnosis. With `verify_read`, retries a read failure with probes before and after."""
    if not db_path.exists():
        return {"state": "missing", "schema": None}
    if db_path.stat().st_size == 0:
        return (_probe(db_path) if verify_read else None) or {"state": "empty", "schema": None}
    found, read_error = _diagnose_once(db_path, verify_read)
    if not read_error:
        return found
    repeated, read_error = _diagnose_once(db_path, verify_read)
    if read_error:
        return {"state": "corrupt", "schema": None}
    # A successful retry confirms that the failure was transient. Refuse database replacement in this call.
    return found if repeated["state"] in ("ok", "newer") else repeated


@contextmanager
def _unlocked(db_path: Path) -> Iterator[Path]:
    """The actual database to check. A copy is read only after an interrupted write. If another program is using the
    database, the accompanying `-journal` belongs to that program and the read reports that it is busy."""
    try:
        db = _readonly(db_path)
        try:
            db.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
        finally:
            db.close()
    except sqlite3.OperationalError as error:
        if classify(error) is not Trouble.UNAVAILABLE or not _half_written(db_path):
            raise
        with _settled(db_path) as readable:
            yield readable
        return
    yield db_path


def copies(db_path: Path) -> list[db_backup.Backup]:
    """Engine backups and preserved databases (`set_aside`), newest first."""
    folder = db_backup.folder_for(db_path)
    found, serials = db_backup.list_backups(folder), {}
    for path in folder.glob("truediv-*-set_aside-*.db") if folder.exists() else []:
        match = _ASIDE.match(path.name)
        if match:
            found.append(db_backup.Backup(path, "set_aside", datetime.strptime(match.group(1), "%Y%m%d-%H%M%S")))
            serials[path] = int(match.group(3) or 0)  # Two databases were saved in the same second.
    return sorted(found, key=lambda item: (item.at, serials.get(item.path, 0), item.path.name), reverse=True)


def _verify(path: Path) -> None:
    """The backup opens, is intact, and uses a known schema. Otherwise, raises BackupError."""
    try:
        with _settled(path) as readable:
            db_backup._check(readable)
    except (sqlite3.Error, OSError) as error:
        raise db_backup.BackupError(f"cópia ilegível ({type(error).__name__})") from error


def restorable(db_path: Path) -> list[db_backup.Backup]:
    """Backups that open and that this app recognizes, newest first."""
    return _restorable(copies(db_path))


def _restorable(candidates: list[db_backup.Backup]) -> list[db_backup.Backup]:
    found = []
    for item in candidates:
        try:
            _verify(item.path)
        except db_backup.BackupError:
            continue
        found.append(item)
    return found


def shell_commands(executable: Path, words: list[str], db: Path | None = None) -> str:
    """Copy one command line for the shell in use. Quote the executable and any explicit database path."""
    def powershell(value: str) -> str:
        return "'" + value.replace("'", "''") + "'"

    exe = str(executable.absolute())
    cmd, ps = [f'"{exe}"', *words], ["&", powershell(exe), *words]
    if db is not None:
        path = str(db.resolve())
        # The module parser takes --db before its subcommand; the packaged launcher accepts it after the command.
        at = 3 if words[:1] == ["-m"] else len(cmd)
        cmd[at:at] = ["--db", f'"{path}"']
        ps[at + 1:at + 1] = ["--db", powershell(path)]
    return "cmd.exe\n" + " ".join(cmd) + "\nPowerShell\n" + " ".join(ps)


def _command(frozen: bool, name: str, db: Path) -> str:
    words = ["new-db" if name == "new" else name] if frozen else ["-m", "truediv.db_recovery", name]
    return shell_commands(Path(sys.executable), words, db)


def _backup_info(item: db_backup.Backup) -> dict:
    return {"name": item.path.name, "at": item.at.astimezone().isoformat(), "kind": item.kind}


def missing_problem(db_path: Path) -> dict | None:
    """Pause before creating a database when its history may be recoverable from local copies."""
    try:
        if db_path.stat().st_size:
            return None
        state = "empty"
    except FileNotFoundError:
        state = "missing"
    except OSError:
        return None  # Normal startup handles unavailable files.
    candidates = copies(db_path)
    if not candidates:
        return None
    backups = _restorable(candidates)
    frozen = bool(getattr(sys, "frozen", False))
    new_command = _command(frozen, "new", db_path)
    if backups:
        text = say("engine.recovery.missing_with_copy", restore_command=_command(frozen, "restore", db_path), new_command=new_command)
    else:
        text = say("engine.recovery.missing_without_copy", new_command=new_command)
    return {"type": "db_problem", "kind": state, **text,
            "latest_backup": _backup_info(backups[0]) if backups else None, "backups": [_backup_info(item) for item in backups]}


def problem(db_path: Path, frozen: bool | None = None, *, verify_read: bool = False) -> dict | None:
    """`db_problem` message for a database that cannot open. None if it opens or its status is unknown (locked,
    permission denied, disk error). In those cases, the error follows the normal path, with traceback and restart."""
    frozen = bool(getattr(sys, "frozen", False)) if frozen is None else frozen
    state = (diagnose(db_path, verify_read=True) if verify_read else diagnose(db_path))["state"]
    if state not in ("corrupt", "newer"):
        return None
    backups = restorable(db_path)
    latest = backups[0] if backups else None
    new_command = _command(frozen, "new", db_path)
    if latest:
        code = "engine.recovery.newer_with_copy" if state == "newer" else "engine.recovery.corrupt_with_copy"
        text = say(code, at=latest.at.astimezone().isoformat(), restore_command=_command(frozen, "restore", db_path),
                   new_command=new_command)
    else:
        code = "engine.recovery.newer_without_copy" if state == "newer" else "engine.recovery.corrupt_without_copy"
        text = say(code, new_command=new_command)
    return {"type": "db_problem", "kind": state, **text,
            "latest_backup": _backup_info(latest) if latest else None, "backups": [_backup_info(item) for item in backups]}


def migration_backup_problem(db_path: Path) -> dict:
    """Report corruption when confirmed, or the failed verification of the backup itself."""
    return problem(db_path) or {
        "type": "db_problem", "kind": "backup_integrity", "latest_backup": None, "backups": [],
        **say("engine.recovery.migration_backup_invalid"),
    }


def _move_group(source: Path, target: Path) -> None:
    """Moves SQLite's sidecar files first, then the database. On failure, moves back anything already moved."""
    moves = [(source.with_name(source.name + suffix), target.with_name(target.name + suffix)) for suffix in SIDE_FILES]
    moves.append((source, target))
    done = []
    try:
        for origin, destination in moves:
            if origin.exists():
                os.replace(origin, destination)
                done.append((origin, destination))
    except OSError:
        for origin, destination in reversed(done):
            os.replace(destination, origin)
        raise


def set_aside(db_path: Path, reason: str, now: datetime | None = None) -> Path | None:
    """Moves the database and its SQLite sidecar files to `backups/` under a new name. Nothing is deleted.
    If the swap fails partway through, everything returns to its original location."""
    if not any(db_path.with_name(db_path.name + suffix).exists() for suffix in ("", *SIDE_FILES)):
        return None
    now = now or datetime.now()
    folder = db_backup.folder_for(db_path)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"truediv-{now:%Y%m%d-%H%M%S}-set_aside-{reason}.db"
    serial = 1
    while target.exists():
        target = folder / f"truediv-{now:%Y%m%d-%H%M%S}-set_aside-{reason}-{serial}.db"
        serial += 1
    _move_group(db_path, target)
    return target


def _discard(path: Path, tries: int = 5) -> None:
    """Deletes the swap temporary file. On Windows, a reader (antivirus or indexer) can hold it briefly, so retry
    up to a limit. If it remains, the next restore deletes it before starting."""
    for attempt in range(tries):
        try:
            path.unlink(missing_ok=True)
            return
        except OSError:
            if attempt + 1 < tries:
                time.sleep(0.1)


def _copy_into(chosen: Path, db_path: Path) -> None:
    """Puts the backup in place of the database: write it alongside, check it, and then rename it."""
    partial = db_path.with_name(db_path.name + ".restoring")
    partial.unlink(missing_ok=True)
    try:
        with _settled(chosen) as readable:
            source = db_backup._readonly(readable)
            try:
                target = sqlite3.connect(partial)
                try:
                    db_backup.copy_database(source, target)
                    retention.keep_after_restore(target, None)  # The current database is unreadable, so captures stay protected.
                    price_reliability.revalidate_restored(target)  # Recovery has no live quote book.
                    target.commit()
                finally:
                    target.close()
            finally:
                source.close()
        with open(partial, "rb+") as stream:
            os.fsync(stream.fileno())
        db_backup._check(partial)
        os.replace(partial, db_path)
    except BaseException as error:  # On any failure, do not keep the temporary file.
        _discard(partial)
        if isinstance(error, (sqlite3.Error, OSError, db_backup.BackupError)):
            raise _RecoveryRefusal(message_text("engine.recovery.restore_failed")) from error
        raise


def restore(db_path: Path, name: str | None = None, now: datetime | None = None, *, require_problem: bool = False) -> dict:
    """Restores backup `name` (or the newest restorable one). On failure, raises BackupError and replaces nothing."""
    if require_problem:
        _known_state(db_path, require_problem=True)
    if name:
        chosen = next((item for item in copies(db_path) if item.path.name == name), None)
        if chosen is None:
            raise _RecoveryRefusal(message_text("engine.recovery.copy_missing"))
        try:
            _verify(chosen.path)
        except db_backup.BackupError as error:
            raise _RecoveryRefusal(message_text("engine.recovery.copy_unreadable")) from error
    else:
        chosen = next(iter(restorable(db_path)), None)
        if chosen is None:
            raise _RecoveryRefusal(message_text("engine.recovery.no_copy"))
    state = _known_state(db_path, require_problem=require_problem)
    if state == "ok":
        with _settled(chosen.path) as readable:
            saved = db_backup.restore(db_path, readable, now)
        return {"restored": chosen.path.name, "saved": saved.name, "previous_state": state}
    if state == "newer":
        _finish_write(db_path)
    aside = set_aside(db_path, state, now)
    try:
        _copy_into(chosen.path, db_path)
    except BaseException:  # On any failure, expected or unexpected, the app is never left without a database.
        if aside is not None and not db_path.exists():
            _move_group(aside, db_path)  # Moves the database and sidecar files back. Nothing was replaced.
        raise
    return {"restored": chosen.path.name, "saved": aside.name if aside else None, "previous_state": state}


def _known_state(db_path: Path, *, require_problem: bool = False) -> str:
    """Database status for restoring or starting over. If locked or inaccessible, leave everything alone."""
    found = diagnose(db_path, verify_read=True)
    if found["state"] == "unknown":
        raise _RecoveryRefusal(message_text(found["code"], **found["params"]))
    if require_problem and found["state"] == "ok":
        raise _RecoveryRefusal(message_text("engine.recovery.healthy"))
    return found["state"]


def start_fresh(db_path: Path, now: datetime | None = None, *, require_problem: bool = False) -> dict:
    """Preserves the current database and lets the engine create a new one on the next launch."""
    state = _known_state(db_path, require_problem=require_problem)
    if state in ("ok", "newer"):
        _finish_write(db_path)
    aside = set_aside(db_path, state if state != "ok" else "manual", now)
    return {"saved": aside.name if aside else None, "previous_state": state}


def _new_database(db_path: Path, *, require_problem: bool = False) -> dict:
    """Build a valid empty database independently, then preserve the old one and publish the new one."""
    if require_problem:
        _known_state(db_path, require_problem=True)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="truediv-new-", dir=db_path.parent) as folder:
        staged = Path(folder) / db_path.name
        with closing(sqlite3.connect(staged)) as db:
            db_schema.migrate(db)
        with staged.open("rb+") as stream:
            os.fsync(stream.fileno())
        result = start_fresh(db_path, require_problem=require_problem)
        try:
            if sys.platform == "win32":
                staged.rename(db_path)  # Windows rename refuses to overwrite an unexpected file.
            else:
                os.link(staged, db_path)
        except OSError:
            if result["saved"] and not db_path.exists():
                _move_group(db_backup.folder_for(db_path) / result["saved"], db_path)
            raise
    return result


def _report_failure(db_path: Path, error: Exception) -> MessageText:
    if not isinstance(error, _RecoveryRefusal) or error.__cause__ is not None:
        note(db_path, f"Falha no comando de recuperação do banco.\n{stack(error)}")
    if disk_full(error):
        return message_text("engine.recovery.disk_full")
    if isinstance(error, _RecoveryRefusal):
        return error.args[0]
    if isinstance(error, db_backup.BackupBusy) or classify(error) is Trouble.BUSY:
        return _LOCKED
    return message_text("engine.recovery.failed")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Recuperação do banco do TrueDiv que não abre.")
    parser.add_argument("--db", type=Path, default=Path("data/truediv.db"))
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="estado do banco e cópias restauráveis")
    restore_cmd = sub.add_parser("restore", help="restaura a cópia mais nova restaurável (ou a do nome)")
    restore_cmd.add_argument("name", nargs="?")
    new_cmd = sub.add_parser("new", help="guarda o banco atual e prepara um banco vazio")
    for command in (restore_cmd, new_cmd):
        command.add_argument("--require-problem", action="store_true", help="recusa a operação se o banco estiver saudável")
    args = parser.parse_args(argv)

    def out(payload: dict) -> None:
        print(wire.dumps({"type": f"db_{args.command}", **payload}))

    lock = None
    if args.command != "status":
        lock = engine_lock.hold()
        if lock is None:
            out({"ok": False, **say("engine.recovery.engine_open")})
            return 2
    try:
        if args.command == "status":
            status = diagnose(args.db, verify_read=True)
            status.pop("error", None)
            out({**status, "app_schema": SCHEMA_VERSION,
                 "backups": [{"name": b.path.name, "kind": b.kind, "at": b.at.isoformat()} for b in restorable(args.db)]})
            return 0
        if args.command == "restore":
            result = restore(args.db, args.name, require_problem=args.require_problem)
        else:
            result = _new_database(args.db, require_problem=args.require_problem)
    except (db_backup.BackupError, sqlite3.Error, OSError) as error:
        out({"ok": False, **_report_failure(args.db, error).fields})
        return 1
    finally:
        if lock is not None:
            lock.release()
    out({"ok": True, **result})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
