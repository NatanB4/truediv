"""The part of `Engine` that manages database backups from the dashboard (Settings › Backups).

Uses only the functions in `truediv/db_backup.py` (shared with the CLI): list, back up now, and
restore. Restore accepts only a backup in its own folder, selected by the name displayed in the list,
and requires `confirm: true`. It closes the database, saves the current one as `pre_restore`, replaces
its contents, and exits the engine with `RESTART_EXIT`. Electron starts a new engine that opens the restored
database from scratch, so nothing previously in memory is written back over it.
"""

from collections.abc import Callable
from concurrent.futures import Future
from contextlib import suppress
from pathlib import Path
import sqlite3
from threading import Thread
from time import monotonic

from truediv.messages import MessageText, message_text, say
from truediv import db_backup
from truediv.db_schema import SCHEMA_VERSION
from truediv.engine_guard import stack

BACKUP_COMMANDS = {"backups", "backup_now", "backup_restore"}
RESTART_EXIT = 75  # The main process recognizes this code and immediately restarts the engine after the database is restored.
MANUAL_REPEAT_SECONDS = 10  # Covers the QA burst (30 clicks at 250 ms intervals).


NOT_SAVED = message_text("engine.backup.pending_writes")
DAMAGED = message_text("engine.backup.damaged")
TOO_NEW = message_text("engine.backup.too_new")
UNCHECKED = message_text("engine.backup.unchecked")


def backup_reply_fields(message: dict) -> dict:
    request_id = message.get("backup_id")
    return {"backup_id": request_id} if isinstance(request_id, str) and len(request_id) == 36 else {}


BackupChecks = dict[tuple[Path, int, int], tuple[int | None, MessageText | None]]


def _check_backup(path: Path, log: Callable[[str], None]) -> tuple[int | None, MessageText | None]:
    try:
        return db_backup._check(path), None
    except db_backup.BackupDamaged as error:
        return error.schema, DAMAGED
    except db_backup.BackupTooNew as error:
        return error.schema, TOO_NEW
    except (db_backup.BackupError, OSError) as error:
        log(f"Falha ao conferir cópia:\n{stack(error)}")
        return None, UNCHECKED


def _scan_backups(folder: Path, previous: BackupChecks, log: Callable[[str], None]) -> tuple[dict, BackupChecks]:
    checks = {}
    items = []
    for item in db_backup.list_backups(folder):
        try:
            stat = item.path.stat()
        except FileNotFoundError:  # Rotation may remove a backup while the folder is being listed.
            continue
        except OSError:
            size, schema, reason = None, None, UNCHECKED
        else:
            size = stat.st_size
            key = item.path, size, stat.st_mtime_ns
            if key in previous:
                schema, reason = previous[key]
            else:
                schema, reason = _check_backup(item.path, log)
                try:
                    after = item.path.stat()
                except OSError:
                    schema, reason = None, UNCHECKED
                else:
                    if (after.st_size, after.st_mtime_ns) != (size, stat.st_mtime_ns):
                        size, schema, reason = after.st_size, None, UNCHECKED
            if reason != UNCHECKED:
                checks[key] = schema, reason
        items.append({"name": item.path.name, "kind": item.kind, "at": item.at.isoformat(),
                      "size": size, "schema": schema, "restorable": reason is None, "reason": reason,
                      **({"reason_message": reason.fields} if reason is not None else {})})
    return {"type": "backups", "items": items, "schema": SCHEMA_VERSION}, checks


