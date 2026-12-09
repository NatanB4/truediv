"""TrueDiv database schema version (`PRAGMA user_version`) and ordered migrations.

- New or pre-versioned database (user_version 0): migration 1 creates missing tables and
  columns from today's schema. It is idempotent (creates only what is missing), so an already complete
  pre-versioned database only gains the version number.
- Each migration runs in a transaction and records its version at the end, all or nothing.
  Before migrating a database with data, the opener makes a `pre_migration` backup (truediv/db_backup.py).
- Database from a newer app version: `NewerSchemaError`. The engine refuses to open (opening and writing
  with the old schema could damage what the new version wrote).

To change the schema, add a `_vN` function to `MIGRATIONS` and increment `SCHEMA_VERSION`.
"""

from datetime import datetime
import logging
import sqlite3
from typing import Callable


ACTIVE_SETTING = "active_session"


class NewerSchemaError(Exception):
    """The database is from a newer app version."""


_RUNS = """
CREATE TABLE IF NOT EXISTS runs (
    started_at TEXT NOT NULL,
    seed INTEGER NOT NULL,
    area TEXT NOT NULL,
    ended_at TEXT,
    entries INTEGER NOT NULL,
    deaths INTEGER NOT NULL,
    map_seconds REAL NOT NULL,
    loot_divine REAL NOT NULL,
    loot_json TEXT NOT NULL,
    missing_segments INTEGER NOT NULL,
    PRIMARY KEY (started_at, seed)
)
"""
# Columns added through ALTER TABLE before schema versioning.
_RUN_COLUMNS = {
    "cost_json": "TEXT",
    "consumed_json": "TEXT NOT NULL DEFAULT '{}'",
    "stale_entries_json": "TEXT NOT NULL DEFAULT '[]'",
    "hideout_seconds": "REAL NOT NULL DEFAULT 0",
    "session_id": "INTEGER",  # Player session (truediv/sessions.py), or NULL for maps without a session yet.
    "excluded_json": "TEXT NOT NULL DEFAULT '[]'",  # Items marked as "not a drop".
    # Area level and loading time (total and immediately after death). NULL for older runs,
    # so statistics can distinguish "not measured" from zero.
    "area_level": "INTEGER",
    "loading_seconds": "REAL",
    "death_seconds": "REAL",
}
_SETTINGS = "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
_TABLES = [
    """CREATE TABLE IF NOT EXISTS cost_profiles (
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, profile_json TEXT NOT NULL)""",
    _SETTINGS,
    """CREATE TABLE IF NOT EXISTS sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, started_at TEXT NOT NULL, ended_at TEXT)""",
    "CREATE INDEX IF NOT EXISTS runs_session ON runs (session_id, started_at)",
]


def _v1(db: sqlite3.Connection) -> None:
    """Schema as of 2026-11-27 (runs with all columns, profiles, settings, and sessions)."""
    db.execute(_RUNS)
    present = {row[1] for row in db.execute("PRAGMA table_info(runs)")}
    for column, kind in _RUN_COLUMNS.items():
        if column not in present:
            db.execute(f"ALTER TABLE runs ADD COLUMN {column} {kind}")
    for statement in _TABLES:
        db.execute(statement)


# Inventory readings and unrecognized cells (truediv/quality_store.py). Through v2,
# QualityStore created them after migration, outside version control for the schema.
_QUALITY = [
    """CREATE TABLE IF NOT EXISTS inventory_reads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    source TEXT NOT NULL,
    session_id INTEGER,
    inventory_json TEXT NOT NULL,
    value_divine REAL NOT NULL,
    run_started_at TEXT,
    run_seed INTEGER,
    entry INTEGER,
    entered_at TEXT,
    base_read_id INTEGER,
    base_kind TEXT,
    loot_json TEXT,
    manual_read_id INTEGER,
    manual_loot_json TEXT
)""",
    """CREATE INDEX IF NOT EXISTS reads_run ON inventory_reads (run_started_at, run_seed)""",
    """CREATE INDEX IF NOT EXISTS reads_at ON inventory_reads (at)""",
    """CREATE TABLE IF NOT EXISTS unknown_cells (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    read_id INTEGER NOT NULL,
    run_started_at TEXT NOT NULL,
    run_seed INTEGER NOT NULL,
    entry INTEGER NOT NULL,
    row INTEGER NOT NULL,
    col INTEGER NOT NULL,
    quantity INTEGER NOT NULL,
    image TEXT NOT NULL,
    grid_height INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    item_id TEXT,
    label_quantity INTEGER,
    label_unit REAL,
    changed_at TEXT
)""",
    """CREATE INDEX IF NOT EXISTS unknown_run ON unknown_cells (run_started_at, run_seed)""",
]


