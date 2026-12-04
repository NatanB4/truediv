"""Startup wait (A1): while the database denies writes, nothing accumulates, and the engine opens when it unlocks.

Count each attempt by object: connections, open transactions, engines, readers, threads, and database backups.
"""

from concurrent.futures import ThreadPoolExecutor
import gc
import logging
import queue
import sqlite3
import threading
from types import SimpleNamespace
import weakref

import pytest

from test_engine_start import main  # noqa: F401 - fixture for the real `main`
from truediv import db_backup, db_schema, engine as engine_module, engine_reading, engine_start
from truediv.db_trouble import Trouble
from truediv.store import RunStore

TRIES, LATE_TRIES = 12, 5  # building the engine every attempt is expensive: fewer iterations
LOCKS = {"reader": "BEGIN", "writer": "BEGIN IMMEDIATE", "exclusive": "BEGIN EXCLUSIVE"}
REAL_CONNECT = sqlite3.connect


class Connection(sqlite3.Connection):
    pass


class Reader:
    """Unique reader with real threads and no model."""

    describe = label_items = staticmethod(lambda *args: None)

    def __init__(self, *args):
        self.stop = threading.Event()
        self._pool = ThreadPoolExecutor(2, thread_name_prefix="unique-cnn")
        self._pool.submit(int).result()
        self.warmed = threading.Thread(target=int, name="unique-icons", daemon=True)
        self.prototypes = threading.Thread(target=self.stop.wait, name="unique-prototypes", daemon=True)
        for thread in (self.warmed, self.prototypes):
            thread.start()

    def update_prices(self, prices):
        pass


@pytest.fixture
def start(tmp_path, monkeypatch):
    """Real startup (via `main`), without actual waiting, counting objects still alive on each attempt."""
    opened, waiting = [], queue.Queue()
    path = tmp_path / "truediv.db"
    (tmp_path / "Client.txt").touch()
    RunStore(path).close()

    def connect(*args, **kw):
        made = REAL_CONNECT(*args, **{**kw, "timeout": 0, "factory": Connection})
        opened.append(weakref.ref(made))
        return made

    monkeypatch.setattr(sqlite3, "connect", connect)
    monkeypatch.setattr(engine_reading, "UniqueReader", Reader)
    monkeypatch.setattr(engine_reading, "MoneyReader", lambda arts: None)
    monkeypatch.setattr(engine_reading, "money_arts", lambda *args: [])
    monkeypatch.setattr(engine_reading, "BaseCatalog", lambda cache: None)
    monkeypatch.setattr(engine_module, "DB_BUSY_MS", 0)
    copies, engines, made_stores, before = [], [], [], set(threading.enumerate())
    store_init = RunStore.__init__

    def counted_store(self, *args):
        made_stores.append(weakref.ref(self))
        store_init(self, *args)

    monkeypatch.setattr(RunStore, "__init__", counted_store)
    assemble = engine_module.Engine._assemble

    def counted(self, *args, **kwargs):
        engines.append(weakref.ref(self))
        return assemble(self, *args, **kwargs)

    monkeypatch.setattr(engine_module.Engine, "_assemble", counted)

    def build():
        store = engine_start.open_store(path, copies)
        engine = None
        try:
            engine = engine_module.Engine(tmp_path / "Client.txt", tmp_path / "cache", tmp_path / "live", path, print,
                                          None, SimpleNamespace(items={}), tmp_path, store=store)
            return engine
        except BaseException:
            engine_start.discard(engine, store)
            raise

    def alive():
        connections = [found for found in (ref() for ref in opened) if found is not None]
        held = [found for found in (ref() for ref in made_stores) if found is not None]
        return {"connections": len(connections), "transactions": sum(usable(c) for c in connections),
                "engines": sum(ref() is not None for ref in engines), "stores": len(held),
                "readers": sum(isinstance(o, Reader) for o in gc.get_objects()),
                "threads": sum(t.name.startswith("unique-") and t not in before for t in threading.enumerate()),
                "copies": len(list((tmp_path / "backups").glob("*pre_migration*")))}

    def usable(connection):
        try:
            return connection.in_transaction
        except sqlite3.ProgrammingError:
            return False

    def run(free=lambda: None, tries=TRIES):
        """Start up and record live objects at each wait. `free()` releases the lock on wait number `tries`."""
        seen, count = [], [0]

        def sleep(_):
            count[0] += 1
            seen.append(alive())
            if count[0] >= tries:
                free()

        monkeypatch.setattr(engine_start, "WAIT_SECONDS", engine_start.CHECK_SECONDS)
        engine = engine_start.open_when_possible(build, waiting.put, queue.Queue(), sleep)
        return engine, seen

    return SimpleNamespace(run=run, path=path, engines=engines, sent=waiting, folder=tmp_path, alive=alive, copies=copies)


