"""Database backups from the dashboard (W2): list, back up now, and restore through the engine, with db_backup functions."""

from contextlib import closing
from datetime import datetime, timedelta, timezone
import os
import queue
import sqlite3

import pytest

from truediv import db_backup, db_recovery
from truediv.confidence import confidence
from truediv.db_schema import SCHEMA_VERSION
from truediv.engine import Engine
from truediv.engine_backups import RESTART_EXIT, BackupMixin
from truediv.engine_commands import CommandsMixin
from truediv.payloads import Payloads
from truediv.price_reliability import PriceReliability
from truediv.quotes import describe, stamped
from truediv.runs import Run, Stack
from truediv.store import RunStore

T0 = datetime(2026, 11, 27, 10, 0, tzinfo=timezone.utc)
BACKUP_ID = "f7b65064-1e42-462e-851c-6cb28a5ab007"


class FakeEngine(CommandsMixin, BackupMixin):
    def __init__(self, path):
        self.store = RunStore(path)
        self.emitted = []
        self.commands = queue.Queue()

    def emit(self, message):
        self.emitted.append(message)

    def log(self, message, *, show=True):
        pass

    def send(self, **message):
        self.commands.put(message)
        return self._handle_commands()


def _run(store, seed):
    store.save(Run(seed, "MapPit", seed, T0 + timedelta(minutes=seed), loot={"chaos": Stack(seed, 0.1)}))


def _seeds(path):
    with sqlite3.connect(path) as db:
        return sorted(row[0] for row in db.execute("SELECT seed FROM runs"))


def test_list_and_backup_now(tmp_path):
    engine = FakeEngine(tmp_path / "truediv.db")
    _run(engine.store, 1)
    assert engine.send(cmd="backups") is False
    assert engine.emitted[-1] == {"type": "backups", "items": [], "schema": SCHEMA_VERSION}
    engine.send(cmd="backup_now", backup_id=BACKUP_ID)
    notice, listing = engine.emitted[-2:]
    assert notice["type"] == "notice" and notice["message"].startswith("Cópia feita: truediv-")
    assert notice["backup_id"] == BACKUP_ID
    assert listing["backup_id"] == BACKUP_ID
    (item,) = listing["items"]
    assert item["kind"] == "manual" and item["schema"] == SCHEMA_VERSION and item["restorable"] and item["size"] > 0


def test_backup_rejection_before_copy_identifies_the_request(tmp_path):
    engine = FakeEngine(tmp_path / "truediv.db")
    engine._probe_write = lambda: False
    try:
        engine.send(cmd="backup_now", backup_id=BACKUP_ID)
        (error,) = engine.emitted
        assert (error["type"], error["cmd"], error["backup_id"]) == ("error", "backup_now", BACKUP_ID)
        assert db_backup.list_backups(db_backup.folder_for(engine.store.path)) == []
    finally:
        engine.store.close()


def test_restore_swaps_the_database_keeps_the_current_one_and_asks_for_restart(tmp_path):
    path = tmp_path / "truediv.db"
    engine = FakeEngine(path)
    _run(engine.store, 1)
    engine.send(cmd="backup_now")
    name = engine.emitted[-1]["items"][0]["name"]
    _run(engine.store, 2)  # after the backup: gone on restore but kept in the "before restoring" backup

    assert engine.send(cmd="backup_restore", name=name, confirm=True) is True  # the engine exits
    assert engine.exit_code == RESTART_EXIT
    done = engine.emitted[-1]
    assert done["type"] == "backup_restored" and done["name"] == name and "pre_restore" in done["saved"]
    chosen_at = datetime.strptime(name.removeprefix("truediv-").removesuffix("-manual.db"), "%Y%m%d-%H%M%S")
    assert done["params"]["at"] == chosen_at.astimezone().isoformat()
    assert f"cópia de {chosen_at:%d/%m %H:%M}." in done["message"]
    assert _seeds(path) == [1]
    saved = db_backup.folder_for(path) / done["saved"]
    assert _seeds(saved) == [1, 2]


