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
    """Server did not register the handler before the deadline."""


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
    """Run `main` on the main thread and send SIGINT when /health responds. Return whether it responded.
    The signal never reaches pytest's handler: the default (KeyboardInterrupt) would abort the entire suite."""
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
        if not finished.is_set():  # at the deadline too, otherwise a stuck server hangs the suite
            signal.raise_signal(signal.SIGINT)

    thread = Thread(target=stopper)
    thread.start()
    try:
        main()  # no exception = exit code 0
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
    """Example: port in use. The deadline SIGINT went to the default handler and aborted all of pytest."""
    started = monotonic()

    def busy_port():
        raise OSError("porta em uso")

    with pytest.raises(OSError, match="porta em uso"):
        _stop_with_sigint(busy_port, _free_port(), deadline=30)
    assert monotonic() - started < 15  # do not wait for the deadline: the server already exited
    sleep(0.1)  # a late signal would show up here


def test_server_stuck_before_its_handler_fails_only_this_test():
    def stuck():
        for _ in range(400):  # in slices: on Linux, a signal requested by another thread does not wake a long sleep
            sleep(0.05)

    started = monotonic()
    with pytest.raises(NoHandler):
        _stop_with_sigint(stuck, _free_port(), deadline=0.3)
    assert monotonic() - started < 15
