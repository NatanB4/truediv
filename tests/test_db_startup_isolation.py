"""Startup isolation with synthetic SQLite page damage."""

from contextlib import closing
from io import BytesIO
import json
import os
import sqlite3

import pytest

from test_db_recovery import _run_engine_main
from truediv import db_backup, db_read_damage, db_recovery, db_schema, engine, engine_start


def damaged_database(path, *, payload=True, freelist=False, orphan=False, schema=db_schema.SCHEMA_VERSION, repair=False):
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA page_size = 4096")
        db_schema.migrate(db, db_schema.MIGRATIONS[:schema])
        if repair:
            db.execute("ALTER TABLE runs DROP COLUMN estimated_counts")
        for seed in (7, 8, 9):
            started = f"2026-12-01T00:0{seed}:00"
            db.execute(
                "INSERT INTO runs (started_at, seed, area, entries, deaths, map_seconds, loot_divine, loot_json, "
                "missing_segments) VALUES (?, ?, 'MapPit', 1, 0, 60, 1.5, '{}', 0)", (started, seed))
            db.execute(
                "INSERT INTO inventory_reads (at, source, inventory_json, value_divine, run_started_at, run_seed, "
                "entry, loot_json) VALUES (?, 'volta', '{}', 1, ?, ?, 1, ?)",
                (started, started, seed, json.dumps({f"item-{n}": [1, 0.0] for n in range(1200)})))
        db.execute("CREATE TABLE junk(x)")
        db.executemany("INSERT INTO junk VALUES (zeroblob(3000))", [()] * 60)
        db.commit()
        db.execute("DROP TABLE junk")
        db.commit()
        runs_root = db.execute("SELECT rootpage FROM sqlite_master WHERE name = 'runs'").fetchone()[0]

    raw = bytearray(path.read_bytes())
    if payload:
        marker = b'"item-600"'
        at = raw.index(marker, raw.index(marker) + 1)
        offset = at // 4096 * 4096
        raw[offset:offset + 4] = b"\xff" * 4
    if freelist or orphan:
        trunk = (int.from_bytes(raw[32:36], "big") - 1) * 4096
        count = int.from_bytes(raw[trunk + 4:trunk + 8], "big")
        assert count > 0
        if freelist:
            start = trunk + 8
            raw[start:start + 4 * count] = runs_root.to_bytes(4, "big") * count
        else:
            # Drop one unrelated page from the freelist without leaving a count mismatch.
            raw[trunk + 4:trunk + 8] = (count - 1).to_bytes(4, "big")
            raw[36:40] = (int.from_bytes(raw[36:40], "big") - 1).to_bytes(4, "big")
    path.write_bytes(raw)
    return bytes(raw)


def test_payload_only_damage_allows_startup_and_keeps_runs(tmp_path):
    path = tmp_path / "truediv.db"
    damaged_database(path)
    store = engine_start.open_store(path)
    try:
        with store.db:
            store.db.execute(
                "INSERT INTO inventory_reads (at, source, inventory_json, value_divine, loot_json) "
                "VALUES ('synthetic', 'volta', '{}', 0, ?)",
                (json.dumps({f"new-{n}": [1, 0.0] for n in range(300)}),))
        assert store.db.execute("SELECT seed, area FROM runs ORDER BY seed").fetchall() == [
            (7, "MapPit"), (8, "MapPit"), (9, "MapPit")]
    finally:
        store.close()


@pytest.mark.parametrize("extra", ["capped", "unknown"])
def test_uncertain_global_quick_check_refuses_isolation(tmp_path, extra):
    path = tmp_path / "truediv.db"
    damaged_database(path)
    with closing(sqlite3.connect(path)) as db:
        root = db.execute("SELECT rootpage FROM sqlite_master WHERE name = 'inventory_reads'").fetchone()[0]
        tree_error = f"Tree {root} page {root} cell 0: invalid page number 4294967295"
        errors = [tree_error] * db_read_damage.CHECK_LIMIT if extra == "capped" else [tree_error, "unknown diagnostic"]
        results = ["\n".join(["*** in database main ***", *errors])]
        assert not db_read_damage.belongs_to_reads(db, BytesIO(), results)


@pytest.mark.parametrize(("payload", "freelist", "orphan"), [
    pytest.param(True, True, False, id="payload-plus-freelist"),
    pytest.param(False, True, False, id="freelist-only"),
    pytest.param(True, False, True, id="payload-plus-unrelated-orphan"),
])
def test_page_accounting_damage_refuses_startup_without_writing(tmp_path, payload, freelist, orphan):
    path = tmp_path / "truediv.db"
    before = damaged_database(path, payload=payload, freelist=freelist, orphan=orphan)
    with pytest.raises(sqlite3.DatabaseError) as refused:
        engine_start.open_store(path)
    assert refused.value.sqlite_errorname == "SQLITE_CORRUPT"
    assert path.read_bytes() == before


