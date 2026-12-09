"""Database recovery, recovery M1 and M2: the database set aside counts as a backup, a partial write is not "busy",
and nothing runs while the app is open."""

from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from types import SimpleNamespace

import pytest

from truediv import db_backup, db_recovery, engine_lock
from truediv.db_recovery import copies, diagnose, restorable, restore, start_fresh
from truediv.store import RunStore

NOW = datetime(2026, 11, 28, 10, 0, 0)
QUIET = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)


def put(db: Path, key: str, value: str) -> None:
    store = RunStore(db)
    store.set_setting(key, value)
    store.close()


def got(db: Path, key: str) -> str | None:
    store = RunStore(db)
    try:
        return store.setting(key)
    finally:
        store.close()


@pytest.fixture
def db(tmp_path):
    """Database with an earlier daily backup and something the database alone has."""
    path = tmp_path / "data" / "truediv.db"
    put(path, "marca", "da diária")
    store = RunStore(path)
    db_backup.backup(store.db, db_backup.folder_for(path), "daily", NOW - timedelta(hours=8))
    store.close()
    put(path, "marca", "de agora")
    store = RunStore(path)
    store.db.executemany("INSERT INTO settings VALUES (?, ?)", [(f"linha-{i}", "inteiro" * 60) for i in range(1500)])
    store.db.commit()
    store.close()
    return path


def whole(db: Path) -> bool:
    """No row retains anything from the interrupted write."""
    con = sqlite3.connect(db)
    try:
        cut = con.execute("SELECT COUNT(*) FROM settings WHERE value LIKE '%metade!%' OR key LIKE 'meia-%'").fetchone()[0]
        kept = con.execute("SELECT COUNT(*) FROM settings WHERE key LIKE 'linha-%'").fetchone()[0]
        return (cut, kept, con.execute("PRAGMA integrity_check").fetchone()[0]) == (0, 1500, "ok")
    finally:
        con.close()


def killed_while_writing(db: Path) -> None:
    """The process dies during a large transaction, leaving the journal next to the database."""
    code = f"""
import os, sqlite3
db = sqlite3.connect({str(db)!r})
db.execute("PRAGMA cache_size = 1")
db.execute("BEGIN IMMEDIATE")
db.execute("UPDATE settings SET value = replace(value, 'inteiro', 'metade!')")
for i in range(2000):
    db.execute("INSERT INTO settings VALUES (?, ?)", (f"meia-{{i}}", "x" * 500))
os._exit(9)
"""
    assert subprocess.run([sys.executable, "-c", code], creationflags=QUIET, timeout=60).returncode == 9
    assert db.with_name(db.name + "-journal").stat().st_size > 0


