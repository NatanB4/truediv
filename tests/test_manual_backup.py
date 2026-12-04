"""On-demand backup from the UI and CLI, with its own retention."""

from contextlib import closing
from datetime import datetime, timedelta
import errno
import os
import sqlite3

import pytest

from test_engine_backups import FakeEngine, _run, _seeds
from truediv import db_backup, db_recovery
from truediv import engine_backups
from truediv.store import RunStore

NOW = datetime(2026, 11, 27, 12, 0, 0)


@pytest.fixture
def engine(tmp_path):
    made = FakeEngine(tmp_path / "truediv.db")
    _run(made.store, 1)
    yield made
    made.store.db.close()


def _folder(engine):
    return db_backup.folder_for(engine.store.path)


def _names(folder):
    return sorted(path.name for path in folder.iterdir())


def _copy_now(engine):
    engine.emitted.clear()
    engine.send(cmd="backup_now")
    return engine.emitted


def test_second_copy_of_the_day_keeps_the_first_with_the_maps(engine):
    assert _copy_now(engine)[0]["type"] == "notice"
    engine.store.db.execute("DELETE FROM runs")
    engine.store.db.commit()
    listing = _copy_now(engine)[-1]
    assert sorted(_seeds(_folder(engine) / item["name"]) for item in listing["items"]) == [[], [1]]
    assert [item["kind"] for item in listing["items"]] == ["manual", "manual"]


def test_rapid_requests_keep_the_original_until_the_window_expires(engine, monkeypatch):
    now = 100.0
    monkeypatch.setattr(engine_backups, "monotonic", lambda: now)
    first = _copy_now(engine)[-1]["items"][0]["name"]
    for _ in range(30):
        now += 0.25
        notice, listing = _copy_now(engine)
        assert notice["message"] == f"Cópia feita há instantes: {first}."
        assert [item["name"] for item in listing["items"]] == [first]

    now = 110.0
    assert len(_copy_now(engine)[-1]["items"]) == 2
    assert (_folder(engine) / first).exists()


def test_commit_from_another_connection_allows_a_new_copy(engine):
    first = _copy_now(engine)[-1]["items"][0]["name"]
    with closing(sqlite3.connect(engine.store.path)) as writer:
        writer.execute("DELETE FROM runs")
        writer.commit()
    notice, listing = _copy_now(engine)
    assert notice["message"].startswith("Cópia feita:")
    assert sorted(_seeds(_folder(engine) / item["name"]) for item in listing["items"]) == [[], [1]]
    assert (_folder(engine) / first).exists()


def test_deleted_copy_is_made_again(engine):
    first = _copy_now(engine)[-1]["items"][0]["name"]
    (_folder(engine) / first).unlink()
    notice, listing = _copy_now(engine)
    assert notice["message"].startswith("Cópia feita:")
    assert len(listing["items"]) == 1


def test_old_copies_stay_listed_restorable_and_untouched(engine):
    """Old format (on-demand backup stored as `daily`), with two from the same day and above the limit for all types."""
    folder, today = _folder(engine), datetime.now()
    folder.mkdir()
    for days in range(1, db_backup.KEEP_DAILY + 10):
        for kind in ("daily", "pre_migration", "pre_restore"):
            for hour in (1, 2):
                at = (today - timedelta(days=days)).replace(hour=hour)
                source = sqlite3.connect(folder / f"truediv-{at:%Y%m%d-%H%M%S}-{kind}.db")
                source.execute(f"PRAGMA user_version = {days % 2}")
                source.close()
    other = folder / "truediv-20261127-213000-set_aside-corrupt.db"
    other.write_bytes(b"x")
    before = _names(folder)
    for seed in range(2, 5):
        _run(engine.store, seed)
        listing = _copy_now(engine)[-1]
    assert set(before) < set(_names(folder)) and len(_names(folder)) == len(before) + 3
    by_name = {item["name"]: item for item in listing["items"]}
    assert all(by_name[name]["restorable"] for name in before if name != other.name)


def test_sixty_manual_copies_are_bounded_after_each_request(engine, monkeypatch):
    class FrozenClock(datetime):
        @classmethod
        def now(cls):
            return NOW

    folder, db = _folder(engine), engine.store.db
    daily = db_backup.daily(db, folder, NOW)
    monkeypatch.setattr(db_backup, "datetime", FrozenClock)
    sizes = []
    for seed in range(2, 62):
        _run(engine.store, seed)
        notice, listing = _copy_now(engine)
        assert notice["type"] == "notice"
        sizes.append(sum(item["kind"] == "manual" for item in listing["items"]))

    assert sizes == [min(n, 20) for n in range(1, 61)]
    manuals = [b.path for b in db_backup.list_backups(folder) if b.kind == "manual"]
    assert sorted(_seeds(path)[-1] for path in manuals) == list(range(42, 62))
    assert daily.exists() and _seeds(daily) == [1]
    assert db_backup.daily(db, folder, NOW + timedelta(days=1)).exists()