@pytest.mark.parametrize(("schema", "repair"), [(17, False), (18, True)])
def test_read_damage_before_schema_work_opens_recovery(tmp_path, monkeypatch, capsys, schema, repair):
    path = tmp_path / "truediv.db"
    before = damaged_database(path, schema=schema, repair=repair)
    code, lines = _run_engine_main(tmp_path, path, monkeypatch, capsys)
    assert code == db_recovery.DB_PROBLEM_EXIT
    assert [line["kind"] for line in lines if line["type"] == "db_problem"] == ["corrupt"]
    assert path.read_bytes() == before
    assert not db_backup.folder_for(path).exists()


@pytest.mark.parametrize("has_backup", [False, True], ids=["without-backup", "with-backup"])
def test_v18_read_payload_damage_refuses_v19_upgrade(tmp_path, monkeypatch, capsys, has_backup):
    path = tmp_path / "truediv.db"
    folder = db_backup.folder_for(path)
    if has_backup:
        healthy = tmp_path / "healthy.db"
        damaged_database(healthy, schema=18, payload=False)
        with closing(sqlite3.connect(healthy)) as db:
            backup = db_backup.backup(db, folder, "manual")

    before = damaged_database(path, schema=18)
    # A write that puts the same bytes back must still change this deliberately old timestamp.
    os.utime(path, (1_600_000_000, 1_600_000_000))
    mtime = path.stat().st_mtime_ns

    def unexpected_desktop():
        pytest.fail("The engine reached desktop capture with a damaged v18 database")

    monkeypatch.setattr(engine, "WindowsInventory", unexpected_desktop)
    code, lines = _run_engine_main(tmp_path, path, monkeypatch, capsys)

    assert code == db_recovery.DB_PROBLEM_EXIT
    problem, = [line for line in lines if line["type"] == "db_problem"]
    assert problem["kind"] == "corrupt"
    assert problem["params"]["new_command"]
    assert all(line.get("code") != "engine.startup.failed" for line in lines)
    if has_backup:
        assert problem["code"] == "engine.recovery.corrupt_with_copy"
        assert problem["latest_backup"]["name"] == backup.name
        assert problem["params"]["restore_command"]
    else:
        assert problem["code"] == "engine.recovery.corrupt_without_copy"
        assert problem["latest_backup"] is None

    assert path.read_bytes() == before
    assert path.stat().st_mtime_ns == mtime
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (18,)
    assert not list(folder.glob("*-pre_migration.*"))


def test_healthy_v18_upgrades_to_v19_with_one_pre_migration_backup(tmp_path):
    path = tmp_path / "truediv.db"
    damaged_database(path, schema=18, payload=False)

    with closing(engine_start.open_store(path)) as store:
        assert store.db.execute("PRAGMA user_version").fetchone() == (19,)

    backup, = db_backup.folder_for(path).glob("*-pre_migration.*")
    assert backup.suffix == ".db"
    assert db_recovery.diagnose(backup) == {"state": "ok", "schema": 18}


@pytest.mark.parametrize("schema", [17, 18])
def test_failed_pre_migration_backup_integrity_opens_recovery_without_migrating(tmp_path, monkeypatch, capsys, schema):
    path = tmp_path / "truediv.db"
    damaged_database(path, payload=False, schema=schema)
    cost_json = '{"lines": [], "total": Infinity}'
    if schema == 18:
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE runs SET cost_json = ?", (cost_json,))

    def failed_check(backup_path, until=None):
        assert backup_path.suffix == ".partial"
        raise db_backup.BackupDamaged("synthetic integrity check failure", schema)

    monkeypatch.setattr(db_backup, "_check", failed_check)
    code, lines = _run_engine_main(tmp_path, path, monkeypatch, capsys)
    assert code == db_recovery.DB_PROBLEM_EXIT
    problems = [line for line in lines if line["type"] == "db_problem"]
    assert [line["kind"] for line in problems] == ["backup_integrity"]
    assert problems[0]["code"] == "engine.recovery.migration_backup_invalid"
    assert db_recovery.diagnose(path) == {"state": "ok", "schema": schema}
    assert list(db_backup.folder_for(path).iterdir()) == []
    if schema == 18:
        with closing(sqlite3.connect(path)) as db:
            assert db.execute("SELECT DISTINCT cost_json FROM runs").fetchall() == [(cost_json,)]