def hold(path, kind):
    """Another program holding the database lock."""
    other = REAL_CONNECT(path, isolation_level=None, timeout=0)
    other.execute(LOCKS[kind])
    other.execute("SELECT COUNT(*) FROM settings").fetchone()
    return other


def outdated(path):
    """Database from the previous app version, with data. Opening makes the `pre_migration` backup and migrates."""
    store = RunStore(path)
    store.set_setting("a", "b")
    store.db.execute(f"PRAGMA user_version = {db_schema.SCHEMA_VERSION - 1}")
    store.close()


@pytest.mark.parametrize("migrate", [False, True], ids=["current", "outdated"])
@pytest.mark.parametrize("kind", LOCKS)
def test_nothing_piles_up_while_another_program_holds_the_database(start, kind, migrate):
    if migrate:
        outdated(start.path)
    other = hold(start.path, kind)
    gc.collect()
    baseline = start.alive()

    def free():
        other.rollback()
        other.close()

    engine, seen = start.run(free)
    assert len(seen) == TRIES and all(now == baseline for now in seen)  # no connection, engine, backup, or thread
    assert len(start.engines) == 1  # the engine was built only after the database unlocked
    assert len(list((start.folder / "backups").glob("*"))) == migrate
    assert [start.sent.get_nowait()["type"] for _ in range(start.sent.qsize())] == ["db_wait", "log"]
    engine.store.set_setting("x", "1")
    engine._close_reader()
    engine.store.close()


@pytest.mark.parametrize("kind", LOCKS)
def test_engine_opens_at_the_first_try_after_the_other_program_lets_go(start, kind):
    other = hold(start.path, kind)

    def free():
        other.rollback()
        other.close()

    engine, seen = start.run(free, tries=3)
    assert len(seen) == 3 and engine.store.setting("nada") is None
    engine._close_reader()
    engine.store.close()


def _disk_full(*_args):
    raise sqlite3.OperationalError("database or disk is full")


def test_disk_full_leaves_before_the_engine_is_assembled(start, monkeypatch):
    gc.collect()
    baseline = start.alive()
    with monkeypatch.context() as full:
        full.setattr(engine_start, "prove_writable", _disk_full)
        with pytest.raises(sqlite3.OperationalError):
            start.run()
    gc.collect()
    assert start.alive() == baseline and not start.engines and start.sent.empty()
    engine, _ = start.run()
    engine._close_reader()
    engine.store.close()


def test_disk_full_after_the_proof_leaves_nothing_behind(start, monkeypatch):
    outdated(start.path)

    def step(subject, *_args):
        subject.store.db.execute("INSERT INTO settings VALUES ('meia', 'x')")
        _disk_full()

    with monkeypatch.context() as full:
        full.setattr(engine_module.Engine, "_open_sessions", step)
        with pytest.raises(sqlite3.OperationalError):
            start.run()
    gc.collect()
    now = start.alive()
    assert now["connections"] == now["transactions"] == now["threads"] == 0 and now["copies"] == 1 and start.sent.empty()
    engine, _ = start.run()
    assert engine.store.setting("meia") is None
    engine._close_reader()
    engine.store.close()


LATE = {"busy": "database is locked", "io": "disk I/O error"}


@pytest.mark.parametrize(("text", "where", "migrated"), [
    *[(LATE["busy"], where, migrated) for where in ("_open_league", "_open_sessions", "migrate") for migrated in (False, True)],
    (LATE["io"], "_open_sessions", True)])
