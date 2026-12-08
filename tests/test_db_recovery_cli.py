"""Packaged commands when another process uses the database or the database really is corrupt."""

from contextlib import ExitStack, contextmanager
from importlib import import_module
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from types import SimpleNamespace

import pytest

from test_db_recovery import _corrupt, _good_db_with_backup, _setting
from truediv import db_backup, db_recovery, engine_lock


COMMANDS = ("db-status", "restore", "new-db")
_LOCK_RANGE = """
import ctypes, msvcrt, os, sys
from ctypes import wintypes

create = ctypes.WinDLL('kernel32', use_last_error=True).CreateFileW
create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                   wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
create.restype = wintypes.HANDLE
# GENERIC_READ | GENERIC_WRITE; compartilha leitura e escrita, e opcionalmente renomear/apagar.
handle = create(sys.argv[1], 0xC0000000, int(sys.argv[2]), None, 3, 0, None)
if handle == wintypes.HANDLE(-1).value:
    raise ctypes.WinError(ctypes.get_last_error())
with os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDWR | os.O_BINARY), 'r+b') as stream:
    size = int(sys.argv[3])
    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, size)
    print('locked', flush=True)
    sys.stdin.buffer.read()
    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, size)
"""


@contextmanager
def _locked(path, share, size=8):
    with subprocess.Popen([sys.executable, "-c", _LOCK_RANGE, str(path), str(share), str(size)], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW) as holder:
        try:
            assert holder.stdout.readline().strip() == b"locked"
            yield
        finally:
            try:
                holder.communicate(timeout=5)  # close stdin so the child releases the lock
            except subprocess.TimeoutExpired:
                holder.kill()
                holder.communicate()
                raise
        assert holder.returncode == 0


