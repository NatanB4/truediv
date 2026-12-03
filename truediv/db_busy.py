"""Banco que não dá para usar agora: em uso por outro programa, sem acesso ou com erro de leitura e gravação.

Na partida o motor espera. Se um erro de acesso escapar, `DB_BUSY_EXIT` mantém a espera no Electron.
Falhas de leitura repetidas na partida podem acionar o diagnóstico do `db_recovery` após checar as travas.
"""

import errno
from pathlib import Path
import sys

DB_BUSY_EXIT = 77  # o processo principal reconhece: espera o banco e tenta de novo
READ_ERRORS = ("SQLITE_IOERR_READ", "SQLITE_IOERR_SHORT_READ")
READ_ATTEMPTS = 8
_UNAVAILABLE = ("SQLITE_BUSY", "SQLITE_LOCKED", "SQLITE_CANTOPEN", "SQLITE_IOERR", "SQLITE_READONLY", "SQLITE_PERM",
                "SQLITE_PROTOCOL")
_READABLE = ("SQLITE_READONLY", "SQLITE_PERM")  # não deixa gravar, mas o diagnóstico lê: ele decide antes da espera
_WINDOWS_LOCK_ERRORS = (32, 33)  # ERROR_SHARING_VIOLATION, ERROR_LOCK_VIOLATION


def unavailable(error: BaseException | None) -> bool:
    """O erro é de acesso ao banco. Pelo erro que aconteceu, e não por uma sondagem depois: a trava só de escrita deixa
    ler, e a que acabou de sair pareceria queda do motor."""
    return (getattr(error, "sqlite_errorname", None) or "").startswith(_UNAVAILABLE)


def held(error: BaseException | None) -> bool:
    """Indisponível e o diagnóstico não merece fé: o `quick_check` chama de corrompido um trecho preso por outro programa."""
    return unavailable(error) and not error.sqlite_errorname.startswith(_READABLE)


def probe_exclusive(path: Path) -> None:
    """Testa acesso exclusivo imediato sem gravar. Se outro processo impedir a sonda, lança BlockingIOError."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        kernel.CreateFileW.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        # GENERIC_READ, sem compartilhamento, OPEN_EXISTING.
        handle = kernel.CreateFileW(str(path), 0x80000000, 0, None, 3, 0, None)
        if handle == wintypes.HANDLE(-1).value:
            error = ctypes.WinError(ctypes.get_last_error())
            if error.winerror in _WINDOWS_LOCK_ERRORS:
                raise BlockingIOError(errno.EAGAIN, "arquivo em uso") from error
            raise error
        kernel.CloseHandle(handle)
        return

    import fcntl

    with path.open("r+b") as stream:
        try:
            fcntl.lockf(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except PermissionError as error:
            if error.errno == errno.EACCES:  # lockf pode sinalizar conflito com EACCES ou EAGAIN
                raise BlockingIOError(errno.EAGAIN, "arquivo em uso") from error
            raise