def test_trouble_after_the_proof_does_not_pile_up_either(start, monkeypatch, text, where, migrated):
    """The database changes its mind between the probe and the engine being ready. Each attempt tears down what it built,
    and there is a single backup."""
    if migrated:
        outdated(start.path)
    broken = [True]
    owner = db_schema if where == "migrate" else engine_module.Engine
    real = getattr(owner, where)

    def step(subject, *args):
        if broken[0]:
            if where != "migrate":
                subject.store.db.execute("INSERT INTO settings VALUES ('meia', 'x')")  # leave the transaction open
            raise sqlite3.OperationalError(text)
        return real(subject, *args)

    monkeypatch.setattr(owner, where, step)
    engine, seen = start.run(lambda: broken.clear() or broken.append(False), LATE_TRIES)
    assert len(seen) == LATE_TRIES and seen[-1] == seen[1]  # the second attempt's count is the same as the last one's
    assert all(now["connections"] == now["transactions"] == now["threads"] == 0 for now in seen)
    assert all(now["engines"] <= 1 and now["readers"] <= 1 and now["stores"] <= 1 for now in seen)
    assert {now["copies"] for now in seen} == {int(migrated)}  # one per startup, rather than per attempt
    assert engine.store.setting("meia") is None  # anything the attempt did not commit was rolled back
    engine._close_reader()
    engine.store.close()


def test_one_copy_per_start_is_not_one_copy_forever(start):
    for count in (1, 2):  # two startups: each makes its own
        outdated(start.path)
        engine_start.open_store(start.path, []).close()
        assert len(list((start.folder / "backups").glob("*pre_migration*"))) == count


def test_real_start_makes_one_copy_however_many_tries_it_takes(tmp_path, main, monkeypatch):  # noqa: F811
    outdated(tmp_path / "truediv.db")
    real, tries = db_schema.migrate, []

    def busy(db, *args):
        tries.append(1)
        if len(tries) < 4:  # the lock arrives between backup and migration
            raise sqlite3.OperationalError("database is locked")
        return real(db, *args)

    monkeypatch.setattr(db_schema, "migrate", busy)
    monkeypatch.setattr(engine_module.Engine, "run", lambda self, desktop: None)
    code, lines = main('{"cmd": "state"}\n')  # without `quit`: waiting continues
    assert code == 0 and len(tries) == 4 and [line["type"] for line in lines].count("db_wait") == 1
    assert len(list((tmp_path / "backups").glob("*pre_migration*"))) == 1


def test_copy_of_the_start_that_was_removed_is_made_again(start):
    outdated(start.path)
    copies = []
    store = engine_start.open_store(start.path, copies)
    copies[0].unlink()
    assert store.backup().exists() and len(copies) == 2 and store.backup() == copies[1] and len(copies) == 2
    assert store.backup("daily").name.endswith("-daily.db")  # only the pre-migration backup has the limit
    store.close()


# The write probe
@pytest.mark.parametrize("kind", LOCKS)
def test_proof_fails_while_anyone_holds_the_database_and_leaves_nothing_behind(start, kind):
    other = hold(start.path, kind)
    before, baseline = start.path.read_bytes() if kind == "reader" else None, start.alive()
    for _ in range(5):
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            engine_start.prove_writable(start.path)
    assert start.alive() == baseline and (before is None or start.path.read_bytes() == before)
    other.rollback()
    other.close()
    engine_start.prove_writable(start.path)
    assert not list(start.folder.glob("truediv.db-*"))


def test_proof_really_writes_and_changes_no_data(start):
    """Only a real `COMMIT` detects full disk and missing permission: opening the transaction writes nothing."""
    store = RunStore(start.path)
    store.set_setting("a", "b")
    version, dump = db_schema.version(store.db), list(store.db.iterdump())
    store.close()
    counter = start.path.read_bytes()[24:28]
    engine_start.prove_writable(start.path)
    assert start.path.read_bytes()[24:28] != counter  # SQLite's write counter advanced
    store = RunStore(start.path)
    assert db_schema.version(store.db) == version and list(store.db.iterdump()) == dump
    store.close()


def test_proof_does_not_touch_the_database_of_a_newer_app(start):
    db = REAL_CONNECT(start.path)
    db.execute(f"PRAGMA user_version = {db_schema.SCHEMA_VERSION + 1}")
    db.commit()
    db.close()
    before = start.path.read_bytes()
    engine_start.prove_writable(start.path)
    assert start.path.read_bytes() == before
    with pytest.raises(db_schema.NewerSchemaError):
        engine_start.open_store(start.path)
    assert start.path.read_bytes() == before