def _v2(db: sqlite3.Connection) -> None:
    """QualityStore tables (inventory_reads, unknown_cells) and their indexes, with the same
    SQL as before. A database that already had them only gains the version number. No rows are created or changed."""
    for statement in _QUALITY:
        db.execute(statement)


def ensure_quality_tables(db: sqlite3.Connection) -> None:
    """For callers opening QualityStore on a connection that has not been through `migrate` (demo, tests)."""
    for statement in _QUALITY:
        db.execute(statement)
    db.execute(_SETTINGS)
    _v6(db)
    _v7(db)
    _consumption_cell(db)
    _estimated_read_counts(db)
    db.commit()


# Session inbox (truediv/notices.py, W1).
_NOTICES = [
    """CREATE TABLE IF NOT EXISTS notices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL,
    session_id INTEGER,
    at TEXT NOT NULL,
    phase TEXT NOT NULL,
    reason TEXT NOT NULL,
    run_started_at TEXT,
    run_seed INTEGER,
    attempts INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'open'
)""",
    """CREATE INDEX IF NOT EXISTS notices_session ON notices (session_id, status)""",
]


def _v3(db: sqlite3.Connection) -> None:
    """Inbox table (W1). Only creates the table, without changing any other tables."""
    for statement in _NOTICES:
        db.execute(statement)


def ensure_notice_tables(db: sqlite3.Connection) -> None:
    """For callers opening NoticeDesk on a connection that has not been through `migrate` (demo, tests)."""
    for statement in _NOTICES:
        db.execute(statement)
    db.commit()


# League and price provenance (W7). New columns only. No rows are rewritten.
_LEAGUE_COLUMNS = {
    "runs": {
        "league": "TEXT",  # League in use when the map started. NULL = not recorded.
        "league_confirmed": "INTEGER NOT NULL DEFAULT 0",  # 1 = the player had selected or confirmed the league.
        "quotes_json": "TEXT",  # Per-stack provenance (truediv/quotes.py). NULL = not recorded.
    },
    "sessions": {"league": "TEXT"},  # League in use when the session started. NULL = not recorded.
}


def _v4(db: sqlite3.Connection) -> None:
    """League for each map and session, and price provenance for each loot stack (W7). Older rows
    keep NULL ("league not recorded", "provenance not recorded"). No values are invented."""
    for table, columns in _LEAGUE_COLUMNS.items():
        present = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
        for column, kind in columns.items():
            if column not in present:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
    db.execute("CREATE INDEX IF NOT EXISTS runs_league ON runs (league, started_at)")


# Unidentified uniques (truediv/unique_picks.py): one row per piece added to a map's loot
# without a reliable name, with the reader's suggestions and, after player selection, the name and the two
# swapped loot stacks (so undo uses the same provenance).
_UNIQUE_PICKS = [
    """CREATE TABLE IF NOT EXISTS unique_picks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_started_at TEXT NOT NULL,
    run_seed INTEGER NOT NULL,
    entry INTEGER,
    row INTEGER,
    col INTEGER,
    width INTEGER,
    height INTEGER,
    candidates_json TEXT NOT NULL DEFAULT '[]',
    confidence REAL,
    status TEXT NOT NULL DEFAULT 'pending',
    item_id TEXT,
    stack_json TEXT,
    removed_json TEXT,
    changed_at TEXT
)""",
    """CREATE INDEX IF NOT EXISTS unique_picks_run ON unique_picks (run_started_at, run_seed)""",
]


