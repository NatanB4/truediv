"""Opt-in pytest plugin for the 1.1.13 parity corpus. See hotfix_parity.py."""

from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from weakref import WeakSet

import pytest

from truediv.runs import RunTracker
from truediv.sessions import SessionStore
from truediv.store import RunStore


def pending_stack(db):
    return db.execute("""
        SELECT 1 FROM unknown_cells WHERE suggested_id IS NOT NULL
        UNION ALL
        SELECT 1 FROM inventory_reads AS reading
        WHERE reading.pending_quantities NOT IN ('{}', 'null') AND
              (reading.run_started_at IS NOT NULL OR EXISTS (
                   SELECT 1 FROM inventory_reads AS used
                   WHERE reading.id IN (used.base_read_id, used.manual_read_id)))
        LIMIT 1
    """).fetchone() is not None


def incomplete_price(db):
    return db.execute("""
        SELECT 1 FROM runs, json_each(CASE WHEN json_valid(quotes_json) THEN quotes_json ELSE '{}' END) AS quote
        WHERE quote.type = 'null' OR quote.value = '[]'
           OR EXISTS (SELECT 1 FROM json_each(CASE WHEN quote.type = 'array' THEN quote.value ELSE '[]' END) AS lot
                      WHERE lot.type = 'object' AND json_extract(lot.value, '$.s') = 'none'
                        AND json_extract(lot.value, '$.u') > 0)
        LIMIT 1
    """).fetchone() is not None


def capture(source, dest, *, include_pending=False):
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True, timeout=0)) as db:
        if db.execute("PRAGMA user_version").fetchone()[0] not in (17, 18):
            return "other schema"
        if not db.execute("SELECT 1 FROM runs LIMIT 1").fetchone():
            return "no maps"
        if not include_pending and pending_stack(db):
            return "pending stacks"
        if incomplete_price(db):
            return "incomplete quote"
        # Read a committed snapshot through a separate connection, including pages still in WAL.
        with closing(sqlite3.connect(dest)) as out:
            db.backup(out)
            out.execute("PRAGMA journal_mode=DELETE")
            if out.execute("PRAGMA user_version").fetchone()[0] == 18:
                out.execute("ALTER TABLE unknown_cells DROP COLUMN confidence_only")
                out.execute("PRAGMA user_version=17")
            out.commit()
    return "captured"


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item):
    folder = Path(os.environ["TRUEDIV_HOTFIX_CORPUS"])
    stores = WeakSet()
    seen = set()
    outcomes = Counter()
    original_init, original_close = RunStore.__init__, RunStore.close
    tracker_init, tracker_snapshot = RunTracker.__init__, RunTracker.snapshot
    identities = {}
    trackers, pending = [], set()

    def record(path, case):
        name = sha256(case.encode()).hexdigest()[:20] + ".db"
        try:
            outcome = capture(path, folder / name)
        except sqlite3.Error:
            # Some scenarios deliberately break or lock SQLite. They can only be projected after a readable commit.
            outcomes["unreadable or locked"] += 1
            return
        if outcome == "captured" and case not in seen:
            with (folder / "scenarios.jsonl").open("a", encoding="utf-8") as manifest:
                print(json.dumps([case, name]), file=manifest)
            seen.add(case)
        outcomes[outcome] += 1

    def save(store):
        path = getattr(store, "path", None)
        if isinstance(path, Path) and path.is_file():
            index = identities.setdefault(path, len(identities))
            record(path, f"{item.nodeid} (database {index + 1})")

    def start(store, *args, **kwargs):
        original_init(store, *args, **kwargs)
        stores.add(store)

    def close(store):
        save(store)
        original_close(store)
        stores.discard(store)

    def create_tracker(tracker, *args, **kwargs):
        tracker_init(tracker, *args, **kwargs)
        trackers.append(tracker)

    def snapshot(tracker, *args, **kwargs):
        if kwargs.get("pending_quantities") or kwargs.get("return_quantities"):
            pending.add(id(tracker))
        return tracker_snapshot(tracker, *args, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(RunStore, "__init__", start)
        patch.setattr(RunStore, "close", close)
        patch.setattr(RunTracker, "__init__", create_tracker)
        patch.setattr(RunTracker, "snapshot", snapshot)
        result = yield
        for store in stores:
            save(store)
    if not identities:
        # Standalone tracker tests never open a history database. Project the maps
        # they produced through the same five installed surfaces.
        for index, tracker in enumerate(trackers, 1):
            if tracker.runs and id(tracker) not in pending:
                with TemporaryDirectory(dir=folder) as temp:
                    store = RunStore(Path(temp) / "tracker.db")
                    try:
                        session = SessionStore(store).create("Tracker fixture", tracker.runs[0].started_at)
                        for run in tracker.runs:
                            store.save(run, session)
                        record(store.path, f"{item.nodeid} (tracker {index})")
                    finally:
                        store.close()
    if outcomes:
        with (folder / "capture.jsonl").open("a", encoding="utf-8") as report:
            print(json.dumps([item.nodeid, outcomes]), file=report)
    return result
