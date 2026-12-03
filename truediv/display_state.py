"""O que o Windows responde sobre a tela: há um programa em tela cheia exclusiva? Só consulta."""

import ctypes
import sys

_D3D_FULL_SCREEN = 3  # QUNS_RUNNING_D3D_FULL_SCREEN


def exclusive_fullscreen() -> bool | None:
    """O Windows diz que há um programa Direct3D em tela cheia exclusiva agora? `None`: não dá para saber."""
    if sys.platform != "win32":
        return None
    state = ctypes.c_int()
    if ctypes.WinDLL("shell32").SHQueryUserNotificationState(ctypes.byref(state)) != 0:
        return None
    return state.value == _D3D_FULL_SCREEN