@pytest.mark.parametrize(("source", "unit"), [("ninja", 4), ("catalog", 2)])
def test_restore_revalidates_the_old_confirmation_against_the_current_quote(tmp_path, source, unit):
    path = tmp_path / "truediv.db"
    league, first, second = "Test League", "chaos", "alchemy"
    loot = {first: stamped(1, 2, "ninja", range_unknown=True), second: stamped(1, 3, "ninja", range_unknown=True)}
    market = {(league, item): stack.lots[0] for item, stack in loot.items()}
    with closing(RunStore(path)) as initial:
        service = initial.db.level.reliability = PriceReliability(initial, market.get)
        run = Run(1, "MapPit", 1, T0, T0, loot=loot, league=league)
        initial.save(run)
        for item, stack in loot.items():
            quote = {"league": league, "item_id": item, "source": "ninja", "unit": stack.lots[0].unit}
            assert service.handle("price_confirm", quote)["type"] == "price_reliability"

    # The old copy was captured after shutdown, while both approvals were still valid.
    with closing(sqlite3.connect(path)) as db:
        chosen = db_backup.backup(db, db_backup.folder_for(path), "manual")

    engine = FakeEngine(path)
    try:
        engine.payloads = Payloads(None)
        engine.payloads.attach_price_reliability(engine.store, market.get)
        service = engine.payloads.price_reliability
        market[league, first] = stamped(1, unit, source, range_unknown=True).lots[0]
        service.observe(league)
        assert service.confirmed(league, first) is None
        assert engine.send(cmd="backup_restore", name=chosen.name, confirm=True)
        assert engine.emitted[-1]["type"] == "backup_restored"
    finally:
        engine.store.close()

    with closing(RunStore(path)) as restored:
        service = restored.db.level.reliability = PriceReliability(restored, market.get)
        # The restore itself must have checked the quote already, before the restarted engine observes prices.
        assert confidence([describe(loot[first], service.confirmed(league, first))])["level"] == "approx"
        assert service.confirmed(league, second) == ("ninja", 3)
        market[league, first] = loot[first].lots[0]
        service.observe(league)
        assert service.confirmed(league, first) is None


@pytest.mark.parametrize("recover_missing_db", [False, True])
def test_restore_without_a_quote_book_suspends_confirmation_until_it_can_be_checked(tmp_path, recover_missing_db):
    path = tmp_path / "truediv.db"
    scope = "Test League", "chaos"
    quote = stamped(1, 2, "ninja", range_unknown=True).lots[0]
    market = {scope: quote}
    with closing(RunStore(path)) as initial:
        service = initial.db.level.reliability = PriceReliability(initial, market.get)
        message = {"league": scope[0], "item_id": scope[1], "source": quote.source, "unit": quote.unit}
        assert service.handle("price_confirm", message)["type"] == "price_reliability"
    with closing(sqlite3.connect(path)) as db:
        chosen = db_backup.backup(db, db_backup.folder_for(path), "manual")

    if recover_missing_db:
        path.rename(tmp_path / "earlier.db")
        db_recovery.restore(path, chosen.name)
    else:
        db_backup.restore(path, chosen)

    with closing(RunStore(path)) as restored:
        service = restored.db.level.reliability = PriceReliability(restored, market.get)
        assert not service.confirmed(*scope)
        service.observe(scope[0])
        assert service.confirmed(*scope) == (quote.source, quote.unit)


def test_demo_backup_restore_sends_an_iso_date_with_timezone(tmp_path, capsys):
    import json

    from truediv.demo import DemoBackups

    path = tmp_path / "truediv.db"
    with closing(RunStore(path)) as store:
        demo = DemoBackups(store)
        chosen = db_backup.list_backups(db_backup.folder_for(path))[0]
        demo.handle("backup_restore", {"name": chosen.path.name, "confirm": True})
    reply = json.loads(capsys.readouterr().out)
    assert reply["params"]["at"] == chosen.at.astimezone().isoformat()
    assert f"cópia de {chosen.at:%d/%m %H:%M}." in reply["message"]


