"""Engine exit with stdin still open, the way Electron closes it (G4 of the 29/11 review, shutdown M3).

Measure every exit in a child process running the real functions. The parent never closes the pipe before the child exits
(so avoid `communicate`, which closes stdin and hides the crash). No test starts the real engine: no single-engine lock,
no game window, no network, and a database in a temporary folder.
"""

from collections import Counter
import ctypes
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading

import pytest

ROOT = Path(__file__).resolve().parents[1]
EXITS = 20
QUIET = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)

# The child exits only after `state` arrives and the thread has time to return to the blocking read.
READER = f"""
import queue, sys, threading, time
sys.path[:0] = [{str(ROOT)!r}, {str(ROOT / "tools" / "packaging")!r}]
from truediv import engine_loop
assert engine_loop.__file__.startswith({str(ROOT)!r}), engine_loop.__file__
commands = queue.Queue()
%s
threading.Thread(target=engine_loop.stdin_reader, args=(commands,), daemon=True).start()
assert commands.get(timeout=30) == {{"cmd": "state"}}
time.sleep(0.05)
"""
PACKAGED = """
sys.frozen = True
import engine_entry
engine_entry._reconfigure_streams()
"""

# The engine's `main` with fake capture, lock, and seed. The map is open and unsaved before the loop.
# After `main`, the child records what was already on disk and whether the database was closed.
FAKE_ENGINE = """
import contextlib, json, sqlite3, sys
from datetime import datetime, timedelta
from types import SimpleNamespace
from truediv import engine
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.runs import Stack

seen = {}
run = engine.Engine.run

def run_with_an_open_map(self, desktop):
    seen["engine"], at = self, datetime.now().astimezone() - timedelta(minutes=5)
    self.tracker.snapshot({"chaos": Stack(10, 0.1)}, at)
    self.tracker.feed(AreaGenerated(at, "MapPit", 240446755, 79))
    self.tracker.feed(AreaLoaded(at, "MapPit", 240446755))
    seen["before"] = self.store.db.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
    run(self, desktop)

engine.Engine.run = run_with_an_open_map
engine.EngineLock = lambda: SimpleNamespace(acquire=lambda: True, release=lambda: None)
engine.WindowsInventory = lambda: contextlib.nullcontext(SimpleNamespace())
engine.dev_seed.complete = lambda *args: []
sys.argv = ["truediv.engine", "Client.txt", "--json"]
code = engine.main()
try:
    seen["engine"].store.db.execute("SELECT 1")
    closed = False
except sqlite3.ProgrammingError:
    closed = True
with open("exit.json", "w", encoding="utf-8") as report:
    json.dump({"code": code, "runs_before": seen["before"], "closed": closed}, report)
raise SystemExit(code)
"""


@pytest.fixture(autouse=True)
def no_crash_window():
    """The crashing child does not call WerFault (window or dump on the runner's machine). Error mode is inherited."""
    if sys.platform != "win32":
        yield
        return
    before = ctypes.windll.kernel32.SetErrorMode(0x8003)  # no critical-error, crash, or file dialog
    yield
    ctypes.windll.kernel32.SetErrorMode(before)


def _leave(args, cwd, *, sent=b'{"cmd": "state"}\n', flood=False):
    """(exit code, stderr) from a child that exits while stdin is still open on the parent's side. `flood`: the parent writes continuously."""
    # stderr to a file: nobody needs to drain a pipe while the parent waits for the child to exit.
    with open(cwd / "stderr.txt", "w+b") as errors:
        process = subprocess.Popen(args, cwd=cwd, bufsize=0, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                   stderr=errors, creationflags=QUIET,
                                   env={**os.environ, "PYTHONPATH": str(ROOT), "PYTHONIOENCODING": "utf-8",
                                        "TRUEDIV_PRICE_FEED_URL": "off",
                                        "TEMP": str(cwd), "TMP": str(cwd), "TMPDIR": str(cwd)})

        def write():
            try:
                process.stdin.write(sent)
                while flood:
                    process.stdin.write(b'{"cmd": "history"}\n' * 50)
            except OSError:
                pass  # the child has already exited

        writer = threading.Thread(target=write, daemon=True)
        writer.start()
        try:
            code = process.wait(60)  # exiting too late also fails
        finally:
            process.kill()
            process.wait()
            writer.join(30)
            process.stdin.close()
        errors.seek(0)
        return code, errors.read().decode("utf-8", "replace")


def _all_clean(ends):
    """Only exit codes in the first assert, so the failure shows the complete count."""
    assert Counter(code for code, _ in ends) == {0: len(ends)}, ends[0][1]
    assert {errors for _, errors in ends} == {""}


def _catalog(folder):
    target = folder / "data" / "cache" / "catalog.json"
    target.parent.mkdir(parents=True)
    target.write_bytes((ROOT / "data" / "cache" / "catalog.json").read_bytes())


@pytest.mark.parametrize("setup, exits", [("", EXITS), (PACKAGED, 5)], ids=["repo", "packaged"])
def test_process_leaves_with_the_parent_pipe_still_open(tmp_path, setup, exits):
    _all_clean([_leave([sys.executable, "-u", "-c", READER % setup], tmp_path) for _ in range(exits)])


def test_process_leaves_while_the_parent_is_still_writing(tmp_path):
    _all_clean([_leave([sys.executable, "-u", "-c", READER % ""], tmp_path, flood=True) for _ in range(5)])


def test_demo_leaves_with_the_parent_pipe_still_open(tmp_path):
    """The demo reads text from `sys.stdin` with the reference in the thread itself. It does not crash, as guarded here."""
    _catalog(tmp_path)
    lines = "".join(json.dumps(message) + "\n" for message in ({"cmd": "history"}, {"cmd": "quit"}))
    _all_clean([_leave([sys.executable, "-u", "-m", "truediv.demo"], tmp_path, sent=lines.encode()) for _ in range(5)])


def test_quit_saves_the_open_map_and_closes_the_database_before_the_process_ends(tmp_path):
    _catalog(tmp_path)
    (tmp_path / "Client.txt").write_text("", encoding="utf-8")
    end = _leave([sys.executable, "-u", "-c", FAKE_ENGINE], tmp_path, sent=b'{"cmd": "quit"}\n')
    assert end == (0, "")
    report = json.loads((tmp_path / "exit.json").read_text(encoding="utf-8"))
    assert report == {"code": 0, "runs_before": 0, "closed": True}
    data = tmp_path / "data"
    assert not [path.name for path in data.glob("truediv.db-*")]  # neither journal nor WAL left to apply
    db = sqlite3.connect(data / "truediv.db")
    try:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        area, ended_at, missing, seconds = db.execute(
            "SELECT area, ended_at, missing_segments, map_seconds FROM runs").fetchone()
    finally:
        db.close()
    assert area == "MapPit" and ended_at and missing == 1 and seconds >= 290  # session closed mid-map
    assert "Lendo Client.txt" in (data / "truediv.log").read_text(encoding="utf-8")
