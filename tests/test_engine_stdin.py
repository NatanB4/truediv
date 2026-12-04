"""Read engine stdin directly from the descriptor (G4): reconstruct lines and never let input kill the engine."""

import io
import json
import logging
import os
from pathlib import Path
import queue
import sqlite3
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest

from truediv import engine_loop, engine_start
from truediv.engine_loop import (MAX_LINE_BYTES, NOT_JSON, NOT_OBJECT, READ_BYTES, TOO_BIG, Dropped, pipe_lines,
                                 stdin_reader)

ROOT = Path(__file__).resolve().parents[1]
QUIET = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
STATE = b'{"cmd": "state"}'


def _lines(*chunks):
    return list(pipe_lines(iter([*chunks, b""]).__next__))


def _drain(commands):
    return [commands.get_nowait()["cmd"] for _ in range(commands.qsize())]


def _read(monkeypatch, stdin):
    monkeypatch.setattr(sys, "stdin", stdin)
    commands = queue.Queue()
    stdin_reader(commands)
    return commands


def _read_pipe(monkeypatch, *pieces):
    """The commands `stdin_reader` extracts from a real pipe. The other end writes and closes."""
    reading, writing = os.pipe()

    def write():
        with os.fdopen(writing, "wb", buffering=0) as pipe:
            for piece in pieces:
                view = memoryview(piece)
                while view:
                    view = view[pipe.write(view):]

    writer = threading.Thread(target=write, daemon=True)
    writer.start()
    try:
        commands = _read(monkeypatch, SimpleNamespace(fileno=lambda: reading))
    finally:
        os.close(reading)
    writer.join(30)
    return commands


@pytest.mark.parametrize("chunks, lines", [
    ((b'{"cmd"', b': "st', b'ate"}', b"\n"), [STATE]),  # startup in multiple chunks
    ((b"a\nb\nc\n",), [b"a", b"b", b"c"]),  # several lines in one chunk
    ((b"a\nb", b"c\nd\n"), [b"a", b"bc", b"d"]),
    ((b"a\n", b"\n", b"b\n"), [b"a", b"", b"b"]),  # empty line
    ((b"a\r", b"\nb\r\n"), [b"a\r", b"b\r"]),  # JSON ignores the trailing \r
    ((b"a\nb",), [b"a", b"b"]),  # last line without a newline
    ((), []),
])
def test_chunks_become_lines(chunks, lines):
    assert _lines(*chunks) == lines


def test_every_way_to_split_the_bytes_gives_the_same_lines():
    """Chunks from 1 byte to the whole text: a UTF-8 character split across chunks changes nothing."""
    data = '{"name": "Átlas ✓ 🗺"}\r\n\n{"cmd": "x"}'.encode()
    expected = ['{"name": "Átlas ✓ 🗺"}\r', "", '{"cmd": "x"}']
    for size in range(1, len(data) + 1):
        pieces = [data[at:at + size] for at in range(0, len(data), size)]
        assert [line.decode() for line in _lines(*pieces)] == expected


def test_line_ceiling_drops_only_the_big_line(monkeypatch):
    monkeypatch.setattr(engine_loop, "MAX_LINE_BYTES", 8)
    assert _lines(b"12345678\n", b"ok\n") == [b"12345678", b"ok"]  # still accepted at the limit
    assert _lines(b"123456789\nok\n") == [b"ok"]  # in one chunk with the newline
    assert _lines(b"12345678", b"9\nok\n") == [b"ok"]  # the chunk that exceeds the limit contains the newline
    assert _lines(b"123456789", b"0", b"more\nok\n") == [b"ok"]  # the rest of the large line does not become another line
    assert _lines(b"ok\n123456789") == [b"ok"]  # end of pipe in the middle of the large line
    assert _lines(b"123456789\n123456789\nok\n") == [b"ok"]


def test_line_ceiling_is_one_mebibyte_to_the_byte(monkeypatch):
    """The real limit, without changing the constant: exactly 1 MiB passes, one byte more fails."""
    assert MAX_LINE_BYTES == 1_048_576
    exact = b'{"cmd": "' + b"a" * (1_048_576 - 11) + b'"}'
    assert len(exact) == 1_048_576
    commands = _read_pipe(monkeypatch, exact, b"\n", exact[:9], b"a", exact[9:], b"\n", STATE, b"\n")
    assert [len(name) for name in _drain(commands)] == [1_048_576 - 11, len("state"), len("quit")]