def test_restore_needs_confirmation_and_a_listed_name(tmp_path):
    path = tmp_path / "truediv.db"
    engine = FakeEngine(path)
    _run(engine.store, 1)
    engine.send(cmd="backup_now")
    name = engine.emitted[-1]["items"][0]["name"]
    outside = tmp_path / "outro.db"
    outside.write_bytes(path.read_bytes())
    for message in ({"name": name}, {"name": name, "confirm": "sim"}, {"name": str(outside), "confirm": True},
                    {"name": "../truediv.db", "confirm": True}):
        assert engine.send(cmd="backup_restore", **message) is False
        assert engine.emitted[-1]["type"] == "error"
    assert engine.exit_code == 0
    _run(engine.store, 2)  # the database remains open and continues writing
    assert _seeds(path) == [1, 2]


def test_listing_does_not_keep_backup_files_open(tmp_path):
    """On Windows, an open file cannot be deleted: list (schema version), then rotate daily backups."""
    path = tmp_path / "truediv.db"
    engine = FakeEngine(path)
    folder = db_backup.folder_for(path)
    now = datetime.now()
    for minutes in (2, 3):  # two daily backups on the same day: rotation keeps only that day's latest
        db_backup.backup(engine.store.db, folder, "daily", (now - timedelta(days=3)).replace(hour=9, minute=minutes))
    engine.send(cmd="backups")
    engine.send(cmd="backup_now")
    assert engine.emitted[-2]["type"] == "notice"
    assert db_backup.daily(engine.store.db, folder, now) is not None
    assert sorted(b.kind for b in db_backup.list_backups(folder)) == ["daily", "daily", "manual"]


def test_restore_rechecks_even_if_the_list_cache_still_matches(tmp_path):
    """If the data changes without changing size or mtime, only the new check detects damage."""
    path = tmp_path / "truediv.db"
    engine = FakeEngine(path)
    _run(engine.store, 1)
    made = db_backup.backup(engine.store.db, db_backup.folder_for(path), "daily")
    try:
        engine.send(cmd="backups")
        assert engine.emitted[-1]["items"][0]["restorable"] is True
        stat = made.stat()
        with made.open("r+b") as stream:
            stream.write(b"lixo")
        os.utime(made, ns=(stat.st_atime_ns, stat.st_mtime_ns))

        assert engine.send(cmd="backup_restore", name=made.name, confirm=True) is False
        assert engine.exit_code == 0
        assert engine.emitted[-1] == {
            "type": "error", "cmd": "backup_restore", "backup_name": made.name,
            "code": "engine.backup.damaged", "params": {}, "message": "Cópia danificada: não dá para restaurar.",
        }
        engine.send(cmd="backups")
        assert engine.emitted[-1]["items"][0]["restorable"] is False
        _run(engine.store, 2)
        assert _seeds(path) == [1, 2]
    finally:
        engine.store.close()


