"""Grid capture and inventory keypress for the focused PoE 2 window."""

import ctypes
from ctypes import wintypes
import sys

import mss
from mss.exception import ScreenShotError
import numpy as np

from truediv import display_state, game_access
from truediv.layout import grid_horizontal_margin, grid_rect_for, inventory_horizontal_shift
from truediv.screen_doctor import is_black


class _KeyboardInput(ctypes.Structure):
    _fields_ = [
        ("vk", wintypes.WORD), ("scan", wintypes.WORD),
        ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
        ("extra", ctypes.c_size_t),
    ]


class _MouseInput(ctypes.Structure):
    _fields_ = [
        ("x", wintypes.LONG), ("y", wintypes.LONG), ("data", wintypes.DWORD),
        ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("extra", ctypes.c_size_t),
    ]


class _InputData(ctypes.Union):
    _fields_ = [("keyboard", _KeyboardInput), ("mouse", _MouseInput)]


class _Input(ctypes.Structure):
    _fields_ = [("kind", wintypes.DWORD), ("data", _InputData)]


_KEYUP = 0x0002
# Keys the player can confirm as the inventory shortcut: letters, digits, and F1-F12.
# Esc (0x1B), Enter (0x0D), Space, Tab, and modifiers are excluded and never sent
# (Enter and Esc affect chat, and the L1 fix does not close chat with a keypress).
INVENTORY_KEYS = {
    **{chr(c): c for c in range(ord("A"), ord("Z") + 1)},
    **{chr(c): c for c in range(ord("0"), ord("9") + 1)},
    **{f"F{n}": 0x6F + n for n in range(1, 13)},
}
DEFAULT_INVENTORY_KEY = "I"
_MODIFIERS = (0x10, 0x11, 0x12, 0x5B, 0x5C)


def inventory_vk(name: str | None) -> int | None:
    """Virtual key code of the confirmed key. None if unconfirmed or disallowed."""
    return INVENTORY_KEYS.get(name.strip().upper()) if isinstance(name, str) else None


class WindowsInventory:
    last_grid_resolution: tuple[int, int] | None = None

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise OSError("A captura automática requer Windows.")
        self.api = ctypes.WinDLL("user32", use_last_error=True)
        self.api.GetForegroundWindow.restype = wintypes.HWND
        self.api.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        self.api.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        self.api.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        self.api.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
        self.api.GetAsyncKeyState.argtypes = [ctypes.c_int]
        self.api.GetAsyncKeyState.restype = ctypes.c_short
        self.api.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_Input), ctypes.c_int]
        self.api.SendInput.restype = wintypes.UINT
        self.api.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
        self.api.MapVirtualKeyW.restype = wintypes.UINT
        # Without a player-confirmed key, send nothing (passive reading only).
        self.vk: int | None = None
        self.scan = 0
        factory = getattr(mss, "MSS", mss.mss)
        self.screen = factory()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.screen.close()

    def focused_window(self, pid: int) -> int | None:
        window = self.api.GetForegroundWindow()
        if not window or self._window_owner(window) != pid:
            return None
        title = ctypes.create_unicode_buffer(128)
        self.api.GetWindowTextW(window, title, len(title))
        return window if title.value.startswith("Path of Exile 2") else None

    def _window_owner(self, window: int) -> int:
        owner = wintypes.DWORD()
        self.api.GetWindowThreadProcessId(window, ctypes.byref(owner))
        return owner.value

    def foreground_exe(self) -> str | None:
        window = self.api.GetForegroundWindow()
        return game_access.process_exe_basename(self._window_owner(window)) if window else None

    def game_alive(self, pid: int) -> bool:
        """Is the game process still running? On uncertainty (access denied or another error), keep waiting. Stop only when
        the game actually closes."""
        return game_access.process_alive(pid) is not False

    # Queries from screen_doctor.py (true, false, or None when unknown).
    def exclusive_fullscreen(self) -> bool | None:
        return display_state.exclusive_fullscreen()

    def window_black(self, window: int) -> bool | None:
        """Does capture show the whole game window as black?"""
        try:
            width, height, left, top = self._client(window)
            if width <= 0 or height <= 0:
                return None
            whole = self.screen.grab(dict(left=left, top=top, width=width, height=height))
        except (OSError, ScreenShotError):
            return None
        return is_black(np.asarray(whole)[:, :, :3])

    def _client(self, window: int) -> tuple[int, int, int, int]:
        """(width, height, x, y on the screen) of the window area."""
        bounds, origin = wintypes.RECT(), wintypes.POINT()
        if not self.api.GetClientRect(window, ctypes.byref(bounds)) or not self.api.ClientToScreen(
            window, ctypes.byref(origin)
        ):
            raise OSError("A janela do jogo ficou indisponível.")
        return bounds.right, bounds.bottom, origin.x, origin.y

    def grab_grid(self, window: int) -> np.ndarray:
        width, height, left, top = self._client(window)
        rect = grid_rect_for(width, height)
        margin = grid_horizontal_margin(rect, width)
        frame = self.screen.grab(dict(
            left=left + rect.left - margin, top=top + rect.top,
            width=rect.width + 2 * margin, height=rect.height,
        ))
        bgr = np.asarray(frame)[:, :, :3]
        start = margin + inventory_horizontal_shift(bgr, margin)
        self.last_grid_resolution = width, height
        return np.ascontiguousarray(bgr[:, start : start + rect.width])

    def set_key(self, name: str | None) -> bool:
        """Player-confirmed inventory key (None disables sending). Returns whether it was enabled."""
        self.vk = inventory_vk(name)
        # Games that read raw input use the scan code. A code of 0 can make the keypress be ignored.
        self.scan = self.api.MapVirtualKeyW(self.vk, 0) if self.vk is not None else 0
        return self.vk is not None

    @property
    def key_ready(self) -> bool:
        """Whether the player confirmed the key (without it, capture does not try to open the inventory)."""
        return self.vk is not None

    def toggle(self, pid: int, window: int) -> bool:
        if self.vk is None:
            return False  # The player has not confirmed the inventory shortcut yet.
        # Avoid sending the keypress when a modifier or the inventory key is already held down.
        if any(self.api.GetAsyncKeyState(key) & 0x8000 for key in (*_MODIFIERS, self.vk)):
            return False
        if self.focused_window(pid) != window:
            return False
        events = (_Input * 2)(
            _Input(1, _InputData(keyboard=_KeyboardInput(self.vk, self.scan, 0, 0, 0))),
            _Input(1, _InputData(keyboard=_KeyboardInput(self.vk, self.scan, _KEYUP, 0, 0))),
        )
        sent = self.api.SendInput(2, events, ctypes.sizeof(_Input))
        if sent == 1:
            self.api.SendInput(1, ctypes.byref(events[1]), ctypes.sizeof(_Input))
        return sent == 2