@pytest.fixture
def run_command(tmp_path, monkeypatch, capsys):
    packaging = Path(__file__).resolve().parents[1] / "tools" / "packaging"
    monkeypatch.syspath_prepend(str(packaging))
    entry = import_module("engine_entry")
    monkeypatch.setenv("TRUEDIV_USER_DATA_DIR", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(entry, "_reconfigure_streams", lambda: None)
    monkeypatch.setattr(engine_lock, "hold", lambda: SimpleNamespace(release=lambda: None))

    def run(command):
        monkeypatch.setattr(sys, "argv", ["truediv-engine.exe", command])
        code = entry.main()
        output = capsys.readouterr()
        assert not output.err
        return code, json.loads(output.out)

    return run


@pytest.mark.skipif(sys.platform != "win32", reason="trava de faixa do Windows")
@pytest.mark.parametrize("share", [3, 7], ids=["sem-share-delete", "com-share-delete"])
@pytest.mark.parametrize("command", COMMANDS)
def test_command_reports_locked_range_and_leaves_the_database_in_place(tmp_path, run_command, command, share):
    db, copy = _good_db_with_backup(tmp_path)
    before, backup = db.read_bytes(), copy.read_bytes()
    with _locked(db, share):
        code, result = run_command(command)

    _assert_locked(command, code, result)
    assert db.read_bytes() == before and copy.read_bytes() == backup
    assert list(db_backup.folder_for(db).iterdir()) == [copy]


def _assert_locked(command, code, result):
    if command == "db-status":
        assert code == 0 and result["state"] == "unknown"
    else:
        assert code == 1 and result["ok"] is False
    message = result.get("message", "")
    assert "travado por outro programa" in message and "tente de novo" in message, result
    assert all(hint in message for hint in ("TrueDiv", "OneDrive", "Dropbox", "antivírus"))
    assert "error" not in result and "corrupt" not in str(result).lower()


@pytest.mark.skipif(sys.platform != "win32", reason="trava de faixa do Windows")
@pytest.mark.parametrize("command", COMMANDS)
def test_command_checks_the_lock_again_after_reading(tmp_path, monkeypatch, run_command, command):
    db, copy = _good_db_with_backup(tmp_path)
    before, backup = db.read_bytes(), copy.read_bytes()
    read = db_recovery._read_payloads
    with ExitStack() as held:
        def lock_after_read(connection):
            read(connection)
            held.enter_context(_locked(db, 7))

        monkeypatch.setattr(db_recovery, "_read_payloads", lock_after_read)
        code, result = run_command(command)

    _assert_locked(command, code, result)
    assert db.read_bytes() == before and copy.read_bytes() == backup
    assert list(db_backup.folder_for(db).iterdir()) == [copy]


@pytest.mark.skipif(sys.platform != "win32", reason="trava de faixa do Windows")
@pytest.mark.parametrize("command", COMMANDS)
def test_command_rechecks_a_read_error_after_the_lock_is_released(tmp_path, monkeypatch, run_command, command):
    db, copy = _good_db_with_backup(tmp_path)
    before, backup = db.read_bytes(), copy.read_bytes()
    read = db_recovery._read_payloads
    attempts = []

    def lock_first_read(connection):
        if attempts:
            read(connection)
            attempts.append("ok")
            return
        with _locked(db, 7, len(before)):
            try:
                read(connection)
            except sqlite3.DatabaseError as error:
                attempts.append(error.sqlite_errorname)
                raise

    monkeypatch.setattr(db_recovery, "_read_payloads", lock_first_read)
    code, result = run_command(command)

    assert attempts == ["SQLITE_IOERR_READ", "ok"], result
    if command == "db-status":
        assert code == 0 and result["state"] == "unknown"
    else:
        assert code == 1 and result["ok"] is False
    message = result["message"]
    assert all(hint in message for hint in ("TrueDiv", "OneDrive", "Dropbox", "antivírus", "tente de novo"))
    assert "corrupt" not in str(result).lower()
    assert db.read_bytes() == before and copy.read_bytes() == backup
    assert list(db_backup.folder_for(db).iterdir()) == [copy]


@pytest.mark.parametrize("where", ["move", "finish", "copy"])
def test_recovery_logs_the_stack_without_printing_the_raw_error(tmp_path, monkeypatch, run_command, where):
    db, _ = _good_db_with_backup(tmp_path)
    command = "new-db"
    error_text = r"[WinError 32] C:\synthetic\banco.db"

    def fail(*args, **kwargs):
        error = sqlite3.OperationalError(error_text) if where == "finish" else OSError(error_text)
        raise error

    if where == "move":
        monkeypatch.setattr(db_recovery, "_move_group", fail)
    elif where == "finish":
        monkeypatch.setattr(db_recovery, "_half_written", lambda _: [db])
        monkeypatch.setattr(db_recovery, "_known_state", lambda _: "ok")
        monkeypatch.setattr(db_recovery.sqlite3, "connect", fail)
    else:
        _corrupt(db)
        monkeypatch.setattr(db_backup, "copy_database", fail)
        command = "restore"

    before = db.read_bytes()
    code, result = run_command(command)
    assert code == 1 and result["ok"] is False
    assert "WinError" not in result["message"] and "synthetic" not in result["message"]
    log = (db.parent / "truediv.log").read_text(encoding="utf-8")
    assert "Traceback (most recent call last)" in log and error_text in log
    assert db.read_bytes() == before


@pytest.mark.parametrize("command", COMMANDS)
def test_command_still_recovers_real_corruption(tmp_path, run_command, command):
    db, copy = _good_db_with_backup(tmp_path)
    broken = _corrupt(db)
    code, result = run_command(command)

    assert code == 0
    if command == "db-status":
        assert result["state"] == "corrupt" and result["backups"][0]["name"] == copy.name
        assert db.read_bytes() == broken
        return
    assert result["ok"] and result["previous_state"] == "corrupt"
    saved = db_backup.folder_for(db) / result["saved"]
    assert "set_aside-corrupt" in saved.name and saved.read_bytes() == broken
    if command == "restore":
        assert result["restored"] == copy.name and _setting(db, "marca") == "da-copia"
    else:
        assert db_recovery.diagnose(db)["state"] == "ok"
        assert _setting(db, "marca") is None


@pytest.mark.parametrize("command", COMMANDS)
@pytest.mark.parametrize("cwd", ["program", "elsewhere"])
@pytest.mark.parametrize("configured", [False, True])
def test_packaged_recovery_uses_user_data_regardless_of_working_directory(
        tmp_path, monkeypatch, run_command, command, cwd, configured):
    entry = import_module("engine_entry")
    program = tmp_path / "program"
    running = tmp_path / cwd
    running.mkdir()
    appdata = tmp_path / "appdata"
    user = tmp_path / "override" if configured else appdata / "TrueDiv"
    monkeypatch.chdir(running)
    monkeypatch.setenv("APPDATA", str(appdata))
    if configured:
        monkeypatch.setenv("TRUEDIV_USER_DATA_DIR", str(user))
    else:
        monkeypatch.delenv("TRUEDIV_USER_DATA_DIR", raising=False)
    monkeypatch.setattr(entry, "_program_folder", lambda: program)
    db, copy = _good_db_with_backup(user)
    if command == "restore":
        _corrupt(db)

    code, result = run_command(command)
    assert code == 0 and not (running / "data").exists() and not (program / "data").exists()
    if command == "db-status":
        assert result["state"] == "ok" and result["backups"][0]["name"] == copy.name
    elif command == "restore":
        assert result["restored"] == copy.name and _setting(db, "marca") == "da-copia"
    else:
        assert result["saved"] and db_recovery.diagnose(db)["state"] == "ok"
        assert _setting(db, "marca") is None
