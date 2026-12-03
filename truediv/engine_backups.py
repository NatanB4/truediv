"""Parte do `Engine` das cópias do banco pela dashboard (Configurações › Cópias de segurança).

Usa só as funções de `truediv/db_backup.py` (as mesmas da CLI): listar, fazer uma cópia agora e
restaurar. A restauração só aceita uma cópia da própria pasta, escolhida pelo nome que a lista
mostrou, e precisa de `confirm: true`. Ela fecha o banco, guarda o atual como `pre_restore`, troca
o conteúdo e encerra o motor com `RESTART_EXIT`: o Electron sobe um motor novo, que abre o banco
restaurado do zero (nada do que estava em memória volta a ser gravado por cima).
"""

from collections.abc import Callable
from concurrent.futures import Future
from contextlib import suppress
from pathlib import Path
import sqlite3
from threading import Thread
from time import monotonic

from truediv import db_backup
from truediv.db_schema import SCHEMA_VERSION
from truediv.engine_guard import stack

BACKUP_COMMANDS = {"backups", "backup_now", "backup_restore"}
RESTART_EXIT = 75  # o processo principal reconhece: banco restaurado, reinicia o motor já
MANUAL_REPEAT_SECONDS = 10  # cobre a rajada do QA (30 cliques a cada 250 ms)


NOT_SAVED = ("Restauração não feita: há mapas lidos que ainda não foram gravados (disco cheio ou banco travado), e eles se "
             "perderiam. Libere espaço ou feche o programa que abriu o banco e tente de novo. Nada foi alterado.")
DAMAGED = "Cópia danificada: não dá para restaurar"
TOO_NEW = "Cópia de uma versão mais nova do app: atualize o TrueDiv para restaurar."
UNCHECKED = "Não foi possível conferir esta cópia agora."


def backup_reply_fields(message: dict) -> dict:
    request_id = message.get("backup_id")
    return {"backup_id": request_id} if isinstance(request_id, str) and len(request_id) == 36 else {}


BackupChecks = dict[tuple[Path, int, int], tuple[int | None, str | None]]


def _check_backup(path: Path, log: Callable[[str], None]) -> tuple[int | None, str | None]:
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
        except FileNotFoundError:  # a rotação pode tirar uma cópia enquanto a pasta é listada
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
                      "size": size, "schema": schema, "restorable": reason is None, "reason": reason})
    return {"type": "backups", "items": items, "schema": SCHEMA_VERSION}, checks


class BackupMixin:
    """Usa `store`, `emit`, `log` e `publish` do `Engine`."""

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
        """Atende o comando; True quando o motor precisa encerrar (restauração feita)."""
        if command == "backups":
            self._reply_backup_list({})
            return False
        if command == "backup_now":
            reply = backup_reply_fields(message)
            try:
                path, reused = self._manual_backup()
            except (db_backup.BackupError, OSError, sqlite3.Error) as error:
                self.emit({"type": "error", "cmd": command, "message": db_backup.report_manual_failure(error), **reply})
            else:
                result = "Cópia já feita agora" if reused else "Cópia feita"
                self.emit({"type": "notice", "message": f"{result}: {path.name}.", **reply})
            self._reply_backup_list(reply)
            return False
        return self._backup_restore(message)

    def _manual_backup(self) -> tuple[Path, bool]:
        db = self.store.db
        # total_changes cobre gravações da própria conexão. data_version cobre commits de outras conexões.
        # Leitura antes da cópia: se houver um commit durante a cópia, o próximo pedido fará outra por precaução.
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
        """Grava o que falta; False se algo continua só na memória (restaurar encerra o motor, e isso se perderia)."""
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
            self.emit({"type": "error", "message": "Escolha uma cópia da lista e confirme a restauração."})
            return False
        _, reason = _check_backup(chosen.path, self._backup_log)  # a lista pode estar desatualizada: confira sem o cache
        if reason is not None:
            self._backup_checks = {key: check for key, check in (self._backup_checks or {}).items() if key[0] != chosen.path}
            self.emit({"type": "error", "message": reason, "backup_name": chosen.path.name})
            return False
        if not self._everything_saved():
            self.log("Restauração recusada: há mapas por gravar.", show=False)
            self.emit({"type": "error", "message": NOT_SAVED})
            return False
        self.store.close()  # o motor para de gravar; o próximo motor abre o banco restaurado
        self.exit_code = RESTART_EXIT  # daqui em diante o motor encerra de qualquer jeito: o banco está fechado
        try:
            saved = db_backup.restore(self.store.path, chosen.path)
        except db_backup.BackupError as error:
            self.log(f"Restauração não feita:\n{stack(error)}", show=False)
            self.emit({"type": "error", "message": f"Restauração não feita: {error}. O banco atual ficou como estava."})
        except Exception as error:  # noqa: BLE001 - pilha no log e o motor encerra mesmo assim
            self.log(f"Restauração falhou:\n{stack(error)}", show=False)
            self.emit({"type": "error", "message": "A restauração falhou. O motor está reiniciando; confira as cópias."})
        else:
            self.log(f"Banco restaurado de {chosen.path.name}; o anterior ficou em {saved.name}.", show=False)
            self.emit({"type": "backup_restored", "name": chosen.path.name, "saved": saved.name,
                       "message": f"Banco restaurado da cópia de {chosen.at:%d/%m %H:%M}. O anterior ficou guardado "
                                  f"({saved.name}). O motor está reiniciando."})
        return True  # mesmo na falha: o banco foi fechado, um motor novo reabre limpo


class BackgroundBackupMixin(BackupMixin):
    """Confere a lista fora do laço. Só o laço atualiza o cache e responde ao overlay."""

    _backup_scan: tuple[Future[tuple[dict, BackupChecks]], BackupChecks | None, dict] | None = None
    _backup_pending: dict | None = None

    def _reply_backup_list(self, reply: dict) -> None:
        if self._backup_scan is not None:
            # Uma cópia manual pode ter chegado depois de a thread ler a pasta.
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
        except Exception as error:  # noqa: BLE001 - a resposta nunca leva a exceção da thread
            self._backup_log(f"Falha ao listar cópias:\n{stack(error)}")
            listing = {"type": "error", "cmd": "backups", "message": "Não foi possível conferir as cópias agora."}
        else:
            if self._backup_checks is previous:
                self._backup_checks = checks
            else:
                pending = pending or {}  # a restauração invalidou o cache enquanto a lista rodava
        if pending is not None:
            self._reply_backup_list({**reply, **pending})
        else:
            self.emit({**listing, **reply})
