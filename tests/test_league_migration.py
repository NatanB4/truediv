"""Schema migration 4 (W7): league on runs and sessions and provenance per stack. Older databases still
open, with older maps marked "league not recorded" and "provenance not recorded". Nothing is guessed."""

from datetime import datetime, timedelta, timezone
import json
import sqlite3

from truediv import db_backup, db_schema
from truediv.payloads import Payloads
from truediv.quotes import SOURCE_NINJA, Stack, stamped
from truediv.runs import Run
from truediv.sessions import SessionStore
from truediv.store import RunStore

T0 = datetime(2026, 11, 27, 10, 0, tzinfo=timezone.utc)
V3 = db_schema.MIGRATIONS.index(db_schema._v4)  # migrations before W7
RUN_COLUMNS = ("started_at, seed, area, ended_at, entries, deaths, map_seconds, loot_divine, loot_json, "
               "missing_segments, cost_json, consumed_json, stale_entries_json, hideout_seconds, session_id, "
               "excluded_json, area_level, loading_seconds, death_seconds")
READ_COLUMNS = ("id, at, source, session_id, inventory_json, value_divine, run_started_at, run_seed, entry, "
                "entered_at, base_read_id, base_kind, loot_json, manual_read_id, manual_loot_json")


def v3_database(path, runs=3):
    """Database as left by the app before W7: session, maps, a read, and a warning."""
    with sqlite3.connect(path) as db:
        db_schema.migrate(db, db_schema.MIGRATIONS[:V3])
        db.execute("INSERT INTO sessions (name, started_at) VALUES ('Sessão antiga', ?)", (T0.isoformat(),))
        for i in range(runs):
            start = T0 + timedelta(minutes=10 * i)
            db.execute(f"INSERT INTO runs ({RUN_COLUMNS}) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                start.isoformat(), 100 + i, "MapPit", (start + timedelta(minutes=5)).isoformat(), 1, 0, 300.0,
                1.0 + i, json.dumps({"chaos": [10 + 10 * i, 0.1], "junk": [2, 0.0]}), 0, None, "{}", "[]", 0.0, 1,
                "[]", 80, 9.0, 0.0))
        db.execute("INSERT INTO inventory_reads (at, source, session_id, inventory_json, value_divine) "
                   "VALUES (?, 'volta', 1, ?, 1.0)", (T0.isoformat(), json.dumps({"chaos": [10, 0.1]})))
        db.execute("INSERT INTO settings VALUES ('active_session', '1')")
    return path


def rows(path, table, columns="*"):
    with sqlite3.connect(path) as db:
        return db.execute(f"SELECT {columns} FROM {table} ORDER BY rowid").fetchall()


def test_v3_database_gains_the_columns_and_keeps_every_old_value(tmp_path):
    path = v3_database(tmp_path / "truediv.db")
    before = {table: rows(path, table) for table in ("runs", "sessions", "inventory_reads", "settings", "notices")}
    assert db_schema.version(sqlite3.connect(path)) == V3

    store = RunStore(path)
    assert db_schema.version(store.db) == db_schema.SCHEMA_VERSION
    copies = db_backup.list_backups(tmp_path / "backups")
    assert [copy.kind for copy in copies] == ["pre_migration"] and db_backup.schema_version(copies[0].path) == V3
    # Existing data stays identical column by column; only the new columns appear, empty.
    assert rows(path, "runs", RUN_COLUMNS) == before["runs"]
    assert rows(path, "sessions", "id, name, started_at, ended_at") == before["sessions"]
    assert rows(path, "inventory_reads", READ_COLUMNS) == before["inventory_reads"]
    assert rows(path, "inventory_reads", "pending_quantities") == [(None,)]
    for table in ("settings", "notices"):
        assert rows(path, table) == before[table]
    assert rows(path, "runs", "league, league_confirmed, quotes_json") == [(None, 0, None)] * 3
    assert rows(path, "sessions", "league") == [(None,)]
    store.close()

    again = RunStore(path)  # reopening does not migrate again or create another backup
    assert len(db_backup.list_backups(tmp_path / "backups")) == 1
    assert rows(path, "runs", RUN_COLUMNS) == before["runs"]
    again.close()


