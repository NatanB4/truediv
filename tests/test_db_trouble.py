"""Cada problema do banco ou do disco tem o nome dele: travado, cheio, sem acesso e corrompido são coisas diferentes."""

import sqlite3

import pytest

from truediv import db_backup
from truediv.db_trouble import Trouble, classify, disk_full
from truediv.engine_guard import COMMAND_BUSY, DB_BUSY, DB_CORRUPT, DB_UNAVAILABLE, DISK_FULL, GENERIC, Guard


def test_each_problem_of_the_database_has_its_own_message_and_not_opening_is_not_corrupt(tmp_path):
    notices = []
    guard = Guard(lambda text: None, notices.append)
    for text in ("database is locked", "database or disk is full", "database disk image is malformed",
                 "unable to open database file", "no such table: x"):
        guard.report("gravação no banco", sqlite3.OperationalError(text), every=True)
    assert notices == [DB_BUSY, DISK_FULL, DB_CORRUPT, DB_UNAVAILABLE, GENERIC]
    guard.report("comando x", sqlite3.OperationalError("database is locked"), "falhou", every=True, command=True)
    guard.report("comando x", sqlite3.OperationalError("unable to open database file"), "falhou", every=True, command=True)
    assert notices[-2:] == [COMMAND_BUSY, "falhou"]


def test_ordinary_saves_do_not_reopen_a_warning_already_given(tmp_path):
    from test_late_read import open_engine

    engine = open_engine(tmp_path)
    sent = []
    engine.emit = sent.append
    for _ in range(5):
        engine._engine_guard.tell(DISK_FULL)
        engine._persist()
    assert [m["message"] for m in sent if m["type"] == "error"] == [DISK_FULL]
    engine.store.close()


@pytest.mark.parametrize(("error", "kind"), [
    (OSError(28, "No space left on device"), Trouble.FULL), (OSError(13, "Permission denied"), Trouble.OTHER),
    (ValueError("x"), Trouble.OTHER), (sqlite3.DatabaseError("file is not a database"), Trouble.CORRUPT)])
def test_errors_are_sorted_by_what_they_mean(error, kind):
    assert classify(error) is kind


def test_disk_full_is_seen_through_the_error_that_wraps_it():
    try:
        try:
            raise OSError(28, "No space left on device")
        except OSError as error:
            raise db_backup.BackupError("cópia não feita") from error
    except db_backup.BackupError as error:
        assert disk_full(error)
    assert not disk_full(db_backup.BackupError("cópia não feita"))
    handle_full = OSError(22, "Invalid argument")
    handle_full.winerror = 39  # ERROR_HANDLE_DISK_FULL: o Python não o traduz para ENOSPC
    assert disk_full(handle_full)


def test_real_sqlite_errors_are_sorted_by_their_code(tmp_path):
    """Os erros de verdade, não só os textos: travado, cheio, corrompido, sem arquivo e só leitura."""
    path = tmp_path / "x.db"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE t (a)")
    db.commit()

    def kind_of(action):
        with pytest.raises(sqlite3.Error) as caught:
            action()
        return classify(caught.value)

    holder = sqlite3.connect(path, isolation_level=None)
    holder.execute("BEGIN EXCLUSIVE")
    db.execute("PRAGMA busy_timeout = 0")
    assert kind_of(lambda: db.execute("SELECT * FROM t").fetchall()) is Trouble.BUSY
    holder.rollback()
    holder.close()
    db.execute(f"PRAGMA max_page_count = {db.execute('PRAGMA page_count').fetchone()[0]}")
    assert kind_of(lambda: db.execute("INSERT INTO t VALUES (zeroblob(100000))")) is Trouble.FULL
    db.close()
    readonly = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    assert kind_of(lambda: readonly.execute("INSERT INTO t VALUES (1)")) is Trouble.UNAVAILABLE
    readonly.close()
    assert kind_of(lambda: sqlite3.connect(tmp_path).execute("SELECT 1")) is Trouble.UNAVAILABLE
    raw = bytearray(path.read_bytes())
    raw[:16] = b"lixo lixo lixo!!"
    path.write_bytes(bytes(raw))
    broken = sqlite3.connect(path)
    assert kind_of(lambda: broken.execute("SELECT * FROM t").fetchall()) is Trouble.CORRUPT
    broken.close()