def _v5(db: sqlite3.Connection) -> None:
    """Table for unidentified uniques and the player-selected name. Only creates the table, without changing the others."""
    for statement in _UNIQUE_PICKS:
        db.execute(statement)


def ensure_unique_pick_tables(db: sqlite3.Connection) -> None:
    """For callers opening UniquePicks on a connection that has not been through `migrate` (demo, tests)."""
    for statement in _UNIQUE_PICKS:
        db.execute(statement)
    db.commit()


def _v6(db: sqlite3.Connection) -> None:
    """The detected family and exact stack from confirmation, used to display the label and support undo."""
    columns = {row[1] for row in db.execute("PRAGMA table_info(unknown_cells)")}
    if "waystone" not in columns:
        db.execute("ALTER TABLE unknown_cells ADD COLUMN waystone INTEGER NOT NULL DEFAULT 0")
    if "label_stack" not in columns:
        db.execute("ALTER TABLE unknown_cells ADD COLUMN label_stack TEXT")


def _v7(db: sqlite3.Connection) -> None:
    """Identity of the pending stack in the reading and in the difference to check."""
    reads = {row[1] for row in db.execute("PRAGMA table_info(inventory_reads)")}
    if "pending_quantities" not in reads:
        db.execute("ALTER TABLE inventory_reads ADD COLUMN pending_quantities TEXT")
    cells = {row[1] for row in db.execute("PRAGMA table_info(unknown_cells)")}
    if "suggested_id" not in cells:
        db.execute("ALTER TABLE unknown_cells ADD COLUMN suggested_id TEXT")
    if "suggested_name" not in cells:
        db.execute("ALTER TABLE unknown_cells ADD COLUMN suggested_name TEXT")


def _v8(db: sqlite3.Connection) -> None:
    """Stores the incomplete consumption flag alongside the map."""
    if "consumption_pending" not in {row[1] for row in db.execute("PRAGMA table_info(runs)")}:
        db.execute("ALTER TABLE runs ADD COLUMN consumption_pending INTEGER NOT NULL DEFAULT 0")