class BackupMixin:
    """Uses `store`, `emit`, `log`, and `publish` from `Engine`."""

    exit_code = 0
    _last_manual: tuple[sqlite3.Connection, tuple[int, int], float, Path] | None = None
    _backup_checks: BackupChecks | None = None

    def _backup_folder(self):
        return db_backup.folder_for(self.store.path)

    def _backup_log(self, text: str) -> None:
        self.log(text, show=False)

    def _reply_backup_list(self, reply: dict) -> None:
        listing, self._backup_checks = _scan_backups(self._backup_folder(), self._backup_checks or {}, self._backup_log)
        self.emit({**listing, **reply})

    def _backup_command(self, command: str, message: dict) -> bool:
        """Handles the command. True when the engine needs to exit (restore complete)."""
        if command == "backups":
            self._reply_backup_list({})
            return False
        if command == "backup_now":
            reply = backup_reply_fields(message)
            try:
                path, reused = self._manual_backup()
            except (db_backup.BackupError, OSError, sqlite3.Error) as error:
                self.emit({"type": "error", "cmd": command, **db_backup.report_manual_failure(error).fields, **reply})
            else:
                result = (say("engine.backup.copy_reused", filename=path.name) if reused
                          else say("engine.backup.copied", filename=path.name))
                self.emit({"type": "notice", **result, **reply})
            self._reply_backup_list(reply)
            return False
        return self._backup_restore(message)

    def _manual_backup(self) -> tuple[Path, bool]:
        db = self.store.db
        # total_changes covers writes by this connection. data_version covers commits by other connections.
        # Read before taking the backup. If a commit lands during the copy, the next request will make another backup as a precaution.
        version = db.total_changes, int(db.execute("PRAGMA data_version").fetchone()[0])
        if self._last_manual is not None:
            connection, copied_version, at, path = self._last_manual
            if connection is db and copied_version == version and monotonic() - at < MANUAL_REPEAT_SECONDS:
                with suppress(OSError):
                    if path.is_file():
                        return path, True
        made = db_backup.backup(db, self._backup_folder(), "manual")
        self._last_manual = db, version, monotonic(), made
        return made, False

    def _everything_saved(self) -> bool:
        """Saves outstanding data. False if anything remains only in memory (restore exits the engine, so that data would be lost)."""
        persist, waiting = getattr(self, "_persist", None), getattr(self, "_persist_waiting", None)
        if persist is None or waiting is None:
            return True
        persist()
        waiting()
        strategy = self._strategy
        return not (self.__dict__.get("_unsaved") or self._late_reads or (strategy is not None and strategy.changed))

    def _backup_restore(self, message: dict) -> bool:
        name = message.get("name")
        chosen = next((b for b in db_backup.list_backups(self._backup_folder()) if b.path.name == name), None)
        if message.get("confirm") is not True or chosen is None:
            self.emit({"type": "error", **say("engine.backup.restore_confirm")})
            return False
        _, reason = _check_backup(chosen.path, self._backup_log)  # The list may be stale. Check without the cache.
        if reason is not None:
            self._backup_checks = {key: check for key, check in (self._backup_checks or {}).items() if key[0] != chosen.path}
            self.emit({"type": "error", **reason.fields, "backup_name": chosen.path.name})
            return False
        if not self._everything_saved():
            self.log("Restauração recusada: há mapas por gravar.", show=False)
            self.emit({"type": "error", **NOT_SAVED.fields})
            return False
        reliability = getattr(getattr(self, "payloads", None), "price_reliability", None)
        self.store.close()  # The engine stops writing. The next engine opens the restored database.
        self.exit_code = RESTART_EXIT  # From here the engine exits either way because the database is closed.
        try:
            saved = db_backup.restore(self.store.path, chosen.path, market=reliability.market if reliability else None)
        except db_backup.BackupError as error:
            self.log(f"Restauração não feita:\n{stack(error)}", show=False)
            self.emit({"type": "error", **db_backup.restore_failure(error)})
        except Exception as error:  # noqa: BLE001 - Log the stack trace and continue engine shutdown.
            self.log(f"Restauração falhou:\n{stack(error)}", show=False)
            self.emit({"type": "error", **say("engine.backup.restore_restarting")})
        else:
            self.log(f"Banco restaurado de {chosen.path.name}; o anterior ficou em {saved.name}.", show=False)
            self.emit({"type": "backup_restored", "name": chosen.path.name, "saved": saved.name,
                       **say("engine.backup.restored", at=chosen.at.astimezone().isoformat(), filename=saved.name)})
        return True  # Even after failure, the database is closed and a new engine reopens it cleanly.


class BackgroundBackupMixin(BackupMixin):
    """Checks the list outside the loop. Only the loop updates the cache and replies to the overlay."""

    _backup_scan: tuple[Future[tuple[dict, BackupChecks]], BackupChecks | None, dict] | None = None
    _backup_pending: dict | None = None

    def _reply_backup_list(self, reply: dict) -> None:
        if self._backup_scan is not None:
            # A manual backup may have appeared after the thread read the folder.
            self._backup_pending = {**(self._backup_pending or {}), **reply}
            return
        folder, previous = self._backup_folder(), self._backup_checks
        log = self.background_logs.put
        result = Future()

        def scan() -> None:
            try:
                result.set_result(_scan_backups(folder, previous or {}, log))
            except BaseException as error:
                result.set_exception(error)

        Thread(target=scan, name="backup-list", daemon=True).start()
        self._backup_scan = result, previous, reply

    def _poll_backup_list(self) -> None:
        scan = self._backup_scan
        if scan is None or not scan[0].done():
            return
        result, previous, reply = scan
        pending = self._backup_pending
        self._backup_scan = self._backup_pending = None
        try:
            listing, checks = result.result()
        except Exception as error:  # noqa: BLE001 - Keep worker exceptions out of the response.
            self._backup_log(f"Falha ao listar cópias:\n{stack(error)}")
            listing = {"type": "error", "cmd": "backups", **say("engine.backup.list_failed")}
        else:
            if self._backup_checks is previous:
                self._backup_checks = checks
            else:
                pending = pending or {}  # Restoration invalidated the cache while the list was running.
        if pending is not None:
            self._reply_backup_list({**reply, **pending})
        else:
            self.emit({**listing, **reply})
