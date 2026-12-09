"""Database that will not open (F6): the engine exits without looping and says what to do. Recovery commands restore
the backup or start a new database, without ever deleting the old one."""

from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace

import pytest

from truediv import db_backup, db_recovery, engine, engine_lock
from truediv.db_schema import SCHEMA_VERSION, NewerSchemaError
from truediv.store import RunStore

NOW = datetime(2026, 11, 28, 10, 0, 0)


def _good_db_with_backup(tmp_path: Path) -> tuple[Path, Path]:
    """Database with one session and a daily backup of it in backups/."""
    db = tmp_path / "data" / "truediv.db"
    store = RunStore(db)
    store.set_setting("marca", "da-copia")
    copy = db_backup.backup(store.db, db_backup.folder_for(db), "daily", NOW)
    store.close()
    return db, copy


def _corrupt(db: Path) -> bytes:
    """Really corrupt it: replace the SQLite header with garbage (the file remains the same size)."""
    raw = bytearray(db.read_bytes())
    raw[:100] = b"\xde\xad\xbe\xef" * 25
    db.write_bytes(bytes(raw))
    return bytes(raw)


def _newer(db: Path) -> None:
    """Database from a newer app: schema SCHEMA_VERSION + 1 (a v6 database in v5 code)."""
    con = sqlite3.connect(db)
    con.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    con.commit()
    con.close()


def _setting(db: Path, key: str):
    store = RunStore(db)
    try:
        return store.setting(key)
    finally:
        store.close()


def test_corrupted_db_really_fails_to_open_and_is_diagnosed(tmp_path):
    db, _ = _good_db_with_backup(tmp_path)
    _corrupt(db)
    with pytest.raises(sqlite3.DatabaseError):
        RunStore(db)
    assert db_recovery.diagnose(db)["state"] == "corrupt"


@pytest.mark.parametrize("damage", [_corrupt, _newer])
def test_recovery_advice_sends_an_iso_backup_date_with_timezone(tmp_path, damage):
    db, _ = _good_db_with_backup(tmp_path)
    damage(db)

    advice = db_recovery.problem(db, frozen=True)
    assert advice["params"]["at"] == NOW.astimezone().isoformat()
    assert f"cópia de {NOW:%d/%m %H:%M}" in advice["message"]


def test_newer_db_is_diagnosed_and_the_message_says_to_install_the_newer_app(tmp_path, monkeypatch):
    db, copy = _good_db_with_backup(tmp_path)
    _newer(db)
    with pytest.raises(NewerSchemaError):
        RunStore(db)
    exe = tmp_path / "Program Files" / "TrueDiv's Tools" / "truediv-engine.exe"
    monkeypatch.setattr(sys, "executable", str(exe))
    found = db_recovery.problem(db, frozen=True)
    assert found["kind"] == "newer" and "Instale a versão mais nova" in found["message"]
    quoted_ps = str(exe).replace("'", "''")
    for key, command in (("restore_command", "restore"), ("new_command", "new-db")):
        assert found["params"][key].splitlines() == [
            "cmd.exe", f'"{exe}" {command} --db "{db}"',
            "PowerShell", f"& '{quoted_ps}' {command} --db '{db}'",
        ]
    assert found["latest_backup"]["name"] == copy.name


def test_problem_is_none_for_a_healthy_db(tmp_path):
    db, _ = _good_db_with_backup(tmp_path)
    assert db_recovery.problem(db) is None