def _consumption_cell(db: sqlite3.Connection) -> None:
    if "consumption_review" not in {row[1] for row in db.execute("PRAGMA table_info(unknown_cells)")}:
        db.execute("ALTER TABLE unknown_cells ADD COLUMN consumption_review TEXT")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS consumption_cell_slot
                  ON unknown_cells (run_started_at, run_seed, entry, col)
                  WHERE consumption_review IS NOT NULL""")


def _v9(db: sqlite3.Connection) -> None:
    """Preserves the flag for maps whose difference to check was not yet being recorded."""
    _consumption_cell(db)
    if "consumption_untracked" not in {row[1] for row in db.execute("PRAGMA table_info(runs)")}:
        db.execute("ALTER TABLE runs ADD COLUMN consumption_untracked INTEGER NOT NULL DEFAULT 0")
        db.execute("UPDATE runs SET consumption_untracked = 1 WHERE consumption_pending = 1")


def _v10(db: sqlite3.Connection) -> None:
    """The v9 evidence records neither the subtotal read nor how many stacks were missing."""
    db.execute("""UPDATE runs SET consumption_pending = 1, consumption_untracked = 1
                  WHERE (started_at, seed) IN (
                      SELECT run_started_at, run_seed FROM unknown_cells
                      WHERE consumption_review IS NOT NULL AND
                          CASE WHEN json_valid(consumption_review) THEN json_array_length(consumption_review) ELSE 0 END < 3
                  )""")


def _v11(db: sqlite3.Connection) -> None:
    """Distinguishes generated names from text saved by the player."""
    if "name_kind" in {row[1] for row in db.execute("PRAGMA table_info(sessions)")}:
        return
    db.execute("ALTER TABLE sessions ADD COLUMN name_kind TEXT")
    # The "Previous" session came first in the old migration and inherited both dates from the maps.
    # Old backups may have only the map keys. Without dates, the name stays literal.
    run_columns = {row[1] for row in db.execute("PRAGMA table_info(runs)")}
    if {"session_id", "started_at", "ended_at"} <= run_columns:
        db.execute("""UPDATE sessions AS s SET name_kind = 'previous'
                      WHERE s.id = (SELECT MIN(oldest.id) FROM sessions AS oldest) AND s.name = 'Anterior'
                        AND s.league IS NULL AND s.ended_at IS NOT NULL
                        AND (s.started_at, s.ended_at) = (
                            SELECT MIN(r.started_at), COALESCE(MAX(r.ended_at), MAX(r.started_at))
                            FROM runs AS r WHERE r.session_id = s.id)""")
    # Only a name matching the recorded minute has the old default's signature.
    # Schema 10 could not distinguish an entered name that matched exactly.
    rows = db.execute("SELECT s.id, s.name, s.started_at FROM sessions AS s WHERE s.name_kind IS NULL").fetchall()
    for session_id, name, started_at in rows:
        try:
            started = datetime.fromisoformat(started_at)
        except (TypeError, ValueError):
            continue
        if started.tzinfo is not None and name == f"{started:%d/%m %H:%M}":
            db.execute("UPDATE sessions AS s SET name_kind = 'date' WHERE s.id = ?", (session_id,))


def _v12(db: sqlite3.Connection) -> None:
    """Completes run tables in incomplete backups that passed restore validation.

    V1 added the migration columns but assumed the original columns already existed.
    Recovered fields stay null. The reading rule keeps the record and excludes maps without measurements
    from sums. RunStore already backs up databases with data before migration.
    """
    original = {"area": "TEXT", "ended_at": "TEXT", "entries": "INTEGER", "deaths": "INTEGER",
                "map_seconds": "REAL", "loot_divine": "REAL", "loot_json": "TEXT", "missing_segments": "INTEGER"}
    present = {row[1] for row in db.execute("PRAGMA table_info(runs)")}
    missing = [column for column in original if column not in present]
    for column in missing:
        db.execute(f"ALTER TABLE runs ADD COLUMN {column} {original[column]}")
    if missing:
        logging.getLogger(__name__).warning("Tabela runs incompleta: colunas ausentes restauradas sem valores (%s).",
                                           ", ".join(missing))


def _v13(db: sqlite3.Connection) -> None:
    """Records which incomplete totals already include loot from a covered return."""
    if "tooltip_partial_segments" not in {row[1] for row in db.execute("PRAGMA table_info(runs)")}:
        db.execute("ALTER TABLE runs ADD COLUMN tooltip_partial_segments INTEGER NOT NULL DEFAULT 0")


def _v14(db: sqlite3.Connection) -> None:
    """Adds per-map provenance for columns filled with NULL by the legacy table repair."""
    if "repair_missing" not in {row[1] for row in db.execute("PRAGMA table_info(runs)")}:
        db.execute("ALTER TABLE runs ADD COLUMN repair_missing TEXT NOT NULL DEFAULT ''")


def _repair_with_provenance(db: sqlite3.Connection) -> None:
    """Records additions in the repair transaction, before any new maps can be written."""
    before = {row[1] for row in db.execute("PRAGMA table_info(runs)")}
    _v12(db)
    added = [row[1] for row in db.execute("PRAGMA table_info(runs)") if row[1] not in before]
    if added:
        _v14(db)
        db.execute("UPDATE runs SET repair_missing = ?", (",".join(added),))


def _v15(db: sqlite3.Connection) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS price_confirmations (
        league TEXT NOT NULL, item_id TEXT NOT NULL, unit TEXT NOT NULL, feed_unit TEXT NOT NULL,
        PRIMARY KEY (league, item_id, unit)
    )""")


def _v16(db: sqlite3.Connection) -> None:
    columns = {row[1] for row in db.execute("PRAGMA table_info(price_confirmations)")}
    if "quote_source" not in columns:
        db.execute("ALTER TABLE price_confirmations ADD COLUMN quote_source TEXT")
    if "confirmation_id" not in columns:
        db.execute("ALTER TABLE price_confirmations ADD COLUMN confirmation_id TEXT")


