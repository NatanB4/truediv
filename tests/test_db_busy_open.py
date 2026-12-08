"""Database locks mid-startup, with a map open: the engine waits (`db_wait`) and never reports corruption.
The diagnostic `quick_check` sees a locked section as a damaged page. The original error takes precedence."""

from contextlib import closing, nullcontext
import json
import os
import shutil
import sqlite3
import stat
import sys

import pytest

from history_world import World, freeze
from test_db_recovery import _corrupt, _run_engine_main
from test_engine_resilience import _engine
from test_open_map_reads import opened
from synthetic_grids import CACHE
from truediv import db_backup, db_busy, db_recovery, engine, engine_start, run_check, store

BAG = {f"item-{n}": [9, 0.37] for n in range(900)}  # large enough to occupy pages of its own
MARK = b'"item-450"'


@pytest.fixture
def db(tmp_path, monkeypatch):
    """Database with one open, read map, a backup alongside it, and the engine stopped."""
    freeze(monkeypatch)
    world = World(_engine(tmp_path))
    opened(world, False)
    world.engine.store.db.execute("UPDATE inventory_reads SET inventory_json = ? WHERE run_seed = 7", (json.dumps(BAG),))
    world.engine.store.db.commit()
    world.engine.store.backup("daily")
    world.engine.store.close()
    shutil.copytree(CACHE, tmp_path / "cache")
    return tmp_path / "truediv.db"


def _files(db):
    return {path.name: path.read_bytes() for path in [db, *db_backup.folder_for(db).glob("*")]}


def _content(files):
    """Exclude the header write counter (bytes 24-27 and 92-95): the write probe adds 1 without changing anything else."""
    return {name: data[:24] + data[28:92] + data[96:] for name, data in files.items()}


def _main(db, monkeypatch, capsys):
    real = sqlite3.connect
    monkeypatch.setattr(store.sqlite3, "connect", lambda *args, **kw: real(*args, **{**kw, "timeout": 0.1}))
    monkeypatch.setattr(db_recovery, "restorable", lambda _db: [])
    return _run_engine_main(db.parent, db, monkeypatch, capsys)


def _quick_retries(monkeypatch, limit):
    waits = []

    def sleep(seconds):
        waits.append(seconds)
        assert len(waits) <= limit, "O motor continuou esperando além do limite do teste"

    opening = engine_start.open_when_possible
    monkeypatch.setattr(engine_start, "open_when_possible", lambda *args, **kw: opening(*args, sleep=sleep, **kw))
    monkeypatch.setattr(engine_start, "WAIT_SECONDS", 1)
    monkeypatch.setattr(engine_start, "CHECK_SECONDS", 1)
    monkeypatch.setattr(engine, "stdin_reader", lambda commands: None)
    return waits


def _at_the_reads(monkeypatch, act):
    """`act` runs once between the map SELECT and the open map's reads SELECT."""
    hits = []

    def execute(self, sql, *args):
        if "FROM inventory_reads" in sql and "run_started_at = ? AND run_seed = ?" in sql and not hits:
            hits.append(sql)
            act()
            sqlite3.Connection.execute(self, "PRAGMA shrink_memory")  # read the page from the file again
        return sqlite3.Connection.execute(self, sql, *args)

    monkeypatch.setattr(run_check.Connection, "execute", execute, raising=False)
    return hits


def _waits(result):
    code, lines = result
    assert not [line for line in lines if line["type"] == "db_problem"]
    return code == 0 and _told(lines)


def _told(lines):
    """The engine said it was waiting for the database, exactly once."""
    return len([line for line in lines if line["type"] == "db_wait"]) == 1


def _damage(db, table):
    raw = sqlite3.connect(db)
    page = raw.execute("SELECT rootpage FROM sqlite_master WHERE name = ?", (table,)).fetchone()[0]
    size = raw.execute("PRAGMA page_size").fetchone()[0]
    raw.close()
    with open(db, "r+b") as stream:
        stream.seek((page - 1) * size)
        stream.write(b"\xff" * size)


@pytest.mark.skipif(sys.platform != "win32", reason="a trava de um trecho que nega a leitura é do Windows")
def test_piece_of_the_file_held_by_another_program_is_a_wait(db, monkeypatch, capsys):
    import msvcrt
    before = _files(db)
    with open(db, "r+b") as stream:
        at = before[db.name].rindex(MARK)

        def hold():
            stream.seek(at)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 8)

        hits = _at_the_reads(monkeypatch, hold)
        try:
            result = _main(db, monkeypatch, capsys)
            assert hits and db_recovery.diagnose(db)["state"] == "corrupt"  # the mistake the engine must avoid repeating
        finally:
            stream.seek(at)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 8)
    assert _waits(result)
    assert _content(_files(db)) == _content(before) and db_recovery.diagnose(db)["state"] == "ok"