@pytest.mark.parametrize("notice", ["unable to get the page", "error code=266"])
def test_transient_page_read_error_is_unknown_without_lock_verification(tmp_path, monkeypatch, notice):
    db, _ = _good_db_with_backup(tmp_path)
    readonly = db_recovery._readonly

    with closing(readonly(db)) as connection:
        connection.execute("CREATE TEMP TABLE diagnostic (text)")
        connection.executemany("INSERT INTO diagnostic VALUES (?)", [
            ("*** in database main ***\nTree 10 page 50 cell 0: invalid page number 80",),
            (f"Tree 10 page 50: {notice}",),
        ])

        def execute(sql):
            if sql == "PRAGMA quick_check":
                return connection.execute("SELECT text FROM diagnostic ORDER BY rowid")
            return connection.execute(sql)

        monkeypatch.setattr(db_recovery, "_readonly", lambda path: SimpleNamespace(execute=execute, close=lambda: None))
        found = db_recovery.diagnose(db)
        assert found["state"] == "unknown" and found["code"] == "engine.recovery.busy"
        assert db_recovery.problem(db) is None


def _run_engine_main(tmp_path, db, monkeypatch, capsys) -> tuple[int, list[dict]]:
    monkeypatch.setenv("TRUEDIV_PRICE_FEED_URL", "off")
    monkeypatch.setattr(engine.EngineLock, "acquire", lambda self: True)
    monkeypatch.setattr(engine.EngineLock, "release", lambda self: None)
    monkeypatch.setattr(sys, "argv", ["engine", str(tmp_path / "Client.txt"), "--json", "--db", str(db),
                                      "--cache", str(tmp_path / "cache"), "--out", str(tmp_path / "live")])
    code = engine.main()
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    return code, lines


@pytest.mark.parametrize("damage", ["corrupt", "newer"])
def test_engine_exits_without_a_loop_and_tells_the_player_what_to_do(tmp_path, monkeypatch, capsys, damage):
    db, _ = _good_db_with_backup(tmp_path)
    _corrupt(db) if damage == "corrupt" else _newer(db)
    code, lines = _run_engine_main(tmp_path, db, monkeypatch, capsys)
    assert code == db_recovery.DB_PROBLEM_EXIT  # Electron does not restart for this code
    problem = next(line for line in lines if line["type"] == "db_problem")
    assert problem["kind"] == damage and "restore" in problem["message"]


def test_startup_diagnosis_preserves_a_database_with_damaged_data_pages(tmp_path, monkeypatch, capsys):
    db, _ = _good_db_with_backup(tmp_path)
    with closing(sqlite3.connect(db)) as conn:
        root = conn.execute("SELECT rootpage FROM sqlite_master WHERE name = 'runs'").fetchone()[0]
        page_size = conn.execute("PRAGMA page_size").fetchone()[0]
    raw = bytearray(db.read_bytes())
    start = (root - 1) * page_size
    raw[start:start + page_size] = bytes(page_size)
    db.write_bytes(raw)
    code, _ = _run_engine_main(tmp_path, db, monkeypatch, capsys)
    assert code == db_recovery.DB_PROBLEM_EXIT
    assert db.read_bytes() == raw


def test_restore_puts_the_latest_copy_back_and_keeps_the_corrupted_db(tmp_path):
    db, copy = _good_db_with_backup(tmp_path)
    broken = _corrupt(db)
    result = db_recovery.restore(db, now=NOW)
    assert result["restored"] == copy.name and result["previous_state"] == "corrupt"
    aside = db_backup.folder_for(db) / result["saved"]
    assert aside.read_bytes() == broken  # the corrupt database was preserved byte for byte
    assert "set_aside-corrupt" in aside.name
    assert _setting(db, "marca") == "da-copia"
    db_backup.rotate(db_backup.folder_for(db), NOW)  # backup rotation never deletes the database set aside
    assert aside.exists()


def test_restore_of_a_newer_db_keeps_it_aside_and_opens_the_copy(tmp_path):
    db, copy = _good_db_with_backup(tmp_path)
    _newer(db)
    result = db_recovery.restore(db, now=NOW)
    assert result["previous_state"] == "newer"
    assert db_backup.schema_version(db_backup.folder_for(db) / result["saved"]) == SCHEMA_VERSION + 1
    assert _setting(db, "marca") == "da-copia"


