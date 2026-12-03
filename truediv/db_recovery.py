"""Recuperação do banco que não abre (F6 da auditoria de 2026-11-28). Tudo local, sem apagar nada.

O banco que não abre (corrompido, ou de uma versão mais nova do app: `NewerSchemaError`) deixava o motor em
laço. Agora o motor sai com `DB_PROBLEM_EXIT`, depois de mandar uma mensagem `db_problem` com o que fazer, e o
Electron para de reiniciar e mostra a mensagem na faixa "Motor parado". A saída vem por estes comandos, com o
TrueDiv fechado:

    truediv-engine.exe db-status          (ou python -m truediv.db_recovery status)
    truediv-engine.exe restore [NOME]     (ou python -m truediv.db_recovery restore [NOME])
    truediv-engine.exe new-db             (ou python -m truediv.db_recovery new)

- `restore` restaura a cópia de `data/backups/` pedida pelo nome ou, sem nome, a mais nova que abre e que este
  app conhece: as diárias, as `pre_migration` e as `pre_restore` que o motor já faz e o banco que o `new-db` (ou
  outra recuperação) guardou, se ele abre. Sem isso, quem rodasse `new-db` por engano perdia o que houve desde a
  última diária.
- `new-db` deixa o motor criar um banco novo na próxima abertura.
- Nos dois, o banco que não abre é guardado em `data/backups/truediv-<data>-set_aside-<motivo>.db` (com os
  `-wal`/`-shm`/`-journal` ao lado), nunca apagado. A rotação das cópias não mexe nesses arquivos.
- Com o banco são, `restore` usa a restauração de sempre (`db_backup.restore`, que guarda o atual como
  `pre_restore`).

Banco que ficou no meio de uma gravação (processo morto, queda de energia: há um `-journal` ou `-wal` ao lado) não é
"ocupado" nem "corrompido": o SQLite completa a recuperação ao abrir para gravar. Aqui ele é conferido numa cópia
temporária já recuperada (`_settled`), e o original não é tocado. Só na hora de guardar o banco a recuperação é
completada nele mesmo (`_finish_write`): guardar é mover **um** arquivo, e uma queda não separa o banco do que falta nele.

`restore` e `new-db` seguram a trava do motor até o fim: o app não abre no meio da troca. Cada comando imprime uma
linha JSON e sai com 0 (feito), 1 (não feito) ou 2 (TrueDiv aberto).
"""

import argparse
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import time
from tempfile import TemporaryDirectory

from truediv import db_backup, db_busy, engine_lock, retention, wire
from truediv.db_schema import SCHEMA_VERSION
from truediv.db_trouble import Trouble, classify, disk_full
from truediv.engine_guard import note, stack

DB_PROBLEM_EXIT = 76  # o processo principal reconhece: banco que não abre, não reinicia o motor
SIDE_FILES = ("-wal", "-shm", "-journal")
_ASIDE = re.compile(r"^truediv-(\d{8}-\d{6})-set_aside-([a-z]+)(?:-(\d+))?\.db$")
_RETRY = "Feche o TrueDiv, pause a sincronização (OneDrive, Dropbox) ou o antivírus na pasta do banco e tente de novo."
_LOCKED = f"O banco está ocupado, travado por outro programa. {_RETRY}"
_INACCESSIBLE = f"Não foi possível acessar o banco com segurança. {_RETRY}"


class _RecoveryRefusal(db_backup.BackupError):
    """Mensagem de recuperação pronta para o usuário, com a causa técnica separada."""


def _half_written(path: Path) -> list[Path]:
    """O que uma gravação interrompida deixou ao lado do banco."""
    sides = [path.with_name(path.name + suffix) for suffix in ("-journal", "-wal")]
    return [side for side in sides if side.exists() and side.stat().st_size]


def _finish_write(path: Path) -> None:
    """Completa no próprio banco a gravação que ficou pela metade, como o SQLite faz ao abrir. Se não der: BackupError,
    e nada foi movido."""
    if not _half_written(path):
        return
    message = "Não foi possível concluir a última gravação do banco e nada foi trocado. Tente de novo."
    try:
        db = sqlite3.connect(path, timeout=1.0)
        try:
            db.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
            db.execute("PRAGMA journal_mode = DELETE")  # o que estava no -wal entra no arquivo
        finally:
            db.close()
    except sqlite3.Error as error:
        raise _RecoveryRefusal(message) from error
    if _half_written(path):
        raise _RecoveryRefusal(message)


