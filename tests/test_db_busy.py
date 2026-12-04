"""Database busy in another program: the engine exits with its own code, changes nothing, and makes no backup per attempt."""

import ctypes
from datetime import datetime
from functools import partial
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys

import pytest

from test_db_recovery import _corrupt, _good_db_with_backup, _run_engine_main
from truediv import db_backup, db_busy, db_recovery, db_schema, engine, store


@pytest.fixture(autouse=True)
def short_wait(monkeypatch):
    """SQLite's shorter lock wait (the real one is 5 s per attempt)."""
    real = sqlite3.connect
    monkeypatch.setattr(store.sqlite3, "connect", lambda *args, **kw: real(*args, **{**kw, "timeout": 0.1}))


def _hold(db, how):
    holder = sqlite3.connect(db, isolation_level=None)
    holder.execute(how)
    return holder


def _files(db):
    return {path.relative_to(db.parent): path.read_bytes() for path in [db, *db_backup.folder_for(db).glob("*")]}


def _waits(result):
    """The engine waits for the database: it exits with the code Electron recognizes or keeps waiting itself (`db_wait`)."""
    code, lines = result
    assert not any(line["type"] == "db_problem" for line in lines) and "reinst" not in str(lines).lower()
    return code == db_busy.DB_BUSY_EXIT == 77 or (code == 0 and any(line["type"] == "db_wait" for line in lines))


def _old_schema(db):
    raw = sqlite3.connect(db, isolation_level=None)
    raw.execute("PRAGMA user_version = 1")
    raw.close()


def test_proof_of_writing_lets_the_db_go(tmp_path):
    """First in the file: with the probe open, the next backup of the same database would spin forever."""
    opened = store.RunStore(tmp_path / "truediv.db")
    opened._prove_writable()
    assert not opened.db.in_transaction
    other = _hold(tmp_path / "truediv.db", "BEGIN EXCLUSIVE")
    with pytest.raises(sqlite3.OperationalError):
        opened._prove_writable()
    other.rollback()
    with pytest.MonkeyPatch.context() as patch:  # failure after BEGIN releases the lock too
        patch.setattr(store.db_schema, "version", lambda _db: "inválida'")
        with pytest.raises(sqlite3.OperationalError):
            opened._prove_writable()
    assert not opened.db.in_transaction
    other.execute("BEGIN EXCLUSIVE")
    other.close()
    opened.db.close()


def test_engine_with_a_locked_db_exits_with_the_busy_code(tmp_path, monkeypatch, capsys):
    db, _ = _good_db_with_backup(tmp_path)
    for _ in range(6):  # more than the 5 failures at which the supervisor gave up
        holder = _hold(db, "BEGIN EXCLUSIVE")
        try:
            assert _waits(_run_engine_main(tmp_path, db, monkeypatch, capsys))
        finally:
            holder.close()


@pytest.mark.parametrize("how", ["BEGIN EXCLUSIVE", "BEGIN IMMEDIATE"])
def test_waiting_to_migrate_makes_no_copy_and_touches_nothing(tmp_path, monkeypatch, capsys, how):
    """A write-only lock still permits reads. Without probing first, each attempt left another `pre_migration`
    backup and rotation (5) deleted the earlier ones."""
    db, _ = _good_db_with_backup(tmp_path)
    _old_schema(db)
    before = _files(db)
    holder = _hold(db, how)
    try:
        assert all([_waits(_run_engine_main(tmp_path, db, monkeypatch, capsys)) for _ in range(7)])
    finally:
        holder.close()
    assert _files(db) == before
    opened = store.RunStore(db)  # lock released: open, migrate, and back up once
    assert db_schema.version(opened.db) == db_schema.SCHEMA_VERSION
    opened.db.close()
    copies = [b.kind for b in db_backup.list_backups(db_backup.folder_for(db))]
    assert copies.count("pre_migration") == 1


def test_a_reader_that_would_block_the_commit_also_waits_before_the_copy(tmp_path):
    db, _ = _good_db_with_backup(tmp_path)
    _old_schema(db)
    before = _files(db)
    reader = _hold(db, "BEGIN")
    reader.execute("SELECT COUNT(*) FROM runs").fetchone()
    with pytest.raises(sqlite3.OperationalError) as caught:
        store.RunStore(db)
    reader.close()
    assert db_busy.unavailable(caught.value) and _files(db) == before