def test_restore_skips_copies_that_do_not_open_or_are_newer(tmp_path):
    db, good = _good_db_with_backup(tmp_path)
    folder = db_backup.folder_for(db)
    bad = folder / "truediv-20261128-110000-daily.db"
    bad.write_bytes(b"lixo" * 100)
    newer = folder / "truediv-20261128-120000-pre_migration.db"
    newer.write_bytes(good.read_bytes())
    _newer(newer)
    assert [b.path.name for b in db_recovery.restorable(db)] == [good.name]
    _corrupt(db)
    assert db_recovery.restore(db, now=NOW)["restored"] == good.name


def test_restore_with_no_name_stops_after_the_first_verified_copy(tmp_path, monkeypatch):
    db, good = _good_db_with_backup(tmp_path)
    older = good.with_name("truediv-20261128-090000-daily.db")
    older.write_bytes(good.read_bytes())
    bad = good.with_name("truediv-20261128-110000-daily.db")
    bad.write_bytes(b"invalid synthetic backup")
    _corrupt(db)
    verified = []
    verify = db_recovery._verify

    def record(path):
        verified.append(path.name)
        verify(path)

    monkeypatch.setattr(db_recovery, "_verify", record)
    assert db_recovery.restore(db, now=NOW)["restored"] == good.name
    assert verified == [bad.name, good.name]


def test_restore_of_a_healthy_db_uses_the_usual_pre_restore_copy(tmp_path):
    db, copy = _good_db_with_backup(tmp_path)
    result = db_recovery.restore(db, copy.name, now=datetime(2026, 11, 28, 11, 0, 0))
    assert result["previous_state"] == "ok" and "pre_restore" in result["saved"]