def test_manual_copy_does_not_replace_nor_block_the_daily_one(engine):
    folder = _folder(engine)
    _copy_now(engine)
    assert db_backup.daily(engine.store.db, folder) is not None  # the on-demand backup does not count as the daily one
    assert db_backup.daily(engine.store.db, folder) is None
    _copy_now(engine)
    assert sorted(b.kind for b in db_backup.list_backups(folder)) == ["daily", "manual"]


def test_daily_rotation_keeps_the_20_newest_manual_copies_whatever_the_day(tmp_path):
    folder, total = tmp_path, 23
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE example (value INTEGER)")
        content = db.serialize()
    for n in reversed(range(total)):  # all from the same day: one per day applies only to daily backups
        (folder / f"truediv-{NOW - timedelta(minutes=n):%Y%m%d-%H%M%S}-manual.db").write_bytes(content)
    for n in reversed(range(8)):
        (folder / f"truediv-{NOW - timedelta(days=n):%Y%m%d-%H%M%S}-daily.db").write_bytes(content)
        (folder / f"truediv-{NOW - timedelta(days=n):%Y%m%d-%H%M%S}-pre_restore.db").write_bytes(content)
    removed = db_backup.rotate(folder, NOW)
    kept = [b.at for b in db_backup.list_backups(folder) if b.kind == "manual"]
    assert kept == [NOW - timedelta(minutes=n) for n in range(20)]
    assert sorted(path.name.rsplit("-", 1)[1] for path in removed) == ["manual.db"] * 3 + ["pre_restore.db"] * 3


PAST, FUTURE = NOW - timedelta(days=4000), NOW + timedelta(days=4000)


def _aged(folder, kind, at, total):
    """Backups of `kind`, one per day up to `at`, with file timestamp equal to filename time (clock when created)."""
    folder.mkdir(exist_ok=True)
    for day in (at - timedelta(days=n) for n in range(total)):
        path = folder / f"truediv-{day:%Y%m%d-%H%M%S}-{kind}.db"
        path.write_bytes(b"x")
        os.utime(path, (day.timestamp(), day.timestamp()))


@pytest.mark.parametrize("clock", [PAST, NOW, FUTURE])
@pytest.mark.parametrize("at", [PAST, NOW, FUTURE])
@pytest.mark.parametrize("kind", ["daily", "manual"])
def test_rotation_never_deletes_the_copies_just_made_whatever_the_clock(engine, kind, at, clock):
    """Folder full of backups from a different time (`at`), two new `kind` backups with the clock at `clock`, and a daily
    backup afterward at any clock time: keep the new ones. With a changed clock they do not have the newest filenames."""
    folder, db = _folder(engine), engine.store.db
    for other in ("daily", "manual"):
        _aged(folder, other, at - timedelta(days=1), 60)
    made = [db_backup.backup(db, folder, kind, clock + timedelta(days=n)) for n in range(2)]
    for when in (PAST, NOW, FUTURE):  # the clock changes again before each daily backup
        made.append(db_backup.daily(db, folder, when + timedelta(days=3)))
        assert all(path.exists() for path in made)
        assert made[-1] is not None


def test_rotation_by_creation_keeps_the_ceiling_when_the_clock_goes_back(engine):
    """The clock went backward: keep the last 20 created."""
    folder, db = _folder(engine), engine.store.db
    _aged(folder, "manual", FUTURE, 30)
    made = [db_backup.backup(db, folder, "manual", NOW + timedelta(minutes=n)) for n in range(25)]
    assert {b.path for b in db_backup.list_backups(folder)} == set(made[5:])


def test_each_copy_is_marked_as_made_after_the_others(engine, monkeypatch):
    """The file timestamp records backup creation order, even with the previous file timestamp in the future."""
    folder, db = _folder(engine), engine.store.db
    first = db_backup.backup(db, folder, "manual", NOW)
    ahead = first.stat().st_mtime_ns + 10**9 * 86400 * 400
    os.utime(first, ns=(ahead, ahead))
    made = [first] + [db_backup.backup(db, folder, kind, at) for kind, at in (
        ("daily", NOW), ("manual", PAST), ("pre_restore", FUTURE), ("manual", NOW), ("daily", PAST))]
    times = [path.stat().st_mtime_ns for path in made]
    assert times == sorted(set(times)) and times[-1] - times[0] < 20 * 10**9
    monkeypatch.setattr(db_backup.os, "utime", lambda *_a, **_kw: (_ for _ in ()).throw(PermissionError("negado")))
    assert db_backup.backup(db, folder, "manual", NOW + timedelta(days=1)).exists()  # the backup still counts without the marker


class _Full:
    """Database whose backup runs out of disk space partway through (partial file already exists)."""

    def __init__(self, db):
        self.db = db

    def __getattr__(self, name):
        return getattr(self.db, name)

    def backup(self, target, **_options):
        self.db.backup(target)
        raise sqlite3.OperationalError("database or disk is full")


