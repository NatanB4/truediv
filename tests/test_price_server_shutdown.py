import logging
import signal
import socket
from threading import Event, Thread
from time import monotonic, sleep
from urllib.request import urlopen

import pytest

from truediv import price_server
from truediv.price_feed import RefreshResult

SIGNALS = (signal.SIGINT, signal.SIGTERM)


class NoHandler(Exception):
    """O servidor não registrou o tratador dentro do prazo."""


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _healthy(port: int) -> bool:
    try:
        return urlopen(f"http://127.0.0.1:{port}/health", timeout=1).status == 200
    except OSError:
        return False


def _stop_with_sigint(main, port: int, deadline: float = 10) -> bool:
    """Roda `main` na thread principal e manda o SIGINT quando /health responde; devolve se respondeu.
    O sinal nunca chega ao tratador do pytest: o padrão (KeyboardInterrupt) abortaria a suíte inteira."""
    finished, healthy = Event(), []

    def no_handler(_signum, _frame):
        if not finished.is_set():
            raise NoHandler

    old = {s: signal.signal(s, no_handler) for s in SIGNALS}

    def stopper():
        end = monotonic() + deadline
        while monotonic() < end and not finished.is_set():
            if signal.getsignal(signal.SIGINT) is not no_handler and _healthy(port):
                healthy.append(True)
                break
            sleep(0.05)
        if not finished.is_set():  # no fim do prazo também: senão um servidor travado prende a suíte
            signal.raise_signal(signal.SIGINT)

    thread = Thread(target=stopper)
    thread.start()
    try:
        main()  # sem exceção = código de saída 0
    finally:
        finished.set()
        for s in SIGNALS:
            signal.signal(s, no_handler)
        thread.join()
        for s, handler in old.items():
            signal.signal(s, handler)
    return bool(healthy)


def test_sigterm_shuts_down_cleanly(tmp_path, monkeypatch, caplog):
    port = _free_port()
    monkeypatch.setenv("PORT", str(port))
    monkeypatch.setenv("TRUEDIV_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TRUEDIV_USER_AGENT", "teste")
    monkeypatch.setenv("TRUEDIV_LEAGUE", "auto")
    result = RefreshResult("L", None, 0, 0, "x", False)
    monkeypatch.setattr(price_server, "refresh", lambda *a, **k: result)
    monkeypatch.setattr(price_server, "Extras", lambda directory: (lambda: []))
    caplog.set_level(logging.INFO, logger=price_server.__name__)
    before = [signal.getsignal(s) for s in SIGNALS]
    assert _stop_with_sigint(price_server.main, port)
    assert [signal.getsignal(s) for s in SIGNALS] == before
    assert "Encerrado" in caplog.text
    assert not any(r.exc_info for r in caplog.records)
    with socket.socket() as sock:
        assert sock.connect_ex(("127.0.0.1", port)) != 0


def test_server_that_fails_before_its_handler_does_not_interrupt_the_suite():
    """Ex.: porta ocupada. O SIGINT do fim do prazo caía no tratador padrão e abortava o pytest inteiro."""
    started = monotonic()

    def busy_port():
        raise OSError("porta em uso")

    with pytest.raises(OSError, match="porta em uso"):
        _stop_with_sigint(busy_port, _free_port(), deadline=30)
    assert monotonic() - started < 15  # não espera o prazo: o servidor já saiu
    sleep(0.1)  # um sinal atrasado apareceria aqui


def test_server_stuck_before_its_handler_fails_only_this_test():
    def stuck():
        for _ in range(400):  # em fatias: no Linux o sinal pedido por outra thread não acorda um sleep longo
            sleep(0.05)

    started = monotonic()
    with pytest.raises(NoHandler):
        _stop_with_sigint(stuck, _free_port(), deadline=0.3)
    assert monotonic() - started < 15