def test_read_error_is_a_wait_even_if_the_check_calls_the_db_corrupted(db, monkeypatch, capsys):
    """The same mistake on any system: a map-row read error and a diagnostic that sees a damaged page."""
    def fail():
        error = sqlite3.OperationalError("disk I/O error")
        error.sqlite_errorname = "SQLITE_IOERR_READ"
        raise error

    before = _files(db)
    hits = _at_the_reads(monkeypatch, fail)
    monkeypatch.setattr(db_recovery, "diagnose", lambda _db: {"state": "corrupt", "schema": 5})
    assert _waits(_main(db, monkeypatch, capsys)) and hits
    assert _content(_files(db)) == _content(before)


@pytest.mark.skipif(sqlite3.sqlite_version_info < (3, 45, 0), reason="SQLite antigo pode não reportar SHORT_READ no overflow")
def test_truncated_overflow_page_stops_waiting_and_offers_recovery(db, monkeypatch, capsys):
    db.write_bytes(db.read_bytes()[:-512])
    before = _files(db)
    with closing(sqlite3.connect(db)) as raw:
        quick = raw.execute("PRAGMA quick_check").fetchone()
        with pytest.raises(sqlite3.DatabaseError) as failed:
            raw.execute("SELECT inventory_json FROM inventory_reads").fetchall()

    assert failed.value.sqlite_errorname == "SQLITE_IOERR_SHORT_READ" and quick == ("ok",)

    waits = _quick_retries(monkeypatch, limit=7)
    code, lines = _run_engine_main(db.parent, db, monkeypatch, capsys)
    assert code == 76 and waits == [1] * 7
    problem, = [line for line in lines if line["type"] == "db_problem"]
    assert problem["kind"] == "corrupt"
    assert _content(_files(db)) == _content(before)
    damaged = db.read_bytes()
    result = db_recovery.restore(db, problem["latest_backup"]["name"])
    assert result["previous_state"] == "corrupt"
    assert (db_backup.folder_for(db) / result["saved"]).read_bytes() == damaged
    assert db_recovery.diagnose(db)["state"] == "ok"


@pytest.mark.parametrize("interruption", [None, "SQLITE_IOERR_SHORT_READ", "SQLITE_BUSY", "SQLITE_IOERR_WRITE"])
def test_bad_sector_offers_recovery_after_consecutive_failures(db, monkeypatch, capsys, interruption):
    read = "SQLITE_IOERR_READ"
    first_errors = [read] * 7 + [interruption] if interruption else []
    errors = iter(first_errors + [read] * 8)
    connect = sqlite3.connect
    database_uri = db.resolve().as_uri() + "?mode=ro"
    checking = False
    check = db_recovery.check_before_write

    def check_startup(path):
        nonlocal checking
        checking = True
        try:
            check(path)
        finally:
            checking = False

    def damaged(path, *args, **kwargs):
        if path == database_uri:
            error = sqlite3.OperationalError("disk I/O error")
            error.sqlite_errorname = next(errors) if checking else read
            raise error
        return connect(path, *args, **kwargs)

    monkeypatch.setattr(db_recovery, "check_before_write", check_startup)
    monkeypatch.setattr(sqlite3, "connect", damaged)
    before = _files(db)
    expected_waits = len(first_errors) + 7
    waits = _quick_retries(monkeypatch, limit=expected_waits)
    code, lines = _run_engine_main(db.parent, db, monkeypatch, capsys)
    assert code == 76 and len(waits) == expected_waits
    assert [line["kind"] for line in lines if line["type"] == "db_problem"] == ["corrupt"]
    assert _files(db) == before
    aside = db_recovery.start_fresh(db)
    assert (db_backup.folder_for(db) / aside["saved"]).read_bytes() == before[db.name]


