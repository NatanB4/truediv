import sqlite3

import pytest

from test_db_recovery import _good_db_with_backup, _run_engine_main, _setting
from truediv import db_recovery, engine, engine_lock


@pytest.mark.parametrize("empty", [False, True])
def test_startup_leaves_missing_or_zero_byte_database_alone_until_recovery(tmp_path, monkeypatch, capsys, empty):
    db, copy = _good_db_with_backup(tmp_path)
    db.unlink()
    if empty:
        db.touch()
    backup_bytes = copy.read_bytes()
    monkeypatch.setattr(engine.engine_start, "open_store", lambda *a, **kw: pytest.fail("opened before recovery choice"))
    code, lines = _run_engine_main(tmp_path, db, monkeypatch, capsys)
    assert code == db_recovery.DB_PROBLEM_EXIT
    problem = next(line for line in lines if line["type"] == "db_problem")
    assert problem["kind"] == ("empty" if empty else "missing")
    assert problem["backups"][0]["name"] == copy.name
    assert db.exists() == empty
    if empty:
        assert db.read_bytes() == b""
    assert copy.read_bytes() == backup_bytes
    result = db_recovery.restore(db)
    assert _setting(db, "marca") == "da-copia"
    if empty:
        assert (copy.parent / result["saved"]).read_bytes() == b""


def test_new_db_completes_the_choice_and_does_not_show_recovery_again(tmp_path, monkeypatch, capsys):
    db, copy = _good_db_with_backup(tmp_path)
    db.write_bytes(b"")
    monkeypatch.setattr(engine_lock, "hold", lambda: engine_lock.EngineLock())
    assert db_recovery.main(["--db", str(db), "new"]) == 0
    assert db_recovery.missing_problem(db) is None
    assert _setting(db, "marca") is None
    assert _setting(copy, "marca") == "da-copia"
    assert [p.read_bytes() for p in copy.parent.glob("*-set_aside-empty.db")] == [b""]


def test_database_removed_during_a_startup_retry_offers_recovery(tmp_path, monkeypatch, capsys):
    db, copy = _good_db_with_backup(tmp_path)
    backup = copy.read_bytes()

    def disappears(*args):
        assert db.exists(), "a retry must recheck for a missing database before opening it"
        db.unlink()
        error = sqlite3.OperationalError("database is locked")
        error.sqlite_errorname = "SQLITE_BUSY"
        raise error

    monkeypatch.setattr(engine.engine_start, "open_store", disappears)
    monkeypatch.setattr(engine.engine_start, "WAIT_SECONDS", 0)
    code, lines = _run_engine_main(tmp_path, db, monkeypatch, capsys)
    assert code == db_recovery.DB_PROBLEM_EXIT
    assert any(line["type"] == "db_problem" and line["kind"] == "missing" for line in lines)
    assert not db.exists() and copy.read_bytes() == backup
