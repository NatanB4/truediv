import os
import sys

import pytest

from truediv import engine, engine_lock

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="mutex nomeado do Windows")


@pytest.fixture
def mutex_name(monkeypatch):
    name = f"Local\\TrueDivEngineTest-{os.getpid()}"
    monkeypatch.setattr(engine_lock, "ENGINE_MUTEX", name)
    return name


def test_second_lock_is_refused_until_the_first_is_released(mutex_name):
    first = engine.EngineLock()
    assert first.acquire()
    second = engine.EngineLock()
    assert not second.acquire()
    first.release()
    assert second.acquire()
    second.release()


def test_second_engine_exits_without_touching_the_game(mutex_name, monkeypatch, capsys, tmp_path):
    running = engine.EngineLock()
    assert running.acquire()

    def no_desktop():
        raise AssertionError("o segundo motor não pode abrir a janela do jogo nem enviar tecla")

    monkeypatch.setattr(engine, "WindowsInventory", no_desktop)
    monkeypatch.setattr(engine, "Engine", lambda *a, **k: no_desktop())
    monkeypatch.setattr(sys, "argv", ["truediv.engine", str(tmp_path / "Client.txt")])
    try:
        assert engine.main() == 1
    finally:
        running.release()
    assert "Outro motor do TrueDiv já está rodando" in capsys.readouterr().out