def test_failure_in_the_middle_keeps_every_copy(engine, monkeypatch):
    folder = _folder(engine)
    _copy_now(engine)
    for n in range(1, 10):
        db_backup.backup(engine.store.db, folder, "daily", NOW - timedelta(minutes=n))
    _run(engine.store, 2)  # the next attempts need another backup
    before = {path.name: path.read_bytes() for path in folder.iterdir()}
    real = engine.store
    monkeypatch.setattr(engine, "store", type("S", (), {"db": _Full(real.db), "path": real.path})())
    first = _copy_now(engine)
    assert first[0]["type"] == "error" and len(first[-1]["items"]) == len(before)
    assert first[0]["message"] == "Não foi possível fazer a cópia agora. Confira o espaço em disco."
    monkeypatch.setattr(engine, "store", real)

    def fail(error):
        def raise_it(*_args):
            raise error
        return raise_it

    for where, name, error in ((db_backup, "_check", db_backup.BackupError("cópia corrompida")),
                               (db_backup.os, "replace", PermissionError("preso"))):
        with monkeypatch.context() as patch:
            patch.setattr(where, name, fail(error))
            assert _copy_now(engine)[0]["type"] == "error"
    assert {path.name: path.read_bytes() for path in folder.iterdir()} == before


def test_manual_copy_is_restorable_by_name_and_by_the_recovery(engine):
    path, folder = engine.store.path, _folder(engine)
    made = db_backup.backup(engine.store.db, folder, "manual", NOW)
    assert [b.path for b in db_recovery.restorable(path)] == [made]
    _run(engine.store, 2)
    engine.send(cmd="backup_restore", name=made.name, confirm=True)
    assert engine.emitted[-1]["type"] == "backup_restored" and _seeds(path) == [1]
    assert made.exists()


def test_manual_backup_with_inaccessible_folder_does_not_blame_disk_space(engine, monkeypatch):
    folder = _folder(engine)
    mkdir = type(folder).mkdir

    def denied(path, *args, **kwargs):
        if path == folder:
            raise PermissionError(errno.EACCES, "detalhe interno de teste", str(path))
        return mkdir(path, *args, **kwargs)

    monkeypatch.setattr(type(folder), "mkdir", denied)
    error, listing = _copy_now(engine)
    assert error["type"] == "error"
    assert error["message"] == "Não foi possível fazer a cópia agora."
    assert listing["items"] == [] and not folder.exists()


def test_cli_backup_caps_manual_copies_and_keeps_daily_copies(tmp_path, capsys):
    path = tmp_path / "truediv.db"
    store = RunStore(path)
    _run(store, 1)
    folder = db_backup.folder_for(path)
    dailies = [db_backup.backup(store.db, folder, "daily", NOW - timedelta(days=n)) for n in (1, 2)]
    store.close()
    for _ in range(21):
        assert db_backup.main(["--db", str(path), "backup"]) == 0
    copies = db_backup.list_backups(folder)
    assert len(copies) == 22 and {b.path for b in copies if b.kind == "daily"} == set(dailies)
    assert "-manual.db" in capsys.readouterr().out


@pytest.mark.parametrize("kind", ["os", "sqlite"])
def test_cli_backup_reports_lack_of_space(tmp_path, capsys, monkeypatch, kind):
    path = tmp_path / "truediv.db"
    RunStore(path).close()

    def full(_fd):
        if kind == "os":
            raise OSError(errno.ENOSPC, "erro de gravação interno")
        error = sqlite3.OperationalError("erro de gravação interno")
        error.sqlite_errorname = "SQLITE_FULL"
        raise error

    monkeypatch.setattr(db_backup.os, "fsync", full)
    assert db_backup.main(["--db", str(path), "backup"]) == 1
    captured = capsys.readouterr()
    assert captured.out.strip() == "Não foi possível fazer a cópia agora. Confira o espaço em disco."
    assert captured.err == ""


def test_cli_backup_with_missing_parent_reports_generic_failure(tmp_path, capsys):
    path = tmp_path / "inexistente" / "x.db"
    assert db_backup.main(["--db", str(path), "backup"]) == 1
    captured = capsys.readouterr()
    assert captured.out.strip() == "Não foi possível fazer a cópia agora."
    assert captured.err == "" and not path.parent.exists()


def test_cli_backup_with_locked_database_reports_busy(tmp_path, capsys):
    path = tmp_path / "x.db"
    with closing(sqlite3.connect(path)) as holder:
        holder.execute("CREATE TABLE example (value INTEGER)")
        holder.execute("BEGIN EXCLUSIVE")
        assert db_backup.main(["--db", str(path), "backup"]) == 1
    captured = capsys.readouterr()
    assert captured.out.strip() == "Não foi possível fazer a cópia agora: banco travado por outro programa."
    assert captured.err == ""


def test_app_backup_reports_generic_failure_and_logs_its_traceback(engine, monkeypatch, caplog):
    error = PermissionError("causa interna da cópia manual")

    def denied(_fd):
        raise error

    monkeypatch.setattr(db_backup.os, "fsync", denied)
    notice = _copy_now(engine)[0]
    assert notice["type"] == "error" and notice["message"] == "Não foi possível fazer a cópia agora."
    records = [record for record in caplog.records if record.exc_info]
    assert len(records) == 1 and records[0].exc_info[2] is not None
    assert records[0].exc_info[1].__cause__ is error