def test_readable_probe_keeps_waiting_until_the_database_opens(db, monkeypatch, capsys):
    connect = sqlite3.connect
    failures = iter(range(8))

    def briefly_unreadable(path, *args, **kwargs):
        if path == db and next(failures, None) is not None:
            error = sqlite3.OperationalError("disk I/O error")
            error.sqlite_errorname = "SQLITE_IOERR_READ"
            raise error
        return connect(path, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", briefly_unreadable)
    monkeypatch.setattr(engine, "WindowsInventory", nullcontext)
    monkeypatch.setattr(engine.Engine, "run", lambda self, desktop: self.publish(force=True))
    waits = _quick_retries(monkeypatch, limit=8)
    code, lines = _main(db, monkeypatch, capsys)
    assert code == 0 and len(waits) == 8
    assert any(line["type"] == "state" for line in lines)
    assert _told(lines) and not any(line["type"] == "db_problem" for line in lines)


def test_exclusive_lock_taken_between_the_map_and_its_reads_is_a_wait(db, monkeypatch, capsys):
    before, holder = _files(db), sqlite3.connect(db, isolation_level=None)
    hits = _at_the_reads(monkeypatch, lambda: holder.execute("BEGIN EXCLUSIVE"))
    try:
        assert _waits(_main(db, monkeypatch, capsys)) and hits
    finally:
        holder.close()
    assert _content(_files(db)) == _content(before)


@pytest.mark.parametrize("where", ["header", "maps"])
def test_really_corrupted_db_still_offers_the_way_out(db, monkeypatch, capsys, where):
    if where == "header":
        _corrupt(db)
    else:  # only the map page: the file opens and reading maps fails
        _damage(db, "runs")
    code, lines = _main(db, monkeypatch, capsys)
    assert code == db_recovery.DB_PROBLEM_EXIT
    assert [line["kind"] for line in lines if line["type"] == "db_problem"] == ["corrupt"]


@pytest.mark.parametrize("damaged", [True, False])
@pytest.mark.parametrize("how", ["attribute", "header"])
def test_read_only_db_waits_only_if_it_is_sound(db, monkeypatch, capsys, how, damaged):
    """Read-only access still lets the diagnostic read. A corrupt database gets a recovery path and a healthy one waits."""
    if how == "attribute" and getattr(os, "geteuid", lambda: 1)() == 0:
        pytest.skip("o root grava mesmo sem permissão")
    if damaged:
        _damage(db, "inventory_reads")
    mode = db.stat().st_mode
    if how == "attribute":
        db.chmod(stat.S_IREAD)
    else:  # write version newer than SQLite's: it can only read
        with open(db, "r+b") as stream:
            stream.seek(18)
            stream.write(b"\x03")
    before = _files(db)
    try:
        code, lines = _main(db, monkeypatch, capsys)
    finally:
        db.chmod(mode)
    kinds = [line["kind"] for line in lines if line["type"] == "db_problem"]
    assert (code, kinds) == ((76, ["corrupt"]) if damaged else (0, []))
    assert _told(lines) is not damaged
    assert _files(db) == before


# Actual error vs. what the diagnostic sees: which gets the wait code. None: propagate the error (engine crash).
HELD = ["SQLITE_BUSY", "SQLITE_BUSY_SNAPSHOT", "SQLITE_LOCKED", "SQLITE_CANTOPEN", "SQLITE_IOERR", "SQLITE_IOERR_READ",
        "SQLITE_IOERR_WRITE", "SQLITE_PROTOCOL"]
READ_ONLY = ["SQLITE_READONLY", "SQLITE_READONLY_DBMOVED", "SQLITE_PERM"]
OTHER = ["SQLITE_CORRUPT", "SQLITE_NOTADB", "SQLITE_ERROR", "SQLITE_FULL", None]
EXPECTED = [*((name, (77, 77, 77)) for name in HELD), *((name, (77, 77, 76)) for name in READ_ONLY),
            *((name, (None, None, 76)) for name in OTHER)]


@pytest.mark.parametrize("name, codes", EXPECTED)
@pytest.mark.parametrize("moment", ["opening", "running"])
def test_each_error_leaves_with_its_code(db, monkeypatch, capsys, name, codes, moment):
    def fail(*_args, **_kw):
        error = sqlite3.OperationalError("erro de teste")
        if name:
            error.sqlite_errorname = name
        raise error

    class Desk:
        __enter__ = __exit__ = lambda *_args: None

    monkeypatch.setattr(engine, "WindowsInventory", Desk)
    monkeypatch.setattr(engine.Engine, "run" if moment == "running" else "__init__", fail)
    for state, code in (*zip(("ok", "unknown", "corrupt"), codes), ("newer", codes[2])):
        monkeypatch.setattr(db_recovery, "diagnose", lambda _db, found=state: {"state": found, "schema": 5})
        if code is None:
            with pytest.raises(sqlite3.OperationalError):
                _main(db, monkeypatch, capsys)
            continue
        result, lines = _main(db, monkeypatch, capsys)
        kinds = [line["kind"] for line in lines if line["type"] == "db_problem"]
        waits = moment == "opening" and code == db_busy.DB_BUSY_EXIT  # during startup, the engine waits
        assert (state, result, kinds) == (state, 0 if waits else code, [state] if code == 76 else [])
        assert _told(lines) is waits
