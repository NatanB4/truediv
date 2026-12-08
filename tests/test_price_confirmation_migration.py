from contextlib import closing
import sqlite3

import pytest

from truediv import db_schema
from truediv.price_reliability import PriceReliability
from truediv.quotes import Lot
from truediv.store import RunStore


class FaultyMigration(sqlite3.Connection):
    def execute(self, sql, parameters=(), /):
        if self.fail and "ADD COLUMN confirmation_id" in sql:
            raise sqlite3.OperationalError("synthetic migration failure")
        return super().execute(sql, parameters)


def test_v16_preserves_v15_data_and_rolls_back_if_the_second_column_fails(tmp_path):
    path = tmp_path / "runs.db"
    old = ("Testing League", "test-item", "1.5", "1.7")
    with closing(sqlite3.connect(path, factory=FaultyMigration)) as db:
        db.fail = False
        db_schema.migrate(db, db_schema.MIGRATIONS[:15])
        db.execute("INSERT INTO price_confirmations VALUES (?, ?, ?, ?)", old)
        db.execute("INSERT INTO settings VALUES ('test', 'retained')")
        db.commit()

        db.fail = True
        with pytest.raises(sqlite3.OperationalError, match="synthetic migration failure"):
            db_schema.migrate(db, db_schema.MIGRATIONS[:16])

    with closing(sqlite3.connect(path)) as db:
        assert db_schema.version(db) == 15
        assert db.execute("SELECT * FROM price_confirmations").fetchall() == [old]
        db.execute("UPDATE settings SET value='still usable' WHERE key='test'")
        db.commit()

        assert db_schema.migrate(db, db_schema.MIGRATIONS[:16]) == 1
        assert db_schema.version(db) == 16
        assert db.execute("SELECT * FROM price_confirmations").fetchall() == [(*old, None, None)]
        assert db.execute("SELECT value FROM settings WHERE key='test'").fetchone() == ("still usable",)
        assert db_schema.migrate(db, db_schema.MIGRATIONS[:16]) == 0

        # Reapplying the DDL itself also succeeds when both columns are already present.
        db.execute("UPDATE price_confirmations SET quote_source='ninja', confirmation_id='synthetic-id'")
        db.execute("PRAGMA user_version=15")
        assert db_schema.migrate(db, db_schema.MIGRATIONS[:16]) == 1
        assert db.execute("SELECT * FROM price_confirmations").fetchall() == [(*old, "ninja", "synthetic-id")]


def test_v17_keeps_v16_data_but_a_legacy_sidecar_cannot_authorize_a_quote(tmp_path):
    path = tmp_path / "runs.db"
    old = ("Testing League", "test-item", "1.5", "1.5", "ninja", "synthetic-id")
    with closing(sqlite3.connect(path)) as db:
        db_schema.migrate(db, db_schema.MIGRATIONS[:16])
        db.execute("INSERT INTO price_confirmations VALUES (?, ?, ?, ?, ?, ?)", old)
        db.commit()
    path.with_suffix(".price-confirmations.json").write_text('["synthetic-id"]', encoding="utf-8")

    store = RunStore(path)
    try:
        assert db_schema.version(store.db) == db_schema.SCHEMA_VERSION
        assert store.db.execute("SELECT * FROM price_confirmations").fetchall() == [(*old, None, None, None)]
        service = PriceReliability(store, lambda scope: Lot(1, 1.5, "ninja", range_unknown=True))
        service.observe(old[0])
        assert not service.listed()
        assert db_schema.migrate(store.db) == 0
    finally:
        store.close()
