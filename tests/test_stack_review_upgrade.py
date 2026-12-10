"""The review migration leaves existing labels alone and preserves a rollback copy."""

from contextlib import closing
from datetime import timedelta
from pathlib import Path
import re
import sqlite3

import pytest

from test_hotfix_pending_cells import confirm, shown
from test_quality import _key
from test_runs import T0
from test_stack_cell_counts import review_world as review_world
from truediv import db_backup, db_recovery, db_schema
from truediv.confidence import Reason
from truediv.reading_records import _warnings
from truediv.reading_warning_text import CONFIDENCE_WARNINGS
from truediv.session_receipt import csv_text
from truediv.store import RunStore


@pytest.mark.parametrize("version", [17, 18])
def test_v19_is_version_only_and_backs_up_a_populated_database_once(tmp_path, version):
    path = tmp_path / "truediv.db"
    with closing(sqlite3.connect(path)) as old:
        db_schema.migrate(old, db_schema.MIGRATIONS[:version])
        old.execute("INSERT INTO settings VALUES ('test', 'kept')")
        old.commit()
        old_schema = old.execute("SELECT sql FROM sqlite_master ORDER BY name").fetchall()
    with closing(RunStore(path)) as store:
        assert db_schema.version(store.db) == 19
        assert store.setting("test") == "kept"
        if version == 18:
            assert old_schema == store.db.execute("SELECT sql FROM sqlite_master ORDER BY name").fetchall()
    folder = db_backup.folder_for(path)
    backup, = db_backup.list_backups(folder)
    assert backup.kind == "pre_migration" and db_backup.schema_version(backup.path) == version
    original = backup.path.read_bytes()
    with closing(RunStore(path)) as again:
        assert db_schema.version(again.db) == 19
    assert db_backup.list_backups(folder) == [backup]
    assert backup.path.read_bytes() == original


def test_v19_open_still_repairs_missing_estimated_count_columns(tmp_path):
    path = tmp_path / "truediv.db"
    with closing(sqlite3.connect(path)) as db:
        db_schema.migrate(db, db_schema.MIGRATIONS[:17])
        db.execute("PRAGMA user_version = 19")
        db.execute("INSERT INTO settings VALUES ('test', 'kept')")
        db.commit()
    with closing(RunStore(path)) as store:
        assert db_schema.version(store.db) == 19
        assert not db_schema.missing_v18_columns(store.db)


@pytest.mark.parametrize("version", [17, 18])
def test_v19_rollback_copy_survives_backup_rotation(tmp_path, version):
    path = tmp_path / "truediv.db"
    with closing(sqlite3.connect(path)) as db:
        db_schema.migrate(db, db_schema.MIGRATIONS[:version])
        db.execute("INSERT INTO settings VALUES ('test', 'kept')")
        db.commit()
    with closing(RunStore(path)) as store:
        folder = db_backup.folder_for(path)
        original, = db_backup.list_backups(folder)
        contents = original.path.read_bytes()
        for offset in range(1, db_backup.KEEP_OTHER + 2):
            db_backup.backup(store.db, folder, "pre_migration", original.at + timedelta(seconds=offset))
        db_backup.rotate(folder)
        assert original.path.read_bytes() == contents


def test_115_recovery_offers_the_v18_backup_and_preserves_v19(tmp_path, monkeypatch):
    path = tmp_path / "truediv.db"
    with closing(sqlite3.connect(path)) as old:
        db_schema.migrate(old, db_schema.MIGRATIONS[:18])
        old.execute("INSERT INTO settings VALUES ('version_test', 'before')")
        old.commit()
    with closing(RunStore(path)) as store:
        assert db_schema.version(store.db) == 19
        store.set_setting("version_test", "after")
    backup, = db_backup.list_backups(db_backup.folder_for(path))
    updated = path.read_bytes()
    prior = backup.path.read_bytes()
    for module in (db_schema, db_backup, db_recovery):
        monkeypatch.setattr(module, "SCHEMA_VERSION", 18)
    with pytest.raises(db_schema.NewerSchemaError):
        RunStore(path)
    problem = db_recovery.problem(path)
    assert problem["code"] == "engine.recovery.newer_with_copy"
    assert problem["latest_backup"]["name"] == backup.path.name
    restored = db_recovery.restore(path, require_problem=True)
    assert restored["restored"] == backup.path.name
    assert db_backup.schema_version(path) == 18
    assert (backup.path.parent / restored["saved"]).read_bytes() == updated
    assert backup.path.read_bytes() == prior


