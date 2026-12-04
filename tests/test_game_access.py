"""What the engine asks Windows about the game: only the minimal process query, never its memory or token."""

import ctypes
from datetime import UTC, datetime, timedelta
import os
from pathlib import Path
import re
import subprocess
import sys
from types import SimpleNamespace
from unittest import mock

import numpy as np
import pytest

from test_log_clock import HOME, PIT, World
from truediv import display_state, game_access
from truediv.engine_health import Health
from truediv.game_access import process_alive

BLACK = np.zeros((262, 630, 3), np.uint8)
DARK = np.full((262, 630, 3), 1, np.uint8)
ONE_PIXEL = BLACK.copy()
ONE_PIXEL[131, 317, 1] = 1  # outside the sample of one in every 64 points
WINDOWS = pytest.mark.skipif(sys.platform != "win32", reason="consultas do Windows")


# F14: the game process
class System:
    def __init__(self, error=0, code=259, created_at=None):
        self.error, self.code, self.closed = error, code, 0
        self.created_at = created_at

    def open(self, pid):
        return (None, self.error) if self.error else (4321, 0)

    def exit_code(self, handle):
        return self.code

    def creation_time(self, handle):
        return self.created_at

    def close(self, handle):
        self.closed += 1


@pytest.mark.parametrize(("error", "code", "alive"), [
    (5, None, True),  # access denied: the process exists (elevated or protected game)
    (87, None, False), (31, None, None), (0, 259, True), (0, 0, False), (0, 3221225477, False), (0, None, None)])
def test_process_that_denies_the_question_is_alive(error, code, alive):
    system = System(error, code)
    assert process_alive(42, system) is alive
    assert system.closed == (0 if error else 1)


def test_no_pid_is_unknown():
    assert process_alive(None, System()) is None and process_alive(0, System()) is None


@pytest.mark.parametrize(("created_after", "expected"), [(-1, True), (0, True), (0.5, True), (1, False), (None, None)])
def test_process_must_have_existed_when_the_log_line_was_written(created_after, expected):
    logged_at = datetime(2026, 11, 28, tzinfo=UTC)
    created_at = None if created_after is None else logged_at + timedelta(seconds=created_after)
    system = System(created_at=created_at)
    assert process_alive(42, system, logged_at=logged_at) is expected
    assert system.closed == 1


def test_log_identity_is_unknown_if_access_is_denied():
    system = System(error=5)
    assert process_alive(42, system, logged_at=datetime(2026, 11, 28, tzinfo=UTC)) is None


@pytest.fixture
def logged_game(tmp_path, monkeypatch):
    game = World(tmp_path)
    system = System(created_at=game.wall - timedelta(seconds=1))
    monkeypatch.setattr(game_access, "_windows", lambda: system)
    game.go(HOME)
    return game, system, Health(game.tail, True, clock=lambda: game.mono)


def test_game_reopened_with_the_same_pid_is_detected_while_running(logged_game):
    game, system, health = logged_game
    assert health.game_running is True
    game.wait(seconds=10)
    system.error = game_access.INVALID_PARAMETER
    assert health.game_exited()

    game.wait(seconds=2)
    system.error, system.created_at = 0, game.wall - timedelta(seconds=1)
    game.go(PIT)
    game.wait(seconds=5)
    assert health.game_running is True

    game.wait(seconds=10)
    system.error = game_access.INVALID_PARAMETER
    assert health.game_exited()


@pytest.mark.parametrize("offset", [-1, 1])
def test_hour_offset_in_the_log_keeps_a_game_that_played_for_hours_alive(logged_game, offset):
    game, system, _ = logged_game
    creation = system.created_at
    initial = creation + timedelta(hours=offset, seconds=5)
    game.path.write_text(game.area(HOME, at=initial), encoding="utf-8")
    game.wait(minutes=120, poll=False)
    game.go(PIT, at=game.wall + timedelta(hours=offset), poll=False)
    tail = type(game.tail)(game.path, clock=lambda: game.wall, mono=lambda: game.mono)
    assert Health(tail, True, clock=lambda: game.mono).game_running is True