@contextmanager
def _settled(path: Path) -> Iterator[Path]:
    """Um arquivo que se lê sem gravar nada no original: ele mesmo ou, se uma gravação ficou pela metade ao lado dele,
    uma cópia temporária já recuperada pelo SQLite."""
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
            db.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()  # abrir e ler completa a recuperação
            db.execute("PRAGMA journal_mode = DELETE")  # o que estava no -wal entra no arquivo
        finally:
            db.close()
        yield copy


def _read_payloads(db: sqlite3.Connection) -> None:
    """O quick_check pode deixar de ler o conteúdo da última página de overflow."""
    tables = db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND rootpage > 0").fetchall()
    db.text_factory = bytes
    for (name,) in tables:
        identifier = name.replace('"', '""')
        for _ in db.execute(f'SELECT * FROM main."{identifier}" NOT INDEXED'):
            pass


def _unknown(error: BaseException) -> dict:
    locked = isinstance(error, BlockingIOError) or classify(error) is Trouble.BUSY
    return {"state": "unknown", "schema": None, "error": getattr(error, "sqlite_errorname", None) or type(error).__name__,
            "message": _LOCKED if locked else _INACCESSIBLE}


def _probe(path: Path) -> dict | None:
    try:
        db_busy.probe_exclusive(path)
    except OSError as error:
        return _unknown(error)
    return None


def _diagnose_once(db_path: Path, verify_read: bool) -> tuple[dict, bool]:
    """Diagnóstico e indicação de erro de leitura com as duas sondas livres."""
    if verify_read and (blocked := _probe(db_path)) is not None:
        return blocked, False
    read_error = False
    try:
        with _unlocked(db_path) as readable:
            db = sqlite3.connect(f"file:{readable.as_posix()}?mode=ro", uri=True, timeout=1.0)
            try:
                schema = int(db.execute("PRAGMA user_version").fetchone()[0])
                result = db.execute("PRAGMA quick_check").fetchone()[0]
                if verify_read and result == "ok" and schema <= SCHEMA_VERSION:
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
        state = ("newer" if schema > SCHEMA_VERSION else "ok") if result == "ok" else "corrupt"
        found = {"state": state, "schema": schema}
    if verify_read and (blocked := _probe(db_path)) is not None:
        return blocked, False
    return found, read_error


def diagnose(db_path: Path, *, verify_read: bool = False) -> dict:
    """Diagnóstico do banco. Com `verify_read`, repete uma falha de leitura com sondas antes e depois."""
    if not db_path.exists():
        return {"state": "missing", "schema": None}
    found, read_error = _diagnose_once(db_path, verify_read)
    if not read_error:
        return found
    repeated, read_error = _diagnose_once(db_path, verify_read)
    if read_error:
        return {"state": "corrupt", "schema": None}
    # Uma leitura bem-sucedida na repetição confirma que a falha foi transitória. Recusa trocar o banco nesta chamada.
    return found if repeated["state"] in ("ok", "newer") else repeated


@contextmanager
def _unlocked(db_path: Path) -> Iterator[Path]:
    """O banco de verdade, para conferir. Só o que ficou no meio de uma gravação é lido numa cópia: com outro programa
    usando o banco, o `-journal` ao lado é dele, e a leitura diz que está ocupado."""
    try:
        db = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True, timeout=1.0)
        try:
            db.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
        finally:
            db.close()
    except sqlite3.OperationalError as error:
        if classify(error) is not Trouble.UNAVAILABLE:
            raise
        with _settled(db_path) as readable:
            yield readable
        return
    yield db_path


def copies(db_path: Path) -> list[db_backup.Backup]:
    """As cópias do motor e os bancos guardados (`set_aside`), da mais nova para a mais velha."""
    folder = db_backup.folder_for(db_path)
    found, serials = db_backup.list_backups(folder), {}
    for path in folder.glob("truediv-*-set_aside-*.db") if folder.exists() else []:
        match = _ASIDE.match(path.name)
        if match:
            found.append(db_backup.Backup(path, "set_aside", datetime.strptime(match.group(1), "%Y%m%d-%H%M%S")))
            serials[path] = int(match.group(3) or 0)  # dois bancos guardados no mesmo segundo
    return sorted(found, key=lambda item: (item.at, serials.get(item.path, 0), item.path.name), reverse=True)