@pytest.mark.parametrize("version", [17, 18])
def test_upgrade_leaves_legacy_labels_unchanged_and_holds_new_legacy_credit(review_world, version):
    world = review_world
    run = world.play([], [(0, 1, None), (0, 2, None)])
    db = world.engine.store.db
    db.execute("DELETE FROM settings WHERE key GLOB 'review_return:*' OR key GLOB 'review_stack:*'")
    # A v17/18 extra already labeled before upgrade, with a pending primary and manual marker.
    parent, extra = world.review(run)["cells"]
    db.execute("INSERT INTO settings VALUES (?, '1')", (f"review_manual:{parent['id']}",))
    db.execute("UPDATE settings SET value = json_set(value, '$[0][3]', 'labeled', '$[0][4]', 2) WHERE key = ?",
               (f"review_cells:{parent['id']}",))
    db.commit()
    world.engine.quality._changed()
    session = world.engine.session_id
    legacy_cells = world.review(run)["cells"]
    assert legacy_cells[1]["id"] == extra["id"] and legacy_cells[1]["status"] == "labeled"
    before = shown(world, run, session)
    db.execute("PRAGMA user_version = " + str(version))
    if version == 17:
        db.execute("ALTER TABLE runs DROP COLUMN estimated_counts")
        db.execute("ALTER TABLE inventory_reads DROP COLUMN estimated_counts")
    db.commit()
    db.close()
    world.open()
    world.activate(session)
    assert shown(world, run, session) == before
    assert world.review(run)["cells"] == legacy_cells
    assert db_schema.version(world.engine.store.db) == 19
    undo = confirm(world, parent, 3)["undo"]
    row = world.surfaces(run, 3, "unknown", firm=0)
    assert row["confidence"]["reasons"] == [{"code": "stack_unverified", "count": 1, "item_ids": ["divine"]}]
    world.quote = 11.0
    world.send(**undo)
    assert shown(world, run, session) == before


@pytest.mark.parametrize("locale", ["en", "pt-BR", "ja"])
def test_every_confidence_reason_renders_in_records_csv_and_overlay(locale):
    overlay = Path(__file__).resolve().parents[1] / "overlay" / "src" / "confidence.js"
    codes = set(re.findall(r"^  (\w+): (?:\(n\)|\(\)) =>", overlay.read_text(encoding="utf-8"), re.MULTILINE))
    assert codes == set(Reason)
    for reason in Reason:
        for count in (1, 2):
            warning, = _warnings(None, {reason: count}, False, locale)
            template = CONFIDENCE_WARNINGS[reason][locale][int(count > 1 or locale == "ja")]
            assert warning == {"code": reason, "text": template.format(n=count)}
        row = {"started_at": T0.isoformat(), "name": "Map", "state": "confirmed", "entries": 1, "deaths": 0,
               "seconds": 600, "loot_divine": 0, "cost_divine": 0, "profit_divine": 0,
               "confidence": {"level": "unknown", "reasons": [{"code": reason, "count": 1}]}}
        assert f";{reason};" not in csv_text([row], language=locale)


def test_legacy_unverified_label_does_not_abort_a_second_return_record(review_world):
    world = review_world
    world.read(-5, [(0, 0, 2)])
    world.enter(0)
    world.return_to_hideout(300)
    world.read(300, [(0, 1, None)], "volta")
    run = world.engine.tracker.current
    db = world.engine.store.db
    db.execute("DELETE FROM settings WHERE key GLOB 'review_return:*' OR key GLOB 'review_stack:*'")
    db.commit()
    cell, = world.review(run)["cells"]
    confirm(world, cell, 2)
    world.enter(305)
    world.return_to_hideout(605)
    world.read(605, [(0, 1, 2)], "volta")
    run = world.finish(615)
    key = _key(run)
    assert len(world.engine.reading_records.for_map(key["started_at"], key["seed"])) == 2
    row = world.surfaces(run, 2, "unknown", firm=0)
    assert any(reason["code"] == "stack_unverified" for reason in row["confidence"]["reasons"])


def test_reset_holds_a_legacy_automatic_label_with_no_saved_label_base(review_world):
    world = review_world
    alternate = world.engine.quality.add_read(T0 - timedelta(seconds=15), "passiva", world.engine.session_id, {})
    run = world.play([(0, 0, 2)], [(0, 0, None)])
    db = world.engine.store.db
    db.execute("DELETE FROM settings WHERE key GLOB 'review_return:*' OR key GLOB 'review_stack:*'")
    db.commit()
    world.send(cmd="run_base_set", **_key(run), entry=1, read_id=alternate)
    cell, = world.review(run)["cells"]
    confirm(world, cell, 2)
    # Represent a label saved by the old engine, without a saved label base or lot metadata.
    db.execute("DELETE FROM settings WHERE key GLOB 'review_stack:*'")
    db.commit()
    world.engine.quality._changed()
    world.surfaces(run, 2)
    world.send(cmd="run_base_reset", **_key(run), entry=1)
    world.surfaces(run, 2, "unknown", firm=0)
    kept, = world.review(run)["cells"]
    assert kept["id"] == cell["id"] and kept["status"] == "labeled"