def test_creation_time_failure_is_unknown_even_for_a_previously_confirmed_game(logged_game):
    game, system, health = logged_game
    assert health.game_running is True
    system.created_at = None
    game.wait(seconds=10)
    assert health.game_running is None and not health.game_exited()


def test_access_denied_keeps_an_already_confirmed_pid_alive_until_exit(logged_game):
    game, system, health = logged_game
    system.error = game_access.ACCESS_DENIED
    assert health.game_running is None
    system.error = 0
    game.wait(seconds=10)
    assert health.game_running is True

    system.error = game_access.ACCESS_DENIED
    game.wait(seconds=10)
    assert health.game_running is True and not health.game_exited()

    system.error = game_access.INVALID_PARAMETER
    game.wait(seconds=10)
    assert health.game_exited()


@WINDOWS
def test_real_queries_about_this_very_process():
    assert process_alive(os.getpid()) is True
    now = datetime.now(UTC)
    assert process_alive(os.getpid(), logged_at=now) is True
    assert process_alive(os.getpid(), logged_at=now - timedelta(days=1)) is False
    child = subprocess.Popen([sys.executable, "-c", "pass"], creationflags=subprocess.CREATE_NO_WINDOW)
    child.wait(60)
    assert process_alive(child.pid) is False
    assert display_state.exclusive_fullscreen() in (True, False, None)


# Query the game process with only the minimum access right, and never open its token
class Recorded:
    """A real DLL (or a fake outside Windows) that records every function requested and every `OpenProcess`."""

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
    """Every DLL the engine opens from here on goes through the recorder."""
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
    """Everything the engine asks about the game, with real DLLs: no token and no extra access rights."""
    from truediv.log_watcher import ClientTail
    from truediv.windows_capture import WindowsInventory

    (tmp_path / "Client.txt").touch()
    with WindowsInventory() as desktop:
        health = Health(ClientTail(tmp_path / "Client.txt"), True)
        health.tail.watcher.last_at = datetime.now(UTC)
        for pid in PIDS:
            health.tail.watcher.pid = pid
            health.payload()
            health.check_screen()
            desktop.game_alive(pid)
            desktop.focused_window(pid)
        desktop.exclusive_fullscreen()
    asked = {name for name, _ in calls}
    assert "GetProcessTimes" in asked
    assert {args[0] for name, args in calls if name == "OpenProcess"} == {0x1000}
    assert not asked & {"OpenProcessToken", "GetTokenInformation", "ReadProcessMemory", "OpenThread", "DuplicateHandle",
                        "NtOpenProcess", "NtReadVirtualMemory", "WriteProcessMemory", "VirtualQueryEx"}


@WINDOWS
def test_handle_of_the_process_is_always_closed(calls):
    process_alive(os.getpid())
    opened = [name for name, _ in calls]
    assert opened.count("CloseHandle") == opened.count("OpenProcess") == 1


def test_only_one_module_opens_processes():
    """Any other process open would bypass the recorder above. Only `game_access` has the call."""
    root = Path(game_access.__file__).parent
    using = {path.name for path in root.glob("*.py")
             if re.search(r"OpenProcess|OpenThread|ProcessMemory|VirtualQueryEx|NtOpen", path.read_text(encoding="utf-8"))}
    assert using == {"game_access.py"}


# The full window (the final check before warning)
@WINDOWS
@pytest.mark.parametrize(("pixels", "answer"), [(BLACK, True), (ONE_PIXEL, False), (DARK, False)])
def test_whole_window_is_black_only_when_every_point_is(monkeypatch, pixels, answer):
    from truediv.windows_capture import WindowsInventory

    with WindowsInventory() as desktop:
        shot = np.dstack([pixels, np.full(pixels.shape[:2], 255, np.uint8)])  # BGRA, with alpha lit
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
        empty = SimpleNamespace(grab=lambda area: np.zeros((0, 0, 4), np.uint8), close=lambda: None)  # "nothing lit"
        monkeypatch.setattr(desktop, "screen", empty)
        assert desktop.window_black(99) is None
