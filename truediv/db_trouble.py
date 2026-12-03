"""Que tipo de problema uma exceção do banco ou do disco é. "Não consegui abrir agora" não é "corrompido".

Travado por outro programa e disco cheio passam: o que não gravou fica guardado e é tentado de novo. Só
`SQLITE_CORRUPT` e `SQLITE_NOTADB` provam um banco estragado. Permissão, erro de E/S e arquivo que não abre
(OneDrive, antivírus, rede) são estado desconhecido, nunca corrupção.
"""

from enum import StrEnum
import errno
import sqlite3


class Trouble(StrEnum):
    BUSY = "busy"  # outro programa com a trava do banco
    FULL = "full"  # disco cheio
    UNAVAILABLE = "unavailable"  # sem permissão, não abre ou erro de E/S
    CORRUPT = "corrupt"
    OTHER = "other"


CORRUPT_ERRORS = ("SQLITE_CORRUPT", "SQLITE_NOTADB")
_UNAVAILABLE = ("SQLITE_IOERR", "SQLITE_CANTOPEN", "SQLITE_READONLY", "SQLITE_PERM", "SQLITE_PROTOCOL", "SQLITE_AUTH")
# Sem o nome do erro (exceção montada à mão ou Python sem `sqlite_errorname`): o texto do SQLite.
_TEXTS = ((Trouble.BUSY, ("database is locked", "database table is locked", "database schema is locked")),
          (Trouble.FULL, ("database or disk is full",)),
          (Trouble.CORRUPT, ("database disk image is malformed", "file is not a database")),
          (Trouble.UNAVAILABLE, ("disk I/O error", "unable to open database file", "attempt to write a readonly database")))
_WIN_FULL = (39, 112)  # ERROR_HANDLE_DISK_FULL e ERROR_DISK_FULL: o primeiro não vira ENOSPC no Python


def disk_full(error: BaseException | None) -> bool:
    """SQLite sem espaço (SQLITE_FULL) ou arquivo sem espaço (ENOSPC, cota), inclusive como causa de outro erro
    (`raise BackupError(...) from error`)."""
    for _ in range(5):
        if error is None:
            return False
        if isinstance(error, sqlite3.Error) and classify(error) is Trouble.FULL:
            return True
        if isinstance(error, OSError) and (error.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC))
                                           or getattr(error, "winerror", None) in _WIN_FULL):
            return True
        error = error.__cause__
    return False


def classify(error: BaseException) -> Trouble:
    """O tipo do problema de um erro do SQLite; qualquer outra exceção é `OTHER` (ou `FULL`, se for disco cheio)."""
    if not isinstance(error, sqlite3.Error):
        return Trouble.FULL if disk_full(error) else Trouble.OTHER
    name, text = getattr(error, "sqlite_errorname", None) or "", str(error)
    if name.startswith(("SQLITE_BUSY", "SQLITE_LOCKED")):
        return Trouble.BUSY
    if name == "SQLITE_FULL":
        return Trouble.FULL
    if name.startswith(CORRUPT_ERRORS):
        return Trouble.CORRUPT
    if name.startswith(_UNAVAILABLE):
        return Trouble.UNAVAILABLE
    return next((kind for kind, texts in _TEXTS if any(part in text for part in texts)), Trouble.OTHER)


def passes(error: BaseException) -> bool:
    """O problema passa sozinho (trava) ou quando o jogador age (espaço no disco): vale guardar e tentar de novo."""
    return classify(error) in (Trouble.BUSY, Trouble.FULL)