def test_old_maps_show_as_league_and_quote_not_recorded(tmp_path):
    store = RunStore(v3_database(tmp_path / "truediv.db"))
    record = store.history()[-1]
    assert (record["league"], record["league_confirmed"], record["quotes"]) == (None, False, None)

    class Catalog:
        def get(self, key):
            return None

    payload = Payloads(Catalog()).record(record)
    assert (payload["league"], payload["league_confirmed"]) == (None, False)
    chaos, junk = payload["loot"]
    # The saved value remains; source and date are not inferred from today's quotes.
    assert (chaos["unit"], chaos["total"], chaos["recorded"], chaos["source"], chaos["quotes"]) == (0.1, 1.0, False, None, [])
    assert (junk["unit"], junk["unpriced"], junk["reason"]) == (None, 2, "unpriced")  # old 0 = unpriced
    assert payload["unpriced_items"] == 1 and payload["loot_divine"] == 1.0

    sessions = SessionStore(store)
    assert [(s["league"], s["leagues"]) for s in sessions.list()] == [(None, [{"league": None, "maps": 3}])]
    assert store.league_counts() == [(None, 3, 0)]
    assert [run.league for run in sessions.runs(1)] == [None, None, None]


def test_old_run_saved_again_stays_unrecorded_and_new_runs_keep_league_and_quotes(tmp_path):
    """Resuming the session rewrites its maps. The old map gains no league, and the new one keeps its provenance."""
    store = RunStore(v3_database(tmp_path / "truediv.db"))
    sessions = SessionStore(store)
    old = sessions.runs(1)[0]
    store.save(old, 1)
    assert rows(store.path, "runs", "league, league_confirmed, quotes_json")[0] == (None, 0, None)

    at = "2026-11-27T12:00:00+00:00"
    loot = {"chaos": stamped(4, 0.07, SOURCE_NINJA, at, 400.0), "gone": stamped(1, None, "none", None, 400.0)}
    new = Run(4, "MapPit", 999, T0 + timedelta(hours=3), T0 + timedelta(hours=3, minutes=5), loot=loot,
              league="Runes of Aldur", league_confirmed=True)
    store.save(new, 1)
    loaded = sessions.runs(1)[-1]
    assert (loaded.league, loaded.league_confirmed, loaded.loot) == ("Runes of Aldur", True, loot)
    store.save(loaded, 1)  # rewriting what was read from the database changes nothing
    assert sessions.runs(1)[-1].loot == loot
    assert sessions.list()[0]["leagues"] == [{"league": None, "maps": 3}, {"league": "Runes of Aldur", "maps": 1}]
    assert store.history()[0]["league"] == "Runes of Aldur" and store.history()[0]["league_confirmed"] is True


def test_database_from_before_any_version_reaches_the_current_schema(tmp_path):
    path = tmp_path / "truediv.db"
    with sqlite3.connect(path) as db:
        db.executescript("""CREATE TABLE runs (started_at TEXT NOT NULL, seed INTEGER NOT NULL, area TEXT NOT NULL,
            ended_at TEXT, entries INTEGER NOT NULL, deaths INTEGER NOT NULL, map_seconds REAL NOT NULL,
            loot_divine REAL NOT NULL, loot_json TEXT NOT NULL, missing_segments INTEGER NOT NULL,
            PRIMARY KEY (started_at, seed));
            INSERT INTO runs VALUES ('2026-11-20T10:00:00+00:00', 7, 'MapIceCave', '2026-11-20T10:05:00+00:00',
                1, 0, 300.0, 2.5, '{"chaos": [25, 0.1]}', 0);""")
    store = RunStore(path)
    assert db_schema.version(store.db) == db_schema.SCHEMA_VERSION
    assert rows(path, "runs", "league, league_confirmed, quotes_json") == [(None, 0, None)]
    assert store.history()[0]["loot"] == {"chaos": [25, 0.1]}


def test_migration_is_idempotent_on_a_database_that_already_has_the_columns(tmp_path):
    store = RunStore(tmp_path / "truediv.db")
    store.save(Run(1, "MapPit", 1, T0, loot={"chaos": Stack(1, 0.1)}, league="Runes of Aldur"), None)
    store.db.execute(f"PRAGMA user_version = {V3}")  # as if the version had not been saved
    store.db.commit()
    db_schema.migrate(store.db)
    assert db_schema.version(store.db) == db_schema.SCHEMA_VERSION
    assert rows(store.path, "runs", "league") == [("Runes of Aldur",)]


def test_opening_version_18_repairs_missing_count_columns_once(tmp_path):
    path = tmp_path / "truediv.db"
    store = RunStore(path)
    store.save(Run(1, "MapPit", 7, T0), None)
    for table in ("runs", "inventory_reads"):
        store.db.execute(f"ALTER TABLE {table} DROP COLUMN estimated_counts")
    store.db.commit()
    assert db_schema.version(store.db) == 18
    store.close()

    for _ in range(2):
        store = RunStore(path)
        assert db_schema.version(store.db) == 18
        assert rows(path, "runs", "seed, estimated_counts") == [(7, 0)]
        assert rows(path, "inventory_reads", "estimated_counts") == []
        store.close()
        assert len(db_backup.list_backups(db_backup.folder_for(path))) == 1
