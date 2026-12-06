"""Database locked mid-startup and released later. The engine waits, opens, and everything stays as if never locked."""

import shutil
import sqlite3
import sys

import pytest

from test_db_busy_open import MARK, _at_the_reads, _main, db  # noqa: F401 - `db` is a fixture
from truediv import db_backup, engine, engine_start


INSTALL = "00000000-0000-4000-8000-000000000001"  # the engine generates one randomly when missing


class Desk:
    __enter__ = __exit__ = lambda *_args: None


def _hold(path, how):
    """Lock the database and return the action that releases it."""
    if how == "exclusive":
        holder = sqlite3.connect(path, isolation_level=None)
        holder.execute("BEGIN EXCLUSIVE")
        return holder.close
    import msvcrt
    at = path.read_bytes().rindex(MARK) if how == "piece" else 0
    stream = open(path, "r+b")
    stream.seek(at)
    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 8)

    def free():
        stream.seek(at)
        msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 8)
        stream.close()

    return free


def _world(path):
    """Database contents (the header counter changes with each write probe) and backups, byte for byte."""
    raw = sqlite3.connect(path)
    dump = list(raw.iterdump())
    raw.close()
    return dump, {copy.name: copy.read_bytes() for copy in db_backup.folder_for(path).glob("*")}


@pytest.mark.parametrize("mode", ["ask", "new"])
@pytest.mark.parametrize("seconds", [2, 12, 20, 90])  # 12 s: release before the seventh attempt
@pytest.mark.parametrize("how", ["exclusive", "piece", "header"])
def test_opening_after_the_wait_is_the_opening_without_the_lock(db, monkeypatch, capsys, how, seconds, mode):  # noqa: F811
    if how != "exclusive" and sys.platform != "win32":
        pytest.skip("a trava de um trecho que nega a leitura é do Windows")
    raw = sqlite3.connect(db)
    raw.execute("INSERT OR REPLACE INTO settings VALUES ('session_on_open', ?), ('install_id', ?)", (mode, INSTALL))
    raw.commit()
    raw.close()
    monkeypatch.setattr(engine, "WindowsInventory", Desk)
    monkeypatch.setattr(engine, "stdin_reader", lambda commands: None)  # the overlay does not request exit
    monkeypatch.setattr(engine.Engine, "run", lambda self, desktop: self.publish(force=True))
    kept, copies = db.parent / "kept", db_backup.folder_for(db)
    shutil.copytree(copies, kept)
    shutil.copyfile(db, kept / db.name)

    def open_it():
        code, lines = _main(db, monkeypatch, capsys)
        waits = [line["kind"] for line in lines if line["type"] == "db_wait"]
        assert not any(line["type"] == "db_problem" for line in lines)
        state = [line for line in lines if line["type"] == "state"][-1]
        del state["health"]["log"]["since"]  # this startup's time
        return code, waits, state, _world(db)

    control = open_it()
    assert control[:2] == (0, [])
    shutil.rmtree(copies)
    shutil.copytree(kept, copies, ignore=lambda *_: {db.name})
    shutil.copyfile(kept / db.name, db)
    held, clock = [], [0.0]
    hits = _at_the_reads(monkeypatch, lambda: held.append(_hold(db, how)))

    def sleep(pause):
        clock[0] += pause
        assert clock[0] <= seconds, "O motor continuou esperando depois que a trava foi solta"
        if held and clock[0] >= seconds - 1e-6:
            held.pop()()

    interval = max(2.0, seconds / 10)  # the 20 and 90 s locks go beyond the eighth attempt
    monkeypatch.setattr(engine_start, "WAIT_SECONDS", interval)
    monkeypatch.setattr(engine_start, "CHECK_SECONDS", interval)
    waiting = engine_start.open_when_possible

    def wait_for_release(build, emit, commands, **kwargs):
        locked_error = None

        def attempt():
            nonlocal locked_error
            if held and locked_error is not None:
                raise locked_error.with_traceback(None)
            try:
                return build()
            except sqlite3.OperationalError as error:
                if held:
                    locked_error = error
                raise

        # Let SQLite encounter the real lock once. Repeating Windows file I/O
        # on the same locked bytes incurs real VFS retries even with a fake clock.
        return waiting(attempt, emit, commands, sleep=sleep, **kwargs)

    monkeypatch.setattr(engine_start, "open_when_possible", wait_for_release)
    try:
        code, waits, state, world = open_it()
    finally:
        while held:
            held.pop()()
    assert hits and clock[0] == seconds and len(waits) == 1
    assert code == 0 and state == control[2] and world == control[3]