def test_big_line_is_never_kept_in_memory():
    import tracemalloc

    chunk, left = b"x" * READ_BYTES, [(64 << 20) // READ_BYTES]

    def read():
        left[0] -= 1
        return chunk if left[0] >= 0 else b""

    tracemalloc.start()
    assert list(pipe_lines(read)) == []
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert peak < 4 << 20  # 64 MiB read without keeping it


def test_dropped_lines_are_counted_by_reason_and_never_shown(monkeypatch, caplog):
    secret = b"nome-da-sessao-do-jogador"
    big = b'{"cmd": "x", "name": "' + secret + b"a" * (1 << 20) + b'"}'
    lines = [big, b"[1, " + b'"' + secret + b'"]', b'{"cmd": ' + secret, b"", b"  ", STATE]
    with caplog.at_level(logging.WARNING, logger="truediv.engine_loop"):
        commands = _read_pipe(monkeypatch, *(line + b"\n" for line in lines), big)
    assert _drain(commands) == ["state", "quit"]
    texts = [record.getMessage() for record in caplog.records]
    assert texts == [f"Linha do overlay descartada: {why} (1 até agora)." for why in (TOO_BIG, NOT_OBJECT, NOT_JSON)]
    assert secret.decode() not in caplog.text
    assert not any(record.exc_info for record in caplog.records)


@pytest.mark.parametrize(("chunks", "count"), [
    ((b"123456789\nok\n",), 1), ((b"123456789", b"0", b"1\nok\n"), 1), ((b"123456789\n123456789\n",), 2),
    ((b"ok\n123456789",), 1), ((b"123456789", b"0"), 1), ((b"12345678\n", b"ok"), 0)])
def test_every_big_line_is_counted_once_even_at_the_end_of_the_pipe(monkeypatch, chunks, count):
    monkeypatch.setattr(engine_loop, "MAX_LINE_BYTES", 8)
    dropped = []
    list(pipe_lines(iter([*chunks, b""]).__next__, dropped.append))
    assert dropped == [TOO_BIG] * count


def test_dropped_lines_do_not_fill_the_log(caplog):
    dropped = Dropped()
    with caplog.at_level(logging.WARNING, logger="truediv.engine_loop"):
        for _ in range(250):
            dropped(TOO_BIG)
    assert [record.args[1] for record in caplog.records] == [1, 100, 200] and dropped.counts == {TOO_BIG: 250}


def test_two_megabyte_line_is_dropped_and_the_reader_goes_on(monkeypatch):
    big = b'{"cmd": "big", "x": "' + b"a" * (2 * MAX_LINE_BYTES) + b'"}\n'
    assert _drain(_read_pipe(monkeypatch, STATE, b"\n", big, b'{"cmd": "history"}\n')) == ["state", "history", "quit"]


def test_burst_of_ten_thousand_commands_keeps_every_one_in_order(monkeypatch):
    burst = b"".join(b'{"cmd": "c%d"}\n' % number for number in range(10_000))
    assert _drain(_read_pipe(monkeypatch, burst)) == [f"c{number}" for number in range(10_000)] + ["quit"]


def test_bad_lines_from_the_pipe_are_skipped_and_quit_comes_once(monkeypatch):
    lines = (b"\n", STATE + b"\r\n", b"\xff\xfe\x81\n", b"[1]\n", b"7\n", b"null\n", b"nao e json\n", b'{"cmd": "end"}')
    assert _drain(_read_pipe(monkeypatch, *lines)) == ["state", "end", "quit"]


@pytest.mark.parametrize("deep", [b"[" * 100_000, b'{"a":' * 100_000, b'{"cmd":' + b"[" * (MAX_LINE_BYTES - 10)],
                         ids=["list", "object", "at-the-ceiling"])
@pytest.mark.parametrize("source", ["pipe", "stream"])
def test_line_nested_too_deep_is_skipped(monkeypatch, deep, source):
    """The JSON `RecursionError` killed the thread, and the engine received `quit`."""
    if source == "pipe":
        commands = _read_pipe(monkeypatch, deep, b"\n", STATE, b"\n")
    else:
        commands = queue.Queue()
        stdin_reader(commands, io.BytesIO(deep + b"\n" + STATE))
    assert _drain(commands) == ["state", "quit"]


def test_line_nested_too_deep_is_skipped_in_a_thread():
    """The engine reads in a thread with a smaller stack."""
    commands = queue.Queue()
    thread = threading.Thread(target=stdin_reader, args=(commands, [b"[" * 900_000, STATE]))
    thread.start()
    thread.join(60)
    assert _drain(commands) == ["state", "quit"]


def _closed():
    stream = io.TextIOWrapper(io.BytesIO())
    stream.close()
    return stream


@pytest.mark.parametrize("stdin", [None, io.StringIO('{"cmd": "state"}\n'), _closed(), SimpleNamespace()],
                         ids=["none", "no-descriptor", "closed", "no-fileno"])
def test_without_a_stdin_descriptor_the_engine_gets_quit_once(monkeypatch, stdin):
    assert _drain(_read(monkeypatch, stdin)) == ["quit"]


def test_read_error_still_sends_quit_once(monkeypatch):
    chunks = iter([STATE + b'\n{"cmd": "hal'])

    def read(fd, size):
        for chunk in chunks:
            return chunk
        raise OSError("pipe quebrado")

    monkeypatch.setattr(sys, "stdin", SimpleNamespace(fileno=lambda: 0))
    monkeypatch.setattr(engine_loop, "os", SimpleNamespace(read=read))
    commands = queue.Queue()
    with pytest.raises(OSError, match="pipe quebrado"):
        stdin_reader(commands)
    assert _drain(commands) == ["state", "quit"]  # a partial line does not become a command


@pytest.mark.parametrize("packaged", [False, True], ids=["repo", "packaged"])
def test_stdin_redirected_from_a_file(tmp_path, packaged):
    """0x1A (end of file in text mode) and CRLF do not truncate the read, even with stdin reconfigured."""
    setup = "import engine_entry; engine_entry._reconfigure_streams()" if packaged else ""
    code = f"""
import sys, queue, json
sys.path[:0] = [{str(ROOT)!r}, {str(ROOT / "tools" / "packaging")!r}]
{setup}
from truediv.engine_loop import stdin_reader
commands = queue.Queue()
stdin_reader(commands)
print(json.dumps([commands.get_nowait() for _ in range(commands.qsize())]))
"""
    source = tmp_path / "commands.txt"
    source.write_bytes('{"cmd": "state"}\r\n\x1a\r\n\r\n{"cmd": "nome", "x": "Átlas"}'.encode())
    with source.open("rb") as stdin:
        done = subprocess.run([sys.executable, "-u", "-c", code], stdin=stdin, capture_output=True, timeout=60,
                              cwd=tmp_path, creationflags=QUIET)
    assert done.returncode == 0 and done.stderr.count(b"Linha do overlay descartada") == 1  # only the 0x1A line
    assert b"Traceback" not in done.stderr and len(done.stderr.splitlines()) == 1
    assert json.loads(done.stdout) == [{"cmd": "state"}, {"cmd": "nome", "x": "Átlas"}, {"cmd": "quit"}]


# The order of commands arriving while waiting for the database (M5)
@pytest.mark.parametrize("last", [{"cmd": "state"}, {"cmd": "quit"}], ids=["state", "quit"])
def test_orders_that_arrive_during_and_after_the_wait_keep_their_order(last):
    commands, tries = queue.Queue(), []
    sent = [{"cmd": "profile_activate", "id": 1}, "não é um objeto", {"cmd": "run_cost"}, {"cmd": "state"}]
    for message in sent:
        commands.put(message)

    def build():
        tries.append(1)
        if len(tries) == 1:
            raise sqlite3.OperationalError("database is locked")
        commands.put({"cmd": "profile_activate", "id": 2})  # arrive while the engine is being assembled
        commands.put(last)
        return "motor"

    assert engine_start.open_when_possible(build, lambda message: None, commands, lambda seconds: None) == "motor"
    assert [commands.get_nowait() for _ in range(commands.qsize())] == [*sent, {"cmd": "profile_activate", "id": 2}, last]


def test_quit_during_the_wait_is_seen_behind_other_orders_and_stays_in_the_queue():
    commands = queue.Queue()
    sent = [{"cmd": "history"}, {"cmd": "quit"}, {"cmd": "state"}]
    for message in sent:
        commands.put(message)

    def build():
        raise sqlite3.OperationalError("database is locked")

    assert engine_start.open_when_possible(build, lambda message: None, commands, lambda seconds: None) is None
    assert [commands.get_nowait() for _ in range(commands.qsize())] == sent
