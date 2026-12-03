"""Captura da grade e tecla de inventário na janela em foco do PoE 2."""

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
# Teclas que o jogador pode confirmar como atalho do inventário: letras, dígitos e F1-F12.
# Esc (0x1B), Enter (0x0D), Espaço, Tab e modificadores ficam fora: nunca são enviadas
# (Enter/Esc mexem no chat; a correção da L1 não fecha o chat por tecla).
INVENTORY_KEYS = {
    **{chr(c): c for c in range(ord("A"), ord("Z") + 1)},
    **{chr(c): c for c in range(ord("0"), ord("9") + 1)},
    **{f"F{n}": 0x6F + n for n in range(1, 13)},
}
DEFAULT_INVENTORY_KEY = "I"
_MODIFIERS = (0x10, 0x11, 0x12, 0x5B, 0x5C)


def inventory_vk(name: str | None) -> int | None:
    """Código virtual da tecla confirmada; None se não houver confirmação ou a tecla não for permitida."""
    return INVENTORY_KEYS.get(name.strip().upper()) if isinstance(name, str) else None


class WindowsInventory:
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
        # Sem tecla confirmada pelo jogador, nada é enviado (só a leitura passiva).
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
        if not window:
            return None
        owner = wintypes.DWORD()
        self.api.GetWindowThreadProcessId(window, ctypes.byref(owner))
        if owner.value != pid:
            return None
        title = ctypes.create_unicode_buffer(128)
        self.api.GetWindowTextW(window, title, len(title))
        return window if title.value.startswith("Path of Exile 2") else None

    def game_alive(self, pid: int) -> bool:
        """O processo do jogo ainda roda? Na dúvida (acesso negado, outro erro), segue esperando: só para quando o
        jogo fecha de fato."""
        return game_access.process_alive(pid) is not False

    # Consultas do screen_doctor.py (verdadeiro, falso ou None: não dá para saber).
    def exclusive_fullscreen(self) -> bool | None:
        return display_state.exclusive_fullscreen()

    def window_black(self, window: int) -> bool | None:
        """A janela inteira do jogo sai preta na captura?"""
        try:
            width, height, left, top = self._client(window)
            if width <= 0 or height <= 0:
                return None
            whole = self.screen.grab(dict(left=left, top=top, width=width, height=height))
        except (OSError, ScreenShotError):
            return None
        return is_black(np.asarray(whole)[:, :, :3])

    def _client(self, window: int) -> tuple[int, int, int, int]:
        """(largura, altura, x, y na tela) da área da janela."""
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
        return np.ascontiguousarray(bgr[:, start : start + rect.width])

    def set_key(self, name: str | None) -> bool:
        """Tecla do inventário confirmada pelo jogador (None desliga o envio). Devolve se ficou ativa."""
        self.vk = inventory_vk(name)
        # Jogos que leem input cru usam o scan code; com 0 a tecla pode ser ignorada.
        self.scan = self.api.MapVirtualKeyW(self.vk, 0) if self.vk is not None else 0
        return self.vk is not None

    @property
    def key_ready(self) -> bool:
        """Há tecla confirmada pelo jogador (sem ela a captura não tenta abrir o inventário)."""
        return self.vk is not None

    def toggle(self, pid: int, window: int) -> bool:
        if self.vk is None:
            return False  # o jogador ainda não confirmou qual atalho abre o inventário
        # Evita enviar a tecla com um modificador ou a tecla do inventário já pressionada.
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
