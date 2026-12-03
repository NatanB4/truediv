"""O que o motor pergunta ao Windows sobre o jogo: só a consulta mínima ao processo, nunca a memória nem o token dele."""

import ctypes
import os
from pathlib import Path
import re
import subprocess
import sys
from types import SimpleNamespace
from unittest import mock

import numpy as np
import pytest

from truediv import display_state, game_access
from truediv.game_access import process_alive

BLACK = np.zeros((262, 630, 3), np.uint8)
DARK = np.full((262, 630, 3), 1, np.uint8)
ONE_PIXEL = BLACK.copy()
ONE_PIXEL[131, 317, 1] = 1  # fora da amostra de 1 em cada 64 pontos
WINDOWS = pytest.mark.skipif(sys.platform != "win32", reason="consultas do Windows")


# F14: o processo do jogo
class System:
    def __init__(self, error=0, code=259):
        self.error, self.code, self.closed = error, code, 0

    def open(self, pid):
        return (None, self.error) if self.error else (4321, 0)

    def exit_code(self, handle):
        return self.code

    def close(self, handle):
        self.closed += 1


@pytest.mark.parametrize(("error", "code", "alive"), [
    (5, None, True),  # acesso negado: o processo existe (jogo elevado ou protegido)
    (87, None, False), (31, None, None), (0, 259, True), (0, 0, False), (0, 3221225477, False), (0, None, None)])
def test_process_that_denies_the_question_is_alive(error, code, alive):
    system = System(error, code)
    assert process_alive(42, system) is alive
    assert system.closed == (0 if error else 1)


def test_no_pid_is_unknown():
    assert process_alive(None, System()) is None and process_alive(0, System()) is None


@WINDOWS
def test_real_queries_about_this_very_process():
    assert process_alive(os.getpid()) is True
    child = subprocess.Popen([sys.executable, "-c", "pass"], creationflags=subprocess.CREATE_NO_WINDOW)
    child.wait(60)
    assert process_alive(child.pid) is False
    assert display_state.exclusive_fullscreen() in (True, False, None)


# O processo do jogo só é consultado com o direito mínimo, e o token dele nunca é aberto
class Recorded:
    """Uma DLL de verdade (ou de mentira, fora do Windows) que anota toda função pedida e todo `OpenProcess`."""

    def __init__(self, real, calls):
        object.__setattr__(self, "real", real)
        object.__setattr__(self, "calls", calls)
        object.__setattr__(self, "made", {})

    def __getattr__(self, name):
        if name not in self.made:
            real = getattr(self.real, name)
            self.made[name] = Function(name, real, self.calls)
        return self.made[name]


class Function:
    def __init__(self, name, real, calls):
        self.__dict__.update(name=name, real=real, calls=calls)

    def __setattr__(self, name, value):
        setattr(self.real, name, value)

    def __call__(self, *args):
        self.calls.append((self.name, args))
        return self.real(*args)


@pytest.fixture
def calls(monkeypatch):
    """Toda DLL que o motor abrir daqui em diante passa pelo gravador."""
    made = []

    class Fake:
        def __getattr__(self, name):
            return mock.Mock(return_value=0)

    real = getattr(ctypes, "WinDLL", lambda *args, **kwargs: Fake())
    monkeypatch.setattr(ctypes, "WinDLL", lambda *args, **kwargs: Recorded(real(*args, **kwargs), made), raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 87, raising=False)
    monkeypatch.setattr(game_access, "_system", None)
    monkeypatch.setattr(game_access.sys, "platform", "win32")
    return made


PIDS = (os.getpid(), 4, 4321, 2**31)


def test_every_process_is_opened_only_with_the_minimum_right(calls):
    for pid in PIDS:
        process_alive(pid)
    opened = [args for name, args in calls if name == "OpenProcess"]
    assert opened == [(0x1000, False, pid) for pid in PIDS]
    assert {name for name, _ in calls} <= {"OpenProcess", "GetExitCodeProcess", "CloseHandle"}


@WINDOWS
def test_capture_and_health_never_open_a_token_nor_more_than_the_minimum_right(calls, tmp_path):
    """Tudo o que o motor pergunta sobre o jogo, com as DLLs de verdade: nenhum token, nenhum direito a mais."""
    from truediv.engine_health import Health
    from truediv.log_watcher import ClientTail
    from truediv.windows_capture import WindowsInventory

    (tmp_path / "Client.txt").touch()
    with WindowsInventory() as desktop:
        health = Health(ClientTail(tmp_path / "Client.txt"), True)
        for pid in PIDS:
            health.tail.watcher.pid = pid
            health.payload()
            health.check_screen()
            desktop.game_alive(pid)
            desktop.focused_window(pid)
        desktop.exclusive_fullscreen()
    asked = {name for name, _ in calls}
    assert {args[0] for name, args in calls if name == "OpenProcess"} == {0x1000}
    assert not asked & {"OpenProcessToken", "GetTokenInformation", "ReadProcessMemory", "OpenThread", "DuplicateHandle",
                        "NtOpenProcess", "NtReadVirtualMemory", "WriteProcessMemory", "VirtualQueryEx"}


@WINDOWS
def test_handle_of_the_process_is_always_closed(calls):
    process_alive(os.getpid())
    opened = [name for name, _ in calls]
    assert opened.count("CloseHandle") == opened.count("OpenProcess") == 1


def test_only_one_module_opens_processes():
    """Quem mais abrisse um processo escaparia do gravador acima: só o `game_access` tem a chamada."""
    root = Path(game_access.__file__).parent
    using = {path.name for path in root.glob("*.py")
             if re.search(r"OpenProcess|OpenThread|ProcessMemory|VirtualQueryEx|NtOpen", path.read_text(encoding="utf-8"))}
    assert using == {"game_access.py"}


# A janela inteira (a última prova antes de avisar)
@WINDOWS
@pytest.mark.parametrize(("pixels", "answer"), [(BLACK, True), (ONE_PIXEL, False), (DARK, False)])
def test_whole_window_is_black_only_when_every_point_is(monkeypatch, pixels, answer):
    from truediv.windows_capture import WindowsInventory

    with WindowsInventory() as desktop:
        shot = np.dstack([pixels, np.full(pixels.shape[:2], 255, np.uint8)])  # BGRA, com o alfa aceso
        areas = []
        monkeypatch.setattr(desktop, "_client", lambda window: (630, 262, 10, 20))
        monkeypatch.setattr(desktop, "screen", SimpleNamespace(grab=lambda area: areas.append(area) or shot, close=lambda: None))
        assert desktop.window_black(99) is answer
        assert areas == [dict(left=10, top=20, width=630, height=262)]


@WINDOWS
@pytest.mark.parametrize("size", [(0, 262), (630, 0), None])
def test_window_that_cannot_be_captured_is_not_called_black(monkeypatch, size):
    from truediv.windows_capture import WindowsInventory

    def client(window):
        if size is None:
            raise OSError("a janela sumiu")
        return (*size, 0, 0)

    with WindowsInventory() as desktop:
        monkeypatch.setattr(desktop, "_client", client)
        empty = SimpleNamespace(grab=lambda area: np.zeros((0, 0, 4), np.uint8), close=lambda: None)  # "nada aceso"
        monkeypatch.setattr(desktop, "screen", empty)
        assert desktop.window_black(99) is None