def files(folder: Path) -> dict[str, bytes]:
    return {str(path.relative_to(folder)): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


# Recovery M1
def test_restore_without_a_name_brings_back_the_database_set_aside_by_mistake(db):
    aside = start_fresh(db, NOW)["saved"]
    put(db, "marca", "do banco novo")
    result = restore(db, now=NOW + timedelta(minutes=1))
    assert result["restored"] == aside  # before: restored the daily backup, and everything since it disappeared from view
    assert got(db, "marca") == "de agora"
    folder = db_backup.folder_for(db)
    assert (folder / aside).exists() and (folder / result["saved"]).exists()  # both the original set aside and the new one are still there


@pytest.mark.parametrize("asked", ["restore", "by_name"])
def test_database_set_aside_twice_in_the_same_second_is_still_listed(db, asked):
    first = start_fresh(db, NOW)["saved"]
    put(db, "marca", "segundo")
    second = start_fresh(db, NOW)["saved"]
    assert second == first.replace(".db", "-1.db")
    result = restore(db, first if asked == "by_name" else None, now=NOW + timedelta(minutes=1))
    assert result["restored"] == (first if asked == "by_name" else second)
    assert got(db, "marca") == ("de agora" if asked == "by_name" else "segundo")


def test_copies_are_ordered_by_date_whatever_their_kind(db):
    start_fresh(db, NOW - timedelta(days=1))
    put(db, "marca", "x")
    start_fresh(db, NOW + timedelta(days=1))
    put(db, "marca", "y")
    store = RunStore(db)
    db_backup.backup(store.db, db_backup.folder_for(db), "pre_restore", NOW)
    store.close()
    assert [item.kind for item in copies(db)] == ["set_aside", "pre_restore", "daily", "set_aside"]
    assert [item.at for item in copies(db)] == sorted((item.at for item in copies(db)), reverse=True)


@pytest.mark.parametrize("reason", ["corrupt", "newer"])
def test_database_set_aside_because_it_does_not_open_is_never_the_chosen_one(db, reason):
    if reason == "corrupt":
        raw = bytearray(db.read_bytes())
        raw[:100] = b"\xde\xad\xbe\xef" * 25
        db.write_bytes(bytes(raw))
    else:
        con = sqlite3.connect(db)
        con.execute("PRAGMA user_version = 99")
        con.commit()
        con.close()
    before = db.read_bytes()
    result = restore(db, now=NOW)
    aside = db_backup.folder_for(db) / result["saved"]
    assert aside.name in [item.path.name for item in copies(db)] and aside.name not in [i.path.name for i in restorable(db)]
    assert result["restored"].endswith("-daily.db") and aside.read_bytes() == before
    again = restore(db, now=NOW + timedelta(minutes=1))  # again: still chooses what opens
    assert again["restored"] != aside.name and diagnose(db)["state"] == "ok"
    db.unlink()  # no database: the requested backup that cannot open is rejected before touching anything
    kept = files(db.parent)
    with pytest.raises(db_backup.BackupError):
        restore(db, aside.name)
    assert files(db.parent) == kept


def test_status_lists_the_databases_that_were_set_aside(db, capsys):
    aside = start_fresh(db, NOW)["saved"]
    assert db_recovery.main(["--db", str(db), "status"]) == 0
    listed = json.loads(capsys.readouterr().out)["backups"]
    assert (listed[0]["name"], listed[0]["kind"], listed[0]["at"]) == (aside, "set_aside", NOW.isoformat())


def test_rotation_never_touches_what_was_set_aside(db):
    aside = db_backup.folder_for(db) / start_fresh(db, NOW - timedelta(days=400))["saved"]
    put(db, "marca", "x")
    for days in range(30):
        store = RunStore(db)
        db_backup.daily(store.db, db_backup.folder_for(db), NOW + timedelta(days=days))
        store.close()
    assert aside.exists() and got(aside, "marca") == "de agora"


# Crash in the middle of a write
def test_named_copy_that_does_not_open_is_refused_before_anything_moves(db, monkeypatch):
    bad = db_backup.folder_for(db) / "truediv-20261128-110000-daily.db"
    bad.write_bytes(b"lixo" * 100)
    db.write_bytes(b"isto nao e um banco " * 100)

    def moved(*args):
        raise AssertionError("o banco foi movido antes de a cópia ser conferida")

    monkeypatch.setattr(db_recovery, "set_aside", moved)
    with pytest.raises(db_backup.BackupError):
        restore(db, bad.name, NOW)


def test_database_cut_in_the_middle_of_a_write_is_not_busy_and_is_not_touched_by_the_check(db):
    killed_while_writing(db)
    before = files(db.parent)
    assert diagnose(db) == {"state": "ok", "schema": diagnose(db)["schema"]}  # previously: "busy or inaccessible"
    assert db_recovery.problem(db) is None
    assert files(db.parent) == before  # checking writes nothing and leaves no backup behind


def test_set_aside_and_restore_of_a_database_cut_in_the_middle_lose_nothing(db):
    killed_while_writing(db)
    aside = start_fresh(db, NOW)["saved"]
    folder = db_backup.folder_for(db)
    assert [p.name for p in folder.glob(f"{aside}*")] == [aside] and not db.exists()  # completed beforehand: a single file
    before = files(folder)
    result = restore(db, now=NOW + timedelta(minutes=1))
    assert result["restored"] == aside and got(db, "marca") == "de agora"
    assert whole(db)  # the unfinished write was rolled back, as SQLite does
    assert {name: files(folder).get(name) for name in before} == before


def test_restore_over_a_database_cut_in_the_middle_keeps_what_it_had(db):
    killed_while_writing(db)
    result = restore(db, next(i.path.name for i in copies(db) if i.kind == "daily"), NOW)
    assert result["previous_state"] == "ok" and got(db, "marca") == "da diária"
    assert got(db_backup.folder_for(db) / result["saved"], "marca") == "de agora"
    assert whole(db_backup.folder_for(db) / result["saved"])


def test_write_in_progress_by_another_program_is_busy_and_never_recovered_behind_its_back(db):
    holder = sqlite3.connect(db, isolation_level=None)
    holder.execute("PRAGMA cache_size = 1")
    holder.execute("BEGIN EXCLUSIVE")
    for index in range(500):
        holder.execute("INSERT INTO settings VALUES (?, ?)", (f"outro-{index}", "x" * 500))
    assert db.with_name(db.name + "-journal").exists()
    found = diagnose(db)
    assert found["state"] == "unknown" and found["error"] == "SQLITE_BUSY"
    with pytest.raises(db_backup.BackupError, match="ocupado"):
        restore(db, now=NOW)
    holder.commit()
    holder.close()
    assert got(db, "outro-499") is not None and len(copies(db)) == 1


def test_no_room_to_check_a_cut_database_is_not_corrupt(db, monkeypatch):
    killed_while_writing(db)
    before = files(db.parent)

    def full(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(db_recovery.shutil, "copy2", full)
    assert diagnose(db)["state"] == "unknown"
    with pytest.raises(db_backup.BackupError):
        restore(db, now=NOW)
    assert files(db.parent) == before


@pytest.mark.parametrize("cut", ["copy_database", "replace"])
def test_restore_that_fails_in_the_middle_puts_everything_back(db, monkeypatch, cut):
    raw = bytearray(db.read_bytes())
    raw[:100] = b"\xde\xad\xbe\xef" * 25
    db.write_bytes(bytes(raw))
    before = files(db.parent)
    real = os.replace

    def broken(*args, **kwargs):
        if cut == "replace" and Path(args[1]) != db:
            return real(*args)
        if cut == "replace" and not str(args[0]).endswith(".restoring"):
            return real(*args)
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(db_backup if cut == "copy_database" else db_recovery.os, cut, broken)
    with pytest.raises(db_backup.BackupError):
        restore(db, now=NOW)
    monkeypatch.undo()
    assert files(db.parent) == before


# App open
@pytest.mark.parametrize("command", [["restore"], ["new"]])
def test_recovery_refuses_with_the_engine_open_and_holds_its_lock_until_the_end(db, monkeypatch, capsys, command):
    before = files(db.parent)
    monkeypatch.setattr(engine_lock, "hold", lambda: None)
    assert db_recovery.main(["--db", str(db), *command]) == 2
    assert json.loads(capsys.readouterr().out) == {
        "type": f"db_{command[0]}", "ok": False,
        "code": "engine.recovery.engine_open", "params": {},
        "message": "Feche o TrueDiv antes (o motor está aberto)."
    }
    assert files(db.parent) == before
    events = []
    monkeypatch.setattr(engine_lock, "hold", lambda: events.append("hold") or SimpleNamespace(release=lambda: events.append("release")))
    for name in ("restore", "start_fresh"):
        real = getattr(db_recovery, name)
        monkeypatch.setattr(db_recovery, name, lambda *args, real=real, **kwargs: (events.append("work"), real(*args, **kwargs))[1])
    assert db_recovery.main(["--db", str(db), *command]) == 0
    assert events == ["hold", "work", "release"]


def test_lock_is_released_even_when_the_recovery_fails(db, monkeypatch, capsys):
    released = []
    monkeypatch.setattr(engine_lock, "hold", lambda: SimpleNamespace(release=lambda: released.append(1)))
    assert db_recovery.main(["--db", str(db), "restore", "nao-existe.db"]) == 1
    assert released == [1] and json.loads(capsys.readouterr().out)["ok"] is False


@pytest.mark.skipif(sys.platform != "win32", reason="mutex nomeado do Windows")
def test_hold_is_refused_while_another_engine_has_the_lock(monkeypatch):
    monkeypatch.setattr(engine_lock, "ENGINE_MUTEX", f"Local\\TrueDivHoldTest-{os.getpid()}")
    first = engine_lock.hold()
    assert first is not None and engine_lock.hold() is None
    first.release()
    second = engine_lock.hold()
    assert second is not None
    second.release()


def test_lock_that_cannot_be_made_counts_as_the_engine_open(monkeypatch, tmp_path):
    def broken(self):
        raise OSError("sem mutex")

    monkeypatch.setattr(engine_lock.EngineLock, "acquire", broken)
    assert engine_lock.hold() is None
    assert db_backup.main(["--db", str(tmp_path / "truediv.db"), "restore", "x.db", "--yes"]) == 2
