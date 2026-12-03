"""O que o Windows responde sobre o processo do jogo: se ele ainda vive. Só isso.

Só o direito mínimo de consulta (PROCESS_QUERY_LIMITED_INFORMATION) é pedido, seja qual for o PID; a memória e o token
do processo nunca são abertos. A resposta tem três valores: sim, não e **não dá para saber** (`None`). Acesso negado não
quer dizer que o jogo fechou (F14): é um processo que existe e não deixa consultar.
"""

import ctypes
import sys

QUERY_LIMITED = 0x1000  # PROCESS_QUERY_LIMITED_INFORMATION
STILL_ACTIVE = 259
ACCESS_DENIED = 5
INVALID_PARAMETER = 87  # OpenProcess num pid que não existe mais


class _System:
    """As funções do Windows usadas aqui, com os tipos certos (um handle de 64 bits não pode virar int de 32)."""

    def __init__(self) -> None:
        from ctypes import wintypes

        dword, handle = wintypes.DWORD, wintypes.HANDLE
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        for function, result, arguments in (
                (self.kernel.OpenProcess, handle, [dword, wintypes.BOOL, dword]),
                (self.kernel.GetExitCodeProcess, wintypes.BOOL, [handle, ctypes.POINTER(dword)]),
                (self.kernel.CloseHandle, wintypes.BOOL, [handle])):
            function.restype, function.argtypes = result, arguments

    def open(self, pid: int) -> tuple[int | None, int]:
        """(handle, 0) ou (None, código do erro)."""
        handle = self.kernel.OpenProcess(QUERY_LIMITED, False, pid)
        return (handle, 0) if handle else (None, ctypes.get_last_error())

    def exit_code(self, handle: int) -> int | None:
        code = ctypes.c_ulong()
        return code.value if self.kernel.GetExitCodeProcess(handle, ctypes.byref(code)) else None

    def close(self, handle: int) -> None:
        self.kernel.CloseHandle(handle)


_system: _System | None = None


def _windows() -> _System | None:
    global _system
    if _system is None and sys.platform == "win32":
        _system = _System()
    return _system


def process_alive(pid: int | None, system=None) -> bool | None:
    """O processo com esse PID ainda roda? `None`: não dá para saber (sem PID, fora do Windows, outro erro)."""
    system = system or _windows()
    if not pid or system is None:
        return None
    handle, error = system.open(pid)
    if handle is None:
        return True if error == ACCESS_DENIED else False if error == INVALID_PARAMETER else None
    try:
        code = system.exit_code(handle)
        return None if code is None else code == STILL_ACTIVE
    finally:
        system.close(handle)
