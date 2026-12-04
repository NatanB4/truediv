"""Windows display state: is an app running in exclusive fullscreen? Performs a query only."""

import ctypes
import sys

_D3D_FULL_SCREEN = 3  # QUNS_RUNNING_D3D_FULL_SCREEN


def exclusive_fullscreen() -> bool | None:
    """Does Windows report a Direct3D app running in exclusive fullscreen right now? `None` means it is unknown."""
    if sys.platform != "win32":
        return None
    state = ctypes.c_int()
    if ctypes.WinDLL("shell32").SHQueryUserNotificationState(ctypes.byref(state)) != 0:
        return None
    return state.value == _D3D_FULL_SCREEN
