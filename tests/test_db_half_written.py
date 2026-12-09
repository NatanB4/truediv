"""Recovery with a partial write next to the database (`-journal` or `-wal`). Setting it aside moves a single file.

Two files would have to move one at a time, and a crash between moves separated the database from the data it still
needed. None of the player's files could be read afterward. Simulate a crash on each file operation in turn.
"""

import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys

import pytest

from test_db_set_aside import NOW, QUIET, db, files, got, killed_while_writing, put, whole  # noqa: F401
from truediv import db_backup, db_recovery
from truediv.db_recovery import diagnose, restorable, restore, start_fresh
from truediv.db_schema import SCHEMA_VERSION


def killed_in_wal(path: Path) -> None:
    """The process dies with committed data only in `-wal`."""
    code = f"""
import os, sqlite3
db = sqlite3.connect({str(path)!r}, isolation_level=None)
db.execute("PRAGMA journal_mode = WAL")
db.execute("PRAGMA wal_autocheckpoint = 0")
db.execute("UPDATE settings SET value = 'do wal' WHERE key = 'marca'")
os._exit(9)
"""
    assert subprocess.run([sys.executable, "-c", code], creationflags=QUIET, timeout=60).returncode == 9
    assert path.with_name(path.name + "-wal").stat().st_size > 0


def newer(path: Path) -> None:
    con = sqlite3.connect(path)
    con.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    con.commit()
    con.close()


CUT = {"journal": (killed_while_writing, "de agora"), "wal": (killed_in_wal, "do wal")}


def mark(path: Path) -> str:
    """Read the marker value in a copy, with whatever is beside the file, as SQLite would see it on opening."""
    spot = path.parent / "olhar"
    shutil.rmtree(spot, ignore_errors=True)
    spot.mkdir()
    for suffix in ("", "-journal", "-wal"):
        side = path.with_name(path.name + suffix)
        if side.exists():
            shutil.copy2(side, spot / ("x.db" + suffix))
    con = sqlite3.connect(spot / "x.db")
    try:
        if con.execute("SELECT COUNT(*) FROM settings WHERE value LIKE '%metade!%'").fetchone()[0]:
            return "gravação pela metade"
        return con.execute("SELECT value FROM settings WHERE key = 'marca'").fetchone()[0]
    except sqlite3.Error as error:
        return f"ilegível: {error}"
    finally:
        con.close()
        shutil.rmtree(spot, ignore_errors=True)


def everything(path: Path) -> list[str]:
    return [mark(found) for found in (*path.parent.glob("truediv.db"), *db_backup.folder_for(path).glob("*set_aside*.db"))]


class Power(BaseException):
    """The crash: nothing that would follow runs, including rollback."""


@pytest.mark.parametrize("kind", CUT)
def test_new_database_moves_one_complete_file(db, kind):  # noqa: F811
    cut, value = CUT[kind]
    cut(db)
    result = start_fresh(db, NOW)
    saved = db_backup.folder_for(db) / result["saved"]
    assert result["previous_state"] == "ok" and not db.exists()
    assert {p.name for p in (*db.parent.glob("truediv.db*"), *saved.parent.glob(saved.name + "*"))} == {saved.name}
    assert mark(saved) == value and (kind != "journal" or whole(saved))
    put(db, "marca", "do banco novo")
    assert restore(db, now=NOW)["restored"] == saved.name and got(db, "marca") == value


@pytest.mark.parametrize("command", ["new", "newer_new", "newer_restore"])
@pytest.mark.parametrize("kind", CUT)
def test_power_loss_at_any_file_operation_leaves_the_database_readable(db, monkeypatch, tmp_path, kind, command):  # noqa: F811
    cut, value = CUT[kind]
    if command != "new":
        newer(db)
    cut(db)
    kept = tmp_path / "original"
    shutil.copytree(db.parent, kept)
    for step in range(1, 30):
        shutil.rmtree(db.parent)
        shutil.copytree(kept, db.parent)
        left = [step]
        with monkeypatch.context() as context:
            for owner, name in ((os, "replace"), (Path, "unlink")):
                real = getattr(owner, name)

                def op(*args, real=real, **kwargs):
                    left[0] -= 1
                    if left[0] == 0:
                        raise Power
                    return real(*args, **kwargs)

                context.setattr(owner, name, op)
            try:
                restore(db, now=NOW) if command == "newer_restore" else start_fresh(db, NOW)
                break  # no more operations: finished
            except Power:
                pass
        assert value in everything(db), (step, everything(db))
    assert step > 1 and value in everything(db)


@pytest.mark.parametrize("kind", CUT)
@pytest.mark.parametrize("trouble", ["locked", "readonly"])
def test_write_that_cannot_be_completed_is_refused_and_nothing_moves(db, monkeypatch, kind, trouble):  # noqa: F811
    CUT[kind][0](db)
    monkeypatch.setattr(db_recovery, "_known_state", lambda path, *, require_problem=False: "ok")
    before, real = files(db.parent), sqlite3.connect
    text = {"locked": "database is locked", "readonly": "attempt to write a readonly database"}[trouble]

    class Stuck(sqlite3.Connection):
        def execute(self, sql, *args):
            raise sqlite3.OperationalError(text)

    monkeypatch.setattr(sqlite3, "connect", lambda *args, **kwargs: real(":memory:", factory=Stuck))
    with pytest.raises(db_backup.BackupError, match="nada foi trocado"):
        start_fresh(db, NOW)
    monkeypatch.undo()
    assert files(db.parent) == before


def test_write_that_stays_half_written_is_refused_and_nothing_moves(db, monkeypatch):  # noqa: F811
    killed_while_writing(db)
    before = files(db.parent)
    real = sqlite3.connect
    monkeypatch.setattr(db_recovery, "_known_state", lambda path, *, require_problem=False: "ok")
    monkeypatch.setattr(sqlite3, "connect", lambda *args, **kwargs: real(":memory:"))  # "opened", but completed nothing
    with pytest.raises(db_backup.BackupError, match="nada foi trocado"):
        start_fresh(db, NOW)
    monkeypatch.undo()
    assert files(db.parent) == before


def test_whole_database_is_not_opened_to_be_set_aside(db, monkeypatch):  # noqa: F811
    monkeypatch.setattr(db_recovery, "_known_state", lambda path, *, require_problem=False: "ok")
    content = db.read_bytes()
    monkeypatch.setattr(sqlite3, "connect", lambda *args, **kwargs: pytest.fail("não precisa abrir"))
    saved = start_fresh(db, NOW)["saved"]
    monkeypatch.undo()
    assert (db_backup.folder_for(db) / saved).read_bytes() == content


# Backup set aside by an earlier version, with `-wal` or `-journal` alongside it
@pytest.mark.parametrize("kind", CUT)
def test_copy_with_a_half_written_file_beside_it_is_read_with_it(db, kind):  # noqa: F811
    cut, value = CUT[kind]
    cut(db)
    aside = db_backup.folder_for(db) / f"truediv-{NOW:%Y%m%d-%H%M%S}-set_aside-manual.db"
    for suffix in ("-wal", "-shm", "-journal", ""):
        side = db.with_name(db.name + suffix)
        if side.exists():
            os.replace(side, aside.with_name(aside.name + suffix))
    before = files(aside.parent)
    assert [item.path.name for item in restorable(db)][0] == aside.name
    assert files(aside.parent) == before  # checking does not touch the original
    assert diagnose(db)["state"] == "missing"
    assert restore(db, aside.name, now=NOW)["restored"] == aside.name and got(db, "marca") == value
    assert files(aside.parent) == before