@pytest.mark.parametrize("action", ["restore", "new"])
def test_dashboard_recovery_refuses_a_now_healthy_database(tmp_path, monkeypatch, capsys, action):
    db, copy = _good_db_with_backup(tmp_path)
    before = db.read_bytes(), copy.read_bytes()
    monkeypatch.setattr(engine_lock, "hold", lambda: SimpleNamespace(release=lambda: None))
    assert db_recovery.main(["--db", str(db), action, "--require-problem"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] is False and result["code"] == "engine.recovery.healthy"
    assert (db.read_bytes(), copy.read_bytes()) == before
    assert list(copy.parent.iterdir()) == [copy]


def test_restore_without_any_usable_copy_changes_nothing(tmp_path):
    db = tmp_path / "data" / "truediv.db"
    RunStore(db).close()
    broken = _corrupt(db)
    with pytest.raises(db_backup.BackupError):
        db_recovery.restore(db, now=NOW)
    assert db.read_bytes() == broken


def test_new_db_keeps_the_old_one_aside_and_the_engine_creates_a_fresh_one(tmp_path):
    db, _ = _good_db_with_backup(tmp_path)
    broken = _corrupt(db)
    wal = db.with_name(db.name + "-wal")
    wal.write_bytes(b"wal")
    result = db_recovery.start_fresh(db, now=NOW)
    aside = db_backup.folder_for(db) / result["saved"]
    assert aside.read_bytes() == broken and aside.with_name(aside.name + "-wal").read_bytes() == b"wal"
    assert not db.exists() and not wal.exists()
    assert _setting(db, "marca") is None  # new, empty database


def test_commands_refuse_while_the_engine_is_open_and_print_json(tmp_path, monkeypatch, capsys):
    db, _ = _good_db_with_backup(tmp_path)
    _corrupt(db)
    assert db_recovery.main(["--db", str(db), "status"]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["state"] == "corrupt" and len(status["backups"]) == 1
    monkeypatch.setattr(engine_lock, "hold", lambda: None)
    assert db_recovery.main(["--db", str(db), "restore"]) == 2
    assert json.loads(capsys.readouterr().out)["ok"] is False
    monkeypatch.setattr(engine_lock, "hold", lambda: SimpleNamespace(release=lambda: None))
    assert db_recovery.main(["--db", str(db), "restore"]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True
    assert db_recovery.diagnose(db)["state"] == "ok"


def _lock_exclusively(db: Path) -> sqlite3.Connection:
    """Another process (OneDrive, antivirus, or another engine) holding the database with BEGIN EXCLUSIVE."""
    holder = sqlite3.connect(db, timeout=0, isolation_level=None)
    holder.execute("BEGIN EXCLUSIVE")
    return holder


def test_locked_healthy_db_is_unknown_not_corrupt_and_nothing_is_moved(tmp_path):
    db, _ = _good_db_with_backup(tmp_path)
    before = db.read_bytes()
    holder = _lock_exclusively(db)
    try:
        found = db_recovery.diagnose(db)
        assert found["state"] == "unknown" and found["error"] == "SQLITE_BUSY"
        assert db_recovery.problem(db) is None  # no db_problem: the engine follows its normal path and restarts
        with pytest.raises(db_backup.BackupError, match="ocupado"):
            db_recovery.restore(db, now=NOW)
        with pytest.raises(db_backup.BackupError, match="ocupado"):
            db_recovery.start_fresh(db, now=NOW)
    finally:
        holder.rollback()
        holder.close()
    assert db.read_bytes() == before
    assert not list(db_backup.folder_for(db).glob("*set_aside*"))
    assert db_recovery.diagnose(db)["state"] == "ok"


def test_engine_with_a_locked_db_waits_and_never_calls_it_a_db_problem(tmp_path, monkeypatch, capsys):
    """Previously the engine exited with an error and Electron gave up after the fifth try, telling the user to reinstall.
    It now waits. Here stdin is already closed, so it exits cleanly while waiting (test_engine_start.py covers the full wait)."""
    db, _ = _good_db_with_backup(tmp_path)
    holder = _lock_exclusively(db)
    try:
        code, lines = _run_engine_main(tmp_path, db, monkeypatch, capsys)
    finally:
        holder.rollback()
        holder.close()
    assert code == 0 and [line["kind"] for line in lines if line["type"] == "db_wait"] == ["busy"]
    assert not any(line["type"] == "db_problem" for line in lines)


def _with_side_files(db: Path) -> dict[Path, bytes]:
    sides = {db.with_name(db.name + "-wal"): b"wal", db.with_name(db.name + "-shm"): b"shm"}
    for path, data in sides.items():
        path.write_bytes(data)
    return sides


def test_set_aside_that_fails_midway_puts_everything_back(tmp_path, monkeypatch):
    db, _ = _good_db_with_backup(tmp_path)
    broken = _corrupt(db)
    sides = _with_side_files(db)
    real_replace = db_recovery.os.replace

    def fail_on_the_db(source, target):
        if Path(source) == db:
            raise PermissionError("arquivo em uso")
        return real_replace(source, target)

    monkeypatch.setattr(db_recovery.os, "replace", fail_on_the_db)
    with pytest.raises(PermissionError):
        db_recovery.set_aside(db, "corrupt", NOW)
    assert db.read_bytes() == broken
    assert all(path.read_bytes() == data for path, data in sides.items())  # the sidecar files were restored
    assert not list(db_backup.folder_for(db).glob("*set_aside*"))


def test_failed_restore_returns_the_db_and_its_side_files(tmp_path, monkeypatch):
    db, _ = _good_db_with_backup(tmp_path)
    broken = _corrupt(db)
    sides = _with_side_files(db)

    def copy_fails(chosen, target):
        raise db_backup.BackupError("disco cheio")

    monkeypatch.setattr(db_recovery, "_copy_into", copy_fails)
    with pytest.raises(db_backup.BackupError):
        db_recovery.restore(db, now=NOW)
    assert db.read_bytes() == broken
    # The -wal is restored unchanged. SQLite rewrites the -shm (shared-memory index) on opening, so just restore it.
    assert db.with_name(db.name + "-wal").read_bytes() == b"wal"
    assert all(path.exists() for path in sides)
    assert not list(db_backup.folder_for(db).glob("*set_aside*"))