def test_proof_of_writing_never_undoes_what_is_open(tmp_path):
    opened = store.RunStore(tmp_path / "truediv.db")
    opened.db.execute("CREATE TABLE extra (n)")
    opened.db.execute("INSERT INTO extra VALUES (1)")
    assert opened.db.in_transaction
    opened._prove_writable()
    opened.db.commit()
    assert opened.db.execute("SELECT n FROM extra").fetchall() == [(1,)]
    opened._prove_writable()
    assert not opened.db.in_transaction
    opened.db.close()


def _deny(path, how):
    """Deny writes to the database file or file creation in its folder. Return the action that restores access."""
    if how == "file":
        mode = path.stat().st_mode
        path.chmod(stat.S_IREAD)
        return lambda: path.chmod(mode)
    folder = path.parent
    if sys.platform != "win32":
        mode = folder.stat().st_mode
        folder.chmod(0o555)
        return lambda: folder.chmod(mode)
    user = os.environ["USERNAME"]
    run = partial(subprocess.run, capture_output=True, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
    run(["icacls", str(folder), "/deny", f"{user}:(WD,AD)"])  # only in this folder: the backup folder still allows writes
    return lambda: run(["icacls", str(folder), "/remove:d", user])


@pytest.mark.skipif(getattr(os, "geteuid", lambda: 1)() == 0, reason="o root grava mesmo sem permissão")
@pytest.mark.parametrize("write", ["migration", "repair"])
@pytest.mark.parametrize("how", ["file", "folder"])
def test_db_that_cannot_be_written_makes_no_copy_however_many_attempts(tmp_path, monkeypatch, how, write):
    """Read-only database or folder denying file creation: `BEGIN EXCLUSIVE` succeeds, so only writing proves access."""
    home = tmp_path / "home"
    home.mkdir()
    db, _ = _good_db_with_backup(home)
    raw = sqlite3.connect(db, isolation_level=None)
    seeded = [db_backup.backup(raw, db_backup.folder_for(db), "pre_migration", datetime(2026, 1, n))
              for n in range(1, db_backup.KEEP_OTHER + 1)]
    if write == "migration":
        raw.execute("PRAGMA user_version = 1")
    else:  # the startup cost repair also backs up first
        raw.execute("""INSERT INTO runs (started_at, seed, area, entries, deaths, map_seconds, loot_divine, loot_json,
                       missing_segments, cost_json) VALUES ('2026-01-01', 1, 'x', 1, 0, 1, 1, '{}', 0, '{"total": Infinity}')""")
    raw.close()
    before, modified = _files(db), db.stat().st_mtime_ns
    undo = _deny(db, how)
    try:
        for _ in range(12):
            with pytest.raises(sqlite3.OperationalError) as caught:
                store.RunStore(db)
            assert db_busy.unavailable(caught.value)
    finally:
        undo()
    assert _files(db) == before and db.stat().st_mtime_ns == modified
    with monkeypatch.context() as patch:
        patch.setattr(store.RunStore, "_prove_writable", lambda _self: None)  # without the probe there would be a backup, so the case is meaningful
        store.RunStore(db).db.close()
    after = _files(db)
    created, = after.keys() - before.keys()
    assert created.name.endswith("-pre_migration.db")
    expired = seeded[0].relative_to(db.parent)
    assert before.keys() - after.keys() == {expired}
    assert all(after[path] == contents for path, contents in before.items() if path not in {Path(db.name), expired})


_DIE = """
import os, sqlite3, sys
from truediv import run_check, store
run_check.Connection.rollback = lambda self: os._exit(9)
opened = object.__new__(store.RunStore)
opened.db = sqlite3.connect(sys.argv[1], factory=run_check.Connection)
opened._prove_writable()
"""


@pytest.mark.parametrize("ending", ["finishes", "dies"])
@pytest.mark.parametrize("journal", ["delete", "truncate", "persist", "wal"])
def test_proof_of_writing_never_changes_the_db(tmp_path, journal, ending):
    """Even if it completes or the process dies between writing and rollback, the next opener finds the database unchanged."""
    db, _ = _good_db_with_backup(tmp_path)
    keeper = _hold(db, f"PRAGMA journal_mode = {journal}")  # still open: closing does not checkpoint the WAL
    keeper.execute("PRAGMA wal_autocheckpoint = 0")
    keeper.execute("PRAGMA user_version = 1")

    def look():
        paths = [db, *db.parent.glob("*-wal")]
        return [(p.name, p.read_bytes(), p.stat().st_mtime_ns) for p in paths]

    def rows():
        return [keeper.execute(sql).fetchall() for sql in (
            "PRAGMA user_version", "PRAGMA integrity_check", "SELECT * FROM runs")]

    content, before, seen = rows(), look(), keeper.execute("PRAGMA data_version").fetchone()
    if ending == "dies":
        assert subprocess.run([sys.executable, "-c", _DIE, str(db)], cwd=Path(store.__file__).parents[1],
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode == 9
        assert journal == "wal" or (db.parent / "truediv.db-journal").exists()  # died with the write still open
    else:
        opened = object.__new__(store.RunStore)
        opened.db = sqlite3.connect(db, factory=store.run_check.Connection)
        opened._prove_writable()
        opened.db.close()
    assert look() == before
    assert rows() == content and content[0] == [(1,)]
    if ending == "finishes":
        assert keeper.execute("PRAGMA data_version").fetchone() == seen
    keeper.close()
    again = sqlite3.connect(db)
    assert again.execute("PRAGMA user_version").fetchone() == (1,)
    assert again.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    again.close()
    if journal != "wal":  # in WAL mode, the last connection to close checkpoints already committed writes
        assert (db.read_bytes(), db.stat().st_mtime_ns) == before[0][1:]


@pytest.mark.parametrize("damage", ["corrupt", "newer"])
def test_corrupted_or_newer_db_keeps_its_own_code(tmp_path, monkeypatch, capsys, damage):
    db, _ = _good_db_with_backup(tmp_path)
    if damage == "corrupt":
        _corrupt(db)
    else:
        raw = sqlite3.connect(db, isolation_level=None)
        raw.execute(f"PRAGMA user_version = {db_schema.SCHEMA_VERSION + 1}")
        raw.close()
    code, lines = _run_engine_main(tmp_path, db, monkeypatch, capsys)
    assert code == db_recovery.DB_PROBLEM_EXIT and [x["kind"] for x in lines if x["type"] == "db_problem"] == [damage]


def test_database_error_that_is_not_about_access_still_raises(tmp_path, monkeypatch, capsys):
    def broken(*_args, **_kw):
        raise sqlite3.OperationalError("no such column: x")

    db, _ = _good_db_with_backup(tmp_path)
    monkeypatch.setattr(engine, "Engine", broken)
    with pytest.raises(sqlite3.OperationalError, match="no such column"):
        _run_engine_main(tmp_path, db, monkeypatch, capsys)


def test_access_error_that_reaches_the_end_of_main_is_a_wait_and_not_a_crash(tmp_path, monkeypatch, capsys):
    """The access error that none of the waits inside the engine caught exits with the wait code."""
    def busy(*_args, **_kw):
        error = sqlite3.OperationalError("database is locked")
        error.sqlite_errorname = "SQLITE_BUSY"
        raise error

    db, _ = _good_db_with_backup(tmp_path)
    monkeypatch.setattr(engine.dev_seed, "complete", busy)
    code, _lines = _run_engine_main(tmp_path, db, monkeypatch, capsys)
    assert code == db_busy.DB_BUSY_EXIT == 77


@pytest.mark.parametrize("name, expected", [
    ("SQLITE_BUSY", True), ("SQLITE_BUSY_SNAPSHOT", True), ("SQLITE_LOCKED", True), ("SQLITE_CANTOPEN", True),
    ("SQLITE_IOERR_LOCK", True), ("SQLITE_READONLY", True), ("SQLITE_PERM", True), ("SQLITE_PROTOCOL", True),
    ("SQLITE_CORRUPT", False), ("SQLITE_NOTADB", False), ("SQLITE_ERROR", False), ("SQLITE_FULL", False),
    ("SQLITE_CONSTRAINT_UNIQUE", False), ("", False), (None, False),
])
def test_only_access_errors_are_unavailable(name, expected):
    error = sqlite3.OperationalError("database is locked")
    error.sqlite_errorname = name
    assert db_busy.unavailable(error) is expected
    assert not db_busy.unavailable(ValueError("database is locked"))
    assert not db_busy.unavailable(None) and not db_busy.unavailable(db_schema.NewerSchemaError("x"))


@pytest.mark.skipif(sys.platform != "win32", reason="abertura exclusiva de arquivo é do Windows")
def test_file_opened_exclusively_by_another_program(tmp_path, monkeypatch, capsys):
    db, _ = _good_db_with_backup(tmp_path)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = ctypes.c_void_p
    handle = kernel.CreateFileW(str(db), 0x80000000, 0, None, 3, 0, None)
    try:
        assert _waits(_run_engine_main(tmp_path, db, monkeypatch, capsys))
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))
    assert db_recovery.diagnose(db)["state"] == "ok"
