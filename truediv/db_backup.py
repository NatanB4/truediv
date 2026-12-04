"""Cópias de segurança do banco do TrueDiv (`truediv.db`) e restauração. Tudo local.

- A cópia usa a API de backup do SQLite: é consistente mesmo com o motor gravando, nunca
  uma cópia do arquivo aberto. Ela vai para um arquivo `.partial`, é conferida
  (`PRAGMA integrity_check`) e só então ganha o nome final. Se falhar no meio (erro,
  disco cheio), o parcial é apagado.
- Tipos: `daily` (uma por dia, a primeira do dia), `manual` (feita a pedido), `pre_migration`
  (antes de migrar o esquema) e `pre_restore` (o banco atual, antes de restaurar outro).
- Rotação das diárias: as 7 mais novas (uma por dia) e, das mais velhas, uma por semana
  nas 4 semanas seguintes. As de antes de migrar e de restaurar: as 5 mais novas de cada.
  As feitas a pedido: as 20 últimas na ordem em que foram feitas. A diária roda a
  rotação geral, inclusive se a gravação falhar. Os outros tipos rodam a própria
  rotação. Cada tipo precisa ter uma cópia válida para que as excedentes saiam.
- Restaurar: confere a cópia (integridade e versão do esquema não mais nova que a do app),
  guarda o banco atual como `pre_restore` e troca o conteúdo pela API de backup (numa
  transação do SQLite: se falhar, o banco atual fica intacto). Só com o motor parado. A pasta das capturas não
  volta com a cópia: a proteção e a retenção restauradas nunca apagam mais do que as do banco atual apagariam.

Uso: python -m truediv.db_backup [--db data/truediv.db] list | backup | restore ARQUIVO [--yes]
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
from truediv import engine_lock, retention
from truediv.db_schema import SCHEMA_VERSION
from truediv.db_trouble import Trouble, classify, disk_full

_LOG = logging.getLogger(__name__)
_LOG.addHandler(logging.NullHandler())  # o motor configura o log, a CLI mostra só a mensagem ao usuário
KINDS = ("daily", "manual", "pre_migration", "pre_restore")
KEEP_DAILY = 7
KEEP_WEEKLY = 4
KEEP_OTHER = 5
KEEP_MANUAL = 20
_MARK_STEP_NS = 2 * 10**9  # o menor passo que a hora de um arquivo guarda em qualquer disco (FAT)
# Sobra da cópia (`.partial`) ou da troca (`.staged.partial`), com os arquivos do SQLite ao lado. Só sai velha: a cópia
# ou a restauração em andamento (de outro processo, como a linha de comando) é mais nova que isso.
_LEFTOVER = re.compile(r"^truediv-\d{8}-\d{6}-(?:daily|manual|pre_migration|pre_restore)(?:\.staged)?\.partial(?:-journal|-wal|-shm)?$")
LEFTOVER_SECONDS = 6 * 3600
_NAME = re.compile(r"^truediv-(\d{8}-\d{6})-(daily|manual|pre_migration|pre_restore)\.db$")


class BackupError(Exception):
    """A cópia ou a restauração não foi feita; nada foi trocado."""


class BackupBusy(BackupError):
    """A cópia não foi feita porque outro programa está com a trava do banco."""


class BackupDamaged(BackupError):
    def __init__(self, message: str, schema: int | None):
        super().__init__(message)
        self.schema = schema


class BackupTooNew(BackupError):
    def __init__(self, schema: int):
        super().__init__(f"cópia de uma versão mais nova do app (esquema {schema} > {SCHEMA_VERSION})")
        self.schema = schema


STEP_PAGES = 256  # a cópia com prazo confere a hora a cada 1 MB (páginas de 4 KB)
TEMPORARY = (".partial", ".restoring")  # nomes dos temporários da cópia e da restauração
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
LOCK_SECONDS = 2.0  # espera pela trava de outro programa numa cópia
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
    """Mantém as recusas conhecidas. A causa de qualquer outra falha fica no log."""
    if isinstance(error, BackupTooNew):
        return say("engine.backup.restore_too_new", schema=error.schema, supported_schema=SCHEMA_VERSION)
    reason = error.args[0] if len(error.args) == 1 else None
    code = _RESTORE_REFUSALS.get(reason) if isinstance(reason, str) else None
    return say(code or "engine.backup.restore_failed")


def report_manual_failure(error: BaseException) -> MessageText:
    """Registra a exceção em tratamento e devolve a mensagem da cópia para o usuário."""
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
    """Cópia pela API de backup do SQLite, com limite de espera. O `Connection.backup` do Python repete para sempre
    enquanto outro programa segura a trava: a cópia diária parava o motor inteiro até ela sair. Com `until` (hora do
    `time.monotonic`), a cópia inteira tem prazo: anda em pedaços e desiste quando ele passa."""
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
    """Cópias da pasta, da mais nova para a mais velha (arquivos fora do padrão são ignorados)."""
    found = []
    for path in folder.glob("truediv-*.db") if folder.exists() else []:
        match = _NAME.match(path.name)
        if match:
            with suppress(ValueError):  # arquivo de nome parecido, mas sem data válida
                found.append(Backup(path, match.group(2), datetime.strptime(match.group(1), "%Y%m%d-%H%M%S")))
    return sorted(found, key=lambda b: (b.at, b.path.name), reverse=True)


def schema_version(path: Path) -> int:
    # `with sqlite3.connect()` não fecha a conexão (só faz commit): no Windows, o arquivo aberto não
    # poderia ser apagado depois pela rotação. Fecha à mão.
    db = _readonly(path)
    try:
        return int(db.execute("PRAGMA user_version").fetchone()[0])
    finally:
        db.close()


def _readonly(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)


def _check(path: Path, until: float | None = None) -> int:
    """A cópia abre, passa no integrity_check e tem versão de esquema que o app conhece."""
    version = None
    try:
        db = _readonly(path)
        try:
            if until is not None:
                db.set_progress_handler(lambda: time.monotonic() >= until, 10_000)
            version = int(db.execute("PRAGMA user_version").fetchone()[0])
            # O SQLite trata um arquivo vazio como um banco novo, com zero páginas.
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
    """Quando a cópia foi feita, em relação às outras: o nome leva a hora do relógio, que pode ter mudado."""
    try:
        return item.path.stat().st_mtime_ns
    except OSError:
        return 0


def backup(db: sqlite3.Connection, folder: Path, kind: str, now: datetime | None = None,
           until: float | None = None) -> Path:
    """Copia o banco e aplica a retenção do tipo. Devolve o caminho ou levanta BackupError."""
    if kind not in KINDS:
        raise ValueError(f"tipo de cópia desconhecido: {kind}")
    return _backup_and_rotate(db, folder, kind, now or datetime.now(), until, rotation_kind=kind)


def _reserve(folder: Path, kind: str, now: datetime) -> tuple[Path, Path]:
    """Reserva o nome da cópia sem abrir um parcial que outra cópia esteja usando."""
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
        if not final.exists():  # pode ter sido publicado enquanto reservávamos o parcial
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
        with suppress(OSError, OverflowError):  # sem a marca, a cópia vale igual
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
    """Diárias retidas, com `backups` da mais nova para a mais velha."""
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
    if made is not None and made in kept and made.exists():  # a gravação já conferiu essa cópia
        return True
    for path in kept:
        if until is not None and time.monotonic() >= until:
            break
        with suppress(BackupError, OSError):
            if path.stat().st_size:  # o SQLite abre arquivo vazio como um banco novo
                _check(path, until)
                return True
    return False


def rotate(folder: Path, now: datetime | None = None, *, kind: str | None = None,
           made: Path | None = None, until: float | None = None, retry: Path | None = None) -> list[Path]:
    """Remove excedentes por tipo quando pelo menos uma das cópias retidas desse tipo é válida."""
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
    for leftover in folder.glob("truediv-*.partial*") if folder.exists() else []:  # sobra de queda no meio (e o -journal)
        if until is not None and time.monotonic() >= until:
            break
        with suppress(OSError):
            if _LEFTOVER.match(leftover.name) and time.time() - leftover.stat().st_mtime > LEFTOVER_SECONDS:
                leftover.unlink()
    return removed


def _try_rotate(folder: Path, kind: str | None, made: Path | None, until: float | None = None,
                retry: Path | None = None) -> None:
    """Uma falha na limpeza não muda o resultado da gravação."""
    try:
        rotate(folder, kind=kind, made=made, until=until, retry=retry.resolve() if retry is not None else None)
    except OSError:
        _LOG.warning("A limpeza das cópias antigas falhou.", exc_info=True)


def daily(db: sqlite3.Connection, folder: Path, now: datetime | None = None,
          until: float | None = None) -> Path | None:
    """Cópia diária, se ainda não houver uma de hoje; depois a rotação. Devolve a cópia nova."""
    now = now or datetime.now()
    if any(b.kind == "daily" and b.at.date() == now.date() for b in list_backups(folder)):
        return None
    return _backup_and_rotate(db, folder, "daily", now, until, rotation_kind=None)


class DailyJob:
    """Cópia diária pelo motor: conferida a cada minuto, feita fora do mapa, uma vez por dia.
    Falha (disco cheio, permissão) vira só uma mensagem para o log: o motor segue."""

    CHECK_SECONDS = 60.0

    def __init__(self, db: sqlite3.Connection, folder: Path) -> None:
        self.db, self.folder, self.next_check = db, folder, 0.0
        self.error: Exception | None = None  # por que a última tentativa não fez a cópia

    def tick(self, now_mono: float, busy: bool) -> str | None:
        if busy or now_mono < self.next_check:
            return None
        self.next_check = now_mono + self.CHECK_SECONDS
        return self._make()

    def last(self, until: float) -> str | None:
        """A última chance antes de o app fechar, com prazo (hora do `time.monotonic`)."""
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


def restore(db_path: Path, chosen: Path, now: datetime | None = None) -> Path:
    """Troca o banco pelo da cópia; antes guarda o atual como `pre_restore`. Devolve essa guarda.

    O motor precisa estar parado (quem chama confere). Falha: BackupError, banco atual intacto."""
    chosen = Path(chosen)
    if any(mark in chosen.name.lower() for mark in TEMPORARY):  # o Windows não diferencia maiúsculas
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
        staged = saved.with_suffix(".staged.partial")  # a rotação limpa a sobra de uma queda no meio
        try:
            _stage(chosen, staged, current)
            if _version(current) != seen:  # outro programa gravou: a guarda e as chaves preparadas já não valem
                raise BackupError(CHANGED)
            source = _readonly(staged)
            try:
                _hold(current)
                if _version(current) != seen:  # a última conferência, já com a trava: nada grava até a troca acabar
                    raise BackupError(CHANGED)
                copy_database(source, current)  # escreve numa transação do destino: tudo ou nada
                restored = True
            finally:
                source.close()
        except (sqlite3.Error, OSError) as error:
            raise BackupError(_APPLY_FAILED) from error
        finally:
            with suppress(OSError):  # arquivo preso: a rotação limpa a sobra
                staged.unlink(missing_ok=True)
    finally:
        current.close()
        # A cópia escolhida fica até ser usada; se a troca falhar, ela ainda serve para tentar de novo.
        _try_rotate(folder, "pre_restore", saved, retry=None if restored else chosen)
    return saved


def _hold(db: sqlite3.Connection) -> None:
    """Trava o banco até a conexão fechar (`locking_mode` EXCLUSIVE): ninguém lê nem grava entre a última conferência
    e o fim da troca. Outro programa com o banco: BackupBusy, nada trocado."""
    db.execute("PRAGMA locking_mode = EXCLUSIVE")
    try:
        db.execute("BEGIN EXCLUSIVE")
    except sqlite3.OperationalError as error:
        raise BackupBusy(_RESTORE_BUSY) from error
    db.commit()  # a trava fica: no modo EXCLUSIVE ela só sai quando a conexão fecha


def _version(db: sqlite3.Connection) -> int:
    """Muda quando outra conexão grava no banco (PRAGMA data_version)."""
    return int(db.execute("PRAGMA data_version").fetchone()[0])


def _stage(chosen: Path, staged: Path, current: sqlite3.Connection) -> None:
    """A cópia escolhida, num arquivo à parte, já com as chaves das capturas que não apagam mais do que o banco atual
    apagaria (`retention.keep_after_restore`): a troca leva tudo junto, e uma queda no meio não reativa a cópia."""
    try:
        keys = retention.capture_keys(current)
    except sqlite3.Error:
        keys = None  # o atual não diz: na dúvida, a proteção fica ligada
    staged.unlink(missing_ok=True)
    source, target = _readonly(chosen), sqlite3.connect(staged)
    try:
        copy_database(source, target)
        retention.keep_after_restore(target, keys)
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
    lock = engine_lock.hold()  # segura até o fim: nem o app nem outra restauração mexem no banco no meio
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