def _verify(path: Path) -> None:
    """A cópia abre, está inteira e é de um esquema conhecido. Senão: BackupError."""
    try:
        with _settled(path) as readable:
            db_backup._check(readable)
    except (sqlite3.Error, OSError) as error:
        raise db_backup.BackupError(f"cópia ilegível ({type(error).__name__})") from error


def restorable(db_path: Path) -> list[db_backup.Backup]:
    """Cópias que abrem e que este app conhece, da mais nova para a mais velha."""
    found = []
    for item in copies(db_path):
        try:
            _verify(item.path)
        except db_backup.BackupError:
            continue
        found.append(item)
    return found


def _command(frozen: bool, name: str) -> str:
    if frozen:
        return f"truediv-engine.exe {'new-db' if name == 'new' else name}"
    return f"python -m truediv.db_recovery {name}"


def problem(db_path: Path, frozen: bool | None = None, *, verify_read: bool = False) -> dict | None:
    """Mensagem `db_problem` para o banco que não abre; None se ele abre ou se o estado é desconhecido (travado,
    sem permissão, erro de disco): aí o erro segue o caminho normal, com traceback e reinício."""
    frozen = bool(getattr(sys, "frozen", False)) if frozen is None else frozen
    state = (diagnose(db_path, verify_read=True) if verify_read else diagnose(db_path))["state"]
    if state not in ("corrupt", "newer"):
        return None
    backups = restorable(db_path)
    latest = backups[0] if backups else None
    if state == "newer":
        text = "O banco do TrueDiv é de uma versão mais nova do app. Instale a versão mais nova do TrueDiv."
    else:
        text = "O banco do TrueDiv está corrompido e não abre."
    if latest:
        text += (f" Para voltar à cópia de {latest.at:%d/%m %H:%M}, feche o TrueDiv e rode "
                 f"\"{_command(frozen, 'restore')}\".")
    else:
        text += " Não há cópia que este app consiga abrir."
    text += f" Para começar um banco novo: \"{_command(frozen, 'new')}\". O banco atual fica guardado, nunca é apagado."
    return {"type": "db_problem", "kind": state, "message": text,
            "latest_backup": {"name": latest.path.name, "at": latest.at.isoformat(), "kind": latest.kind} if latest else None}


def _move_group(source: Path, target: Path) -> None:
    """Move os arquivos de lado do SQLite e depois o banco. Se algo falhar, desfaz o que já foi movido."""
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
    """Move o banco (e os arquivos do SQLite ao lado) para `backups/` com outro nome. Nada é apagado; se a
    troca falhar no meio, tudo volta para onde estava."""
    if not db_path.exists():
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
    """Apaga o temporário da troca. No Windows, um leitor (antivírus, indexador) pode segurá-lo um instante: tenta de
    novo, com teto. Se ainda ficar, a próxima restauração o apaga antes de começar."""
    for attempt in range(tries):
        try:
            path.unlink(missing_ok=True)
            return
        except OSError:
            if attempt + 1 < tries:
                time.sleep(0.1)


def _copy_into(chosen: Path, db_path: Path) -> None:
    """Põe a cópia no lugar do banco: grava ao lado, confere e só então troca de nome."""
    partial = db_path.with_name(db_path.name + ".restoring")
    partial.unlink(missing_ok=True)
    try:
        with _settled(chosen) as readable:
            source = db_backup._readonly(readable)
            try:
                target = sqlite3.connect(partial)
                try:
                    db_backup.copy_database(source, target)
                    retention.keep_after_restore(target, None)  # o banco atual não se lê: as capturas ficam protegidas
                    target.commit()
                finally:
                    target.close()
            finally:
                source.close()
        with open(partial, "rb+") as stream:
            os.fsync(stream.fileno())
        db_backup._check(partial)
        os.replace(partial, db_path)
    except BaseException as error:  # qualquer falha: o temporário não fica
        _discard(partial)
        if isinstance(error, (sqlite3.Error, OSError, db_backup.BackupError)):
            raise _RecoveryRefusal(f"Operação de restauração não feita. {_RETRY}") from error
        raise