def _v17(db: sqlite3.Connection) -> None:
    """Keep the last effective quote and its observation checkpoint in SQLite."""
    columns = {row[1] for row in db.execute("PRAGMA table_info(price_confirmations)")}
    if "observed_source" not in columns:
        db.execute("ALTER TABLE price_confirmations ADD COLUMN observed_source TEXT")
    if "observed_unit" not in columns:
        db.execute("ALTER TABLE price_confirmations ADD COLUMN observed_unit TEXT")
    if "observation_open" not in columns:
        db.execute("ALTER TABLE price_confirmations ADD COLUMN observation_open INTEGER CHECK (observation_open IN (0, 1))")


def _missing_count_column(db: sqlite3.Connection, table: str) -> bool:
    return all(row[1] != "estimated_counts" for row in db.execute(f"PRAGMA table_info({table})"))


def _estimated_read_counts(db: sqlite3.Connection) -> None:
    if _missing_count_column(db, "inventory_reads"):
        db.execute("ALTER TABLE inventory_reads ADD COLUMN estimated_counts INTEGER NOT NULL DEFAULT 0")


def _v18(db: sqlite3.Connection) -> None:
    """Keep the count estimate with the map when a grid size was unvalidated."""
    if _missing_count_column(db, "runs"):
        db.execute("ALTER TABLE runs ADD COLUMN estimated_counts INTEGER NOT NULL DEFAULT 0")
    _estimated_read_counts(db)


def _v19(db: sqlite3.Connection) -> None:
    """A stack label is a cell count. Older engines would credit it as a loot delta."""


MIGRATIONS: list[Callable[[sqlite3.Connection], None]] = [
    _v1, _v2, _v3, _v4, _v5, _v6, _v7, _v8, _v9, _v10, _v11, _v12, _v13, _v14, _v15, _v16, _v17,
    _v18, _v19,
]
SCHEMA_VERSION = len(MIGRATIONS)


def version(db: sqlite3.Connection) -> int:
    return int(db.execute("PRAGMA user_version").fetchone()[0])


def pending(db: sqlite3.Connection) -> int:
    """Number of migrations remaining. Raises NewerSchemaError for a database from a newer app."""
    current = version(db)
    if current > SCHEMA_VERSION:
        raise NewerSchemaError(f"banco no esquema {current}; este app conhece até o {SCHEMA_VERSION}")
    return SCHEMA_VERSION - current


def missing_v18_columns(db: sqlite3.Connection) -> bool:
    return any(_missing_count_column(db, table) for table in ("runs", "inventory_reads"))


def has_data(db: sqlite3.Connection) -> bool:
    """Whether any user table contains rows (runs, sessions, readings, settings, and so on)."""
    tables = [row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
    return any(db.execute(f'SELECT 1 FROM "{name}" LIMIT 1').fetchone() for name in tables)


def migrate(db: sqlite3.Connection, migrations: list | None = None) -> int:
    """Runs outstanding migrations in order, each in a transaction, and returns the number run."""
    steps = MIGRATIONS if migrations is None else migrations
    current = version(db)
    if current > len(steps):
        raise NewerSchemaError(f"banco no esquema {current}; este app conhece até o {len(steps)}")
    if migrations is None and current >= 18 and missing_v18_columns(db):
        with db:
            db.execute("BEGIN IMMEDIATE")
            _v18(db)
    for number in range(current + 1, len(steps) + 1):
        db.commit()  # Keep any earlier pending work out of the migration transaction.
        try:
            db.execute("BEGIN IMMEDIATE")
            step = steps[number - 1]
            if step is _v12 and _v14 in steps:
                _repair_with_provenance(db)
            else:
                step(db)
            db.execute(f"PRAGMA user_version = {number}")
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:  # A failed BEGIN (locked database) did not open a transaction.
                db.execute("ROLLBACK")
            raise
    return len(steps) - current