def test_proof_creates_the_folder_of_a_first_start(tmp_path):
    engine_start.prove_writable(tmp_path / "nova" / "truediv.db")
    RunStore(tmp_path / "nova" / "truediv.db").close()
    assert not (tmp_path / "nova" / "backups").exists()  # no backup for an empty database


def test_read_only_database_is_waited_for_and_not_called_corrupt(start):
    start.path.chmod(0o444)
    try:
        with pytest.raises(sqlite3.Error) as error:
            engine_start.prove_writable(start.path)
    finally:
        start.path.chmod(0o666)
    assert engine_start.waits(error.value) is Trouble.UNAVAILABLE


# B5: lock appearing during pre-migration backup
def test_lock_during_the_copy_before_migrating_is_waited_for(start, monkeypatch):
    outdated(start.path)
    monkeypatch.setattr(db_backup, "LOCK_SECONDS", 0.2)
    monkeypatch.setattr(db_backup.copy_database, "__defaults__", (0.2, None))
    other, real = [], engine_start.prove_writable

    def prove(path):
        real(path)
        if not other:
            other.append(hold(path, "exclusive"))  # the lock arrives right after the probe

    monkeypatch.setattr(engine_start, "prove_writable", prove)
    pending = db_schema.pending
    monkeypatch.setattr(db_schema, "pending", lambda db: 1 if other and other[0] else pending(db))
    monkeypatch.setattr(db_schema, "has_data", lambda db: True)

    def free():
        other[0].rollback()
        other[0].close()
        other[0] = None

    engine, seen = start.run(free, tries=1)
    assert len(seen) == 1 and start.sent.get_nowait()["kind"] == Trouble.BUSY.value
    assert not list((start.folder / "backups").glob("*.partial"))
    engine._close_reader()
    engine.store.close()


def test_copy_that_is_not_made_for_any_other_reason_still_leaves():
    """A backup that fails verification means a damaged database. Waiting does not help."""
    assert engine_start.waits(db_backup.BackupError("cópia corrompida (integrity_check)")) is None
    assert engine_start.waits(db_backup.BackupBusy("banco travado por outro programa")) is Trouble.BUSY


# The engine that never finishes initialization
def test_engine_that_fails_to_assemble_closes_the_database_it_opened(tmp_path, monkeypatch):
    stores = []
    real = engine_start.open_store
    monkeypatch.setattr(engine_start, "open_store", lambda path: stores.append(real(path)) or stores[-1])

    def broken(self, *args):
        raise ValueError("defeito na montagem")

    monkeypatch.setattr(engine_module.Engine, "_open_sessions", broken)
    (tmp_path / "Client.txt").touch()
    with pytest.raises(ValueError, match="defeito na montagem"):
        engine_module.Engine(tmp_path / "Client.txt", tmp_path / "cache", tmp_path / "live", tmp_path / "truediv.db", print)
    with pytest.raises(sqlite3.ProgrammingError):
        stores[0].db.execute("SELECT 1")


def test_failure_after_the_engine_is_ready_closes_everything_too(tmp_path, main, monkeypatch):  # noqa: F811
    engines, real = [], engine_module.Engine
    monkeypatch.setattr(engine_module, "Engine", lambda *args, **kw: engines.append(real(*args, **kw)) or engines[-1])

    def broken(*args):
        raise RuntimeError("defeito no envio")

    monkeypatch.setattr(engine_module.label_bridge, "make_uploader", broken)
    with pytest.raises(RuntimeError, match="defeito no envio"):
        main()
    with pytest.raises(sqlite3.ProgrammingError):
        engines[0].store.db.execute("SELECT 1")


def test_what_the_opening_of_the_database_warns_reaches_the_log(tmp_path, main, monkeypatch):  # noqa: F811
    real = RunStore.__init__

    def opened(self, path):
        real(self, path)
        logging.getLogger("truediv.store").warning("mapas com custo inválido")

    got = []
    monkeypatch.setattr(RunStore, "__init__", opened)
    monkeypatch.setattr(engine_module.Engine, "run", lambda self, desktop: got.extend(
        self.background_logs.get_nowait() for _ in range(self.background_logs.qsize())))
    assert main()[0] == 0
    assert "truediv.store: mapas com custo inválido" in got