def restore(db_path: Path, name: str | None = None, now: datetime | None = None) -> dict:
    """Restaura a cópia `name` (ou a mais nova restaurável). Falha: BackupError, nada trocado."""
    if name:
        chosen = next((item for item in copies(db_path) if item.path.name == name), None)
        if chosen is None:
            raise _RecoveryRefusal("Cópia não encontrada em data/backups.")
        try:
            _verify(chosen.path)
        except db_backup.BackupError as error:
            raise _RecoveryRefusal("Não foi possível abrir a cópia escolhida. Escolha outra cópia e tente de novo.") from error
    else:
        chosen = next(iter(restorable(db_path)), None)
        if chosen is None:
            raise _RecoveryRefusal("Não há cópia que este app consiga abrir.")
    state = _known_state(db_path)
    if state == "ok":
        with _settled(chosen.path) as readable:
            saved = db_backup.restore(db_path, readable, now)
        return {"restored": chosen.path.name, "saved": saved.name, "previous_state": state}
    if state == "newer":
        _finish_write(db_path)
    aside = set_aside(db_path, state, now) if state != "missing" else None
    try:
        _copy_into(chosen.path, db_path)
    except BaseException:  # qualquer falha, prevista ou não: o app nunca fica sem banco
        if aside is not None and not db_path.exists():
            _move_group(aside, db_path)  # devolve o banco e os arquivos de lado: nada trocado
        raise
    return {"restored": chosen.path.name, "saved": aside.name if aside else None, "previous_state": state}


def _known_state(db_path: Path) -> str:
    """Estado do banco para restaurar ou recomeçar; travado ou inacessível não mexe em nada."""
    found = diagnose(db_path, verify_read=True)
    if found["state"] == "unknown":
        raise _RecoveryRefusal(found["message"])
    return found["state"]


def start_fresh(db_path: Path, now: datetime | None = None) -> dict:
    """Guarda o banco atual e deixa o motor criar um novo na próxima abertura."""
    state = _known_state(db_path)
    if state in ("ok", "newer"):
        _finish_write(db_path)
    aside = set_aside(db_path, state if state != "ok" else "manual", now)
    return {"saved": aside.name if aside else None, "previous_state": state}


def _report_failure(db_path: Path, error: Exception) -> str:
    if not isinstance(error, _RecoveryRefusal) or error.__cause__ is not None:
        note(db_path, f"Falha no comando de recuperação do banco.\n{stack(error)}")
    if disk_full(error):
        return "Não há espaço para concluir a operação no banco. Libere espaço no disco e tente de novo."
    if isinstance(error, _RecoveryRefusal):
        return error.args[0]
    if isinstance(error, db_backup.BackupBusy) or classify(error) is Trouble.BUSY:
        return _LOCKED
    return f"Não foi possível concluir a operação no banco. {_RETRY}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Recuperação do banco do TrueDiv que não abre.")
    parser.add_argument("--db", type=Path, default=Path("data/truediv.db"))
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="estado do banco e cópias restauráveis")
    restore_cmd = sub.add_parser("restore", help="restaura a cópia mais nova restaurável (ou a do nome)")
    restore_cmd.add_argument("name", nargs="?")
    sub.add_parser("new", help="guarda o banco atual e começa um novo na próxima abertura")
    args = parser.parse_args(argv)

    def out(payload: dict) -> None:
        print(wire.dumps({"type": f"db_{args.command}", **payload}))

    lock = None
    if args.command != "status":
        lock = engine_lock.hold()
        if lock is None:
            out({"ok": False, "message": "Feche o TrueDiv antes (o motor está aberto)."})
            return 2
    try:
        if args.command == "status":
            status = diagnose(args.db, verify_read=True)
            status.pop("error", None)
            out({**status, "app_schema": SCHEMA_VERSION,
                 "backups": [{"name": b.path.name, "kind": b.kind, "at": b.at.isoformat()} for b in restorable(args.db)]})
            return 0
        result = restore(args.db, args.name) if args.command == "restore" else start_fresh(args.db)
    except (db_backup.BackupError, sqlite3.Error, OSError) as error:
        out({"ok": False, "message": _report_failure(args.db, error)})
        return 1
    finally:
        if lock is not None:
            lock.release()
    out({"ok": True, **result})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
