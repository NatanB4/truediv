"""Trava de motor único, sem importar o motor: a recuperação do banco e o reparo da semente também a usam."""

import sys

ENGINE_MUTEX = "Local\\TrueDivEngine"
_ERROR_ALREADY_EXISTS = 183


class EngineLock:
    """Trava de motor único (mutex nomeado do Windows, na sessão do usuário).

    Dois motores mandavam a tecla do inventário ao mesmo tempo (um abria, o outro
    fechava). O sistema solta o mutex quando o processo termina, mesmo se ele cair,
    então não sobra trava presa.
    """

    def __init__(self, name: str | None = None):
        self.name = name or ENGINE_MUTEX
        self.handle = None

    def acquire(self) -> bool:
        if sys.platform != "win32":
            return True  # a captura (e a tecla) só existem no Windows
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        kernel.CreateMutexW.restype = wintypes.HANDLE
        handle = kernel.CreateMutexW(None, False, self.name)
        if not handle:
            raise OSError("Não foi possível criar a trava do motor.")
        if ctypes.get_last_error() == _ERROR_ALREADY_EXISTS:
            kernel.CloseHandle(handle)
            return False
        self.handle = handle
        return True

    def release(self) -> None:
        if self.handle:
            import ctypes

            ctypes.WinDLL("kernel32").CloseHandle(self.handle)
            self.handle = None


def hold() -> EngineLock | None:
    """A trava na mão de quem chama (que a solta no fim), ou `None` se o motor está aberto ou se ela não dá para pegar.
    Segurar enquanto se mexe nos dados impede que o app abra no meio."""
    lock = EngineLock()
    try:
        return lock if lock.acquire() else None
    except OSError:
        return None