def test_listing_rechecks_only_changed_copies_and_keeps_them(tmp_path, monkeypatch):
    engine = FakeEngine(tmp_path / "truediv.db")
    folder = db_backup.folder_for(engine.store.path)
    try:
        good = db_backup.backup(engine.store.db, folder, "daily")
        damaged = folder / good.name.replace("daily", "manual")
        damaged.write_bytes(b"")
        newer = db_backup.backup(engine.store.db, folder, "pre_migration")
        with closing(sqlite3.connect(newer)) as db:
            db.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")

        seen = []
        check = db_backup._check

        def count(path, *args):
            seen.append(path)
            return check(path, *args)

        monkeypatch.setattr(db_backup, "_check", count)
        engine.send(cmd="backups")
        first = engine.emitted[-1]
        items = {item["name"]: item for item in first["items"]}
        assert items[good.name]["restorable"] is True
        assert items[damaged.name]["reason"] == "Cópia danificada: não dá para restaurar."
        assert items[damaged.name]["reason_message"] == {
            "code": "engine.backup.damaged", "params": {}, "message": items[damaged.name]["reason"],
        }
        assert items[newer.name]["restorable"] is False
        assert "versão mais nova" in items[newer.name]["reason"]
        engine.send(cmd="backups")
        assert engine.emitted[-1] == first
        assert sorted(seen) == sorted([damaged, good, newer])

        stat = good.stat()
        os.utime(good, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
        stat = damaged.stat()
        damaged.write_bytes(b"lixo")
        os.utime(damaged, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        engine.send(cmd="backups")
        assert sorted(seen[3:]) == sorted([damaged, good])
        assert set(folder.iterdir()) == {good, damaged, newer}
    finally:
        engine.store.close()


def test_restore_refuses_a_concurrent_change_with_the_original_reason(tmp_path, monkeypatch):
    path = tmp_path / "truediv.db"
    engine = FakeEngine(path)
    _run(engine.store, 1)
    engine.send(cmd="backup_now")
    name = engine.emitted[-1]["items"][0]["name"]
    _run(engine.store, 2)
    stage = db_backup._stage

    def stage_with_concurrent_write(*args):
        stage(*args)
        with closing(sqlite3.connect(path)) as other, other:
            other.execute("CREATE TABLE synthetic (value)")

    monkeypatch.setattr(db_backup, "_stage", stage_with_concurrent_write)
    assert engine.send(cmd="backup_restore", name=name, confirm=True) is True
    assert engine.emitted[-1] == {
        "type": "error", "cmd": "backup_restore",
        "code": "engine.backup.restore_changed", "params": {},
        "message": f"Restauração não feita: {db_backup.CHANGED}. O banco atual ficou como estava.",
    }
    assert _seeds(path) == [1, 2]


@pytest.mark.parametrize(("error_type", "code", "message"), [
    (PermissionError, "engine.backup.restore_apply_failed", "Restauração não feita: não foi possível aplicar a cópia. O banco atual ficou como estava."),
    (RuntimeError, "engine.backup.restore_restarting", "A restauração falhou. O motor está reiniciando; confira as cópias."),
])
def test_restore_failure_keeps_internal_details_in_the_log(tmp_path, monkeypatch, error_type, code, message):
    path = tmp_path / "truediv.db"
    engine = FakeEngine(path)
    engine.log_path = tmp_path / "truediv.log"
    engine.log = Engine.log.__get__(engine)
    engine._write_log = Engine._write_log.__get__(engine)
    _run(engine.store, 1)
    engine.send(cmd="backup_now")
    name = engine.emitted[-1]["items"][0]["name"]
    _run(engine.store, 2)
    private = tmp_path / "caminho-sintetico.db"

    def fail_stage(*_):
        if error_type is PermissionError:
            raise PermissionError(13, "Acesso negado", str(private))
        raise RuntimeError(str(private))

    monkeypatch.setattr(db_backup, "_stage", fail_stage)
    emitted = len(engine.emitted)
    assert engine.send(cmd="backup_restore", name=name, confirm=True) is True
    assert engine.exit_code == RESTART_EXIT
    assert _seeds(path) == [1, 2]
    logged = engine.log_path.read_text(encoding="utf-8")
    assert private.name in logged and error_type.__name__ in logged and "Traceback" in logged
    assert engine.emitted[emitted:] == [{"type": "error", "cmd": "backup_restore", "code": code, "params": {}, "message": message}]


def test_corrupt_backup_with_readable_schema_is_not_offered_for_restore(tmp_path):
    path = tmp_path / "truediv.db"
    engine = FakeEngine(path)
    try:
        _run(engine.store, 1)
        db = engine.store.db
        db.execute("CREATE TABLE synthetic (value)")
        db.commit()
        page = db.execute("SELECT rootpage FROM sqlite_schema WHERE name = 'synthetic'").fetchone()[0]
        size = db.execute("PRAGMA page_size").fetchone()[0]
        copy = db_backup.backup(db, db_backup.folder_for(path), "daily")
        with copy.open("r+b") as stream:
            stream.seek((page - 1) * size)
            stream.write(b"\x00")

        engine.send(cmd="backups")
        (item,) = engine.emitted[-1]["items"]
        assert item["schema"] == SCHEMA_VERSION
        assert item["reason"] == "Cópia danificada: não dá para restaurar."
        restart = engine.send(cmd="backup_restore", name=copy.name, confirm=True)
        assert engine.emitted[-1]["type"] == "error"
        assert (item["restorable"], restart, engine.exit_code) == (False, False, 0)
        _run(engine.store, 2)
        assert _seeds(path) == [1, 2]
    finally:
        engine.store.close()
