"""Engine startup and exit: missing catalog (engine QA M1), database temporarily inaccessible, startup error, and shutdown."""

import contextlib
import json
import queue
import sqlite3
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from test_engine_capture import T0
from test_late_read import CACHE, GH, GW
from truediv import db_backup, db_recovery, engine as engine_module, engine_start
from truediv.contracts import SnapshotResult
from truediv.db_trouble import Trouble
from truediv.engine_catalog import CATALOG_OFF, PROBLEMS, CatalogProblem
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.read_quality import Quality
from truediv.runs import Stack
from truediv.store import RunStore

BROKEN = {"cut": b'{"snapshot": {"league": "x"}, "items": [', "list": b"[]", "empty_object": b"{}", "zeros": b"\0" * 64,
          "no_items": b'{"snapshot": {"league": "x", "fetched_at": "", "exalted_per_divine": 1, "source": "x"}, "items": []}',
          "bad_row": b'{"snapshot": {"league": "x", "fetched_at": "", "exalted_per_divine": 1, "source": "x"}, "items": [{}]}',
          "empty": b""}


def open_engine(tmp_path, cache):
    log = tmp_path / "Client.txt"
    log.touch()
    sent = []
    engine = engine_module.Engine(log, cache, tmp_path / "live", tmp_path / "truediv.db", sent.append)
    engine.sent = sent
    return engine


def run_once(engine, monkeypatch):
    """One pass through the real loop, up to `quit`."""
    monkeypatch.setattr(engine_module.time, "sleep", lambda seconds: engine.commands.put({"cmd": "quit"}))
    engine.run(SimpleNamespace())


def log_text(tmp_path):
    return (tmp_path / "truediv.log").read_text(encoding="utf-8")


# M1: missing catalog
def test_engine_without_a_catalog_starts_degraded_and_says_so(tmp_path, monkeypatch):
    engine = open_engine(tmp_path, tmp_path / "cache")  # the folder does not even exist
    run_once(engine, monkeypatch)
    state = [m for m in engine.sent if m["type"] == "state"][-1]
    assert state["health"]["catalog"] == {
        "ok": False, "problem": "missing",
        "code": "engine.catalog.missing", "params": {},
        "message": PROBLEMS[CatalogProblem.MISSING]
    }
    assert state["message"] == PROBLEMS[CatalogProblem.MISSING]  # startup messages do not obscure the warning
    assert "Catálogo de itens fora do ar (missing): FileNotFoundError" in log_text(tmp_path)
    assert "Traceback" in log_text(tmp_path)
    assert not any(m["type"] == "error" for m in engine.sent)
    engine.store.close()


@pytest.mark.parametrize("content", BROKEN.values(), ids=BROKEN.keys())
def test_catalog_that_does_not_read_is_set_aside_and_the_next_opening_is_whole_again(tmp_path, monkeypatch, content):
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "catalog.json").write_bytes(content)
    engine = open_engine(tmp_path, cache)
    run_once(engine, monkeypatch)
    assert engine.catalog_problem is CatalogProblem.BROKEN and engine.catalog.items() == []
    engine.store.close()
    aside, = cache.glob("catalog-broken-*.json")
    assert aside.read_bytes() == content and not (cache / "catalog.json").exists()  # set aside, never deleted
    (cache / "catalog.json").write_bytes((CACHE / "catalog.json").read_bytes())  # the seed rebuilds what's missing
    again = open_engine(tmp_path, cache)
    assert again.catalog_problem is None and again.catalog.items()
    assert again._catalog_state() == {"ok": True, "problem": None, "message": None} and aside.exists()
    again.store.close()


def test_catalog_that_only_did_not_open_now_stays_where_it_is(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    cache.mkdir()
    content = (CACHE / "catalog.json").read_bytes()
    (cache / "catalog.json").write_bytes(content)
    real = type(cache).read_bytes

    def denied(self):
        if self.name == "catalog.json":
            raise PermissionError("bloqueado pelo antivírus")
        return real(self)

    monkeypatch.setattr(type(cache), "read_bytes", denied)
    engine = open_engine(tmp_path, cache)
    monkeypatch.undo()
    assert engine.catalog_problem is CatalogProblem.UNAVAILABLE
    assert [path.name for path in cache.iterdir()] == ["catalog.json"] and (cache / "catalog.json").read_bytes() == content
    engine.store.close()


@pytest.mark.parametrize("error", [MemoryError(), RecursionError(), OSError(5, "dispositivo")])
def test_trouble_of_the_machine_does_not_set_a_good_catalog_aside(tmp_path, monkeypatch, error):
    cache = tmp_path / "cache"
    cache.mkdir()
    content = (CACHE / "catalog.json").read_bytes()
    (cache / "catalog.json").write_bytes(content)

    def broken(cache):
        raise error

    monkeypatch.setattr("truediv.engine_catalog.LocalCatalog", broken)
    engine = open_engine(tmp_path, cache)
    assert engine.catalog_problem is CatalogProblem.UNAVAILABLE
    assert [path.name for path in cache.iterdir()] == ["catalog.json"] and (cache / "catalog.json").read_bytes() == content
    engine.store.close()


def test_second_try_to_open_gives_the_same_reason_for_the_catalog(tmp_path):
    """The engine can be built again while waiting at startup. The catalog it set aside itself has not "disappeared"."""
    for name, content, problem in (("a", b"lixo", CatalogProblem.BROKEN), ("b", None, CatalogProblem.MISSING)):
        cache = tmp_path / name
        cache.mkdir()
        if content:
            (cache / "catalog.json").write_bytes(content)
        for _ in range(3):
            engine = open_engine(tmp_path, cache)
            assert engine.catalog_problem is problem
            engine.store.close()
        assert len(list(cache.iterdir())) == (1 if content else 0)


def test_broken_catalog_that_cannot_be_renamed_does_not_stop_the_engine(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "catalog.json").write_bytes(b"lixo")

    def stuck(*args):
        raise PermissionError("em uso")

    monkeypatch.setattr("truediv.engine_catalog.os.rename", stuck)
    engine = open_engine(tmp_path, cache)
    assert engine.catalog_problem is CatalogProblem.BROKEN and (cache / "catalog.json").read_bytes() == b"lixo"
    engine.store.close()


def test_nothing_read_without_a_catalog_becomes_a_base_or_a_zero_loot(tmp_path):
    """Without icons, a full inventory reads as empty. Before degrading the read, the map would come out as a confirmed zero."""
    engine = open_engine(tmp_path, tmp_path / "cache")
    tracker = engine.tracker
    frame = np.full((GH, GW, 3), 20, np.uint8)
    quality = engine._assess(frame, SnapshotResult())
    assert quality.quality is Quality.PARTIAL and CATALOG_OFF in quality.reason
    engine._snapshot(SnapshotResult(), "passiva", {}, 1.0, frame, engine._assess(frame, SnapshotResult()))
    assert not tracker.last_inventory_fresh
    for event in (AreaGenerated(T0, "MapPit", 7), AreaLoaded(T0, "MapPit", 7),
                  AreaGenerated(T0, "HideoutFelled", 1), AreaLoaded(T0, "HideoutFelled", 1)):
        tracker.feed(event)
    engine._snapshot(SnapshotResult(), "volta", {"chaos": Stack(3, 1.0)}, 1.0, frame, engine._assess(frame, SnapshotResult()))
    assert tracker.pending and tracker.runs[0].loot == {}
    tracker.close_session(T0)
    assert tracker.runs[0].missing_segments == 1  # the map counts, marked as unread
    engine.store.close()


def test_player_commands_work_without_a_catalog(tmp_path):
    engine = open_engine(tmp_path, tmp_path / "cache")
    for command in ({"cmd": "state"}, {"cmd": "history"}, {"cmd": "stats"}, {"cmd": "catalog"}, {"cmd": "sessions"},
                    {"cmd": "catalog", "scope": "label"}, {"cmd": "map_drops"}, {"cmd": "support_preview"},
                    {"cmd": "session_new"}, {"cmd": "session_receipt"}):
        engine.commands.put(command)
    assert engine._handle_commands() is False
    assert [m["message"] for m in engine.sent if m["type"] == "error"] == []
    engine.store.close()


# The real `main` with fake capture, lock, and seed
@pytest.fixture
def main(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("TRUEDIV_PRICE_FEED_URL", "off")
    monkeypatch.setattr(engine_module, "EngineLock", lambda: SimpleNamespace(acquire=lambda: True, release=lambda: None))
    monkeypatch.setattr(engine_module, "WindowsInventory", lambda: contextlib.nullcontext(SimpleNamespace()))
    monkeypatch.setattr(engine_module.dev_seed, "complete", lambda *args: [])
    monkeypatch.setattr(engine_start, "WAIT_SECONDS", 0.05)
    monkeypatch.setattr(engine_start, "CHECK_SECONDS", 0.01)
    sent = ['{"cmd": "state"}\n', '{"cmd": "quit"}\n']
    monkeypatch.setattr(engine_module, "stdin_reader", lambda commands: [commands.put(json.loads(line)) for line in sent])

    def run(*commands):
        sent[:] = commands or sent
        monkeypatch.setattr(sys, "argv", ["engine", str(tmp_path / "Client.txt"), "--json", "--db", str(tmp_path / "truediv.db"),
                                          "--cache", str(CACHE), "--out", str(tmp_path / "live")])
        code = engine_module.main()
        return code, [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]

    return run


def test_database_locked_at_the_start_is_waited_for_and_nothing_sent_meanwhile_is_lost(tmp_path, main, monkeypatch):
    RunStore(tmp_path / "truediv.db").close()
    holder = sqlite3.connect(tmp_path / "truediv.db", isolation_level=None)
    holder.execute("BEGIN EXCLUSIVE")
    waits = []

    def wait(seconds):
        waits.append(seconds)
        if len(waits) == 8:
            holder.rollback()

    real = engine_start.open_when_possible
    monkeypatch.setattr(engine_start, "open_when_possible", lambda *args, **kw: real(*args, wait, **kw))
    monkeypatch.setattr(sqlite3, "connect", lambda *args, real=sqlite3.connect, **kw: real(*args, **{**kw, "timeout": 0}))
    run = engine_module.Engine.run
    monkeypatch.setattr(engine_module.Engine, "run", lambda self, desktop: (self.commands.put({"cmd": "quit"}), run(self, desktop)))
    code, lines = main('{"cmd": "history"}\n')
    holder.close()
    assert code == 0 and len(waits) >= 8
    waiting = [line for line in lines if line["type"] == "db_wait"]
    assert [line["kind"] for line in waiting] == ["busy"]  # the reason, only once
    assert "em uso por outro programa" in waiting[0]["message"]
    assert "Feche esse programa" in waiting[0]["message"]
    assert "continua sozinho" in waiting[0]["message"]
    assert not any(line["type"] == "db_problem" for line in lines)  # a lock is different from corruption
    assert any(line["type"] == "state" for line in lines) and any(line["type"] == "history" for line in lines)


def test_quit_while_the_database_is_locked_leaves_at_once_without_touching_it(tmp_path, main, monkeypatch):
    RunStore(tmp_path / "truediv.db").close()
    before = (tmp_path / "truediv.db").read_bytes()
    holder = sqlite3.connect(tmp_path / "truediv.db", isolation_level=None)
    holder.execute("BEGIN EXCLUSIVE")
    monkeypatch.setattr(sqlite3, "connect", lambda *args, real=sqlite3.connect, **kw: real(*args, **{**kw, "timeout": 0}))
    code, lines = main()
    holder.rollback()
    holder.close()
    assert code == 0 and [line["kind"] for line in lines if line["type"] == "db_wait"] == ["busy"]
    assert (tmp_path / "truediv.db").read_bytes() == before and not (tmp_path / "backups").exists()


@pytest.mark.parametrize(("error", "kind"), [
    (sqlite3.OperationalError("database is locked"), Trouble.BUSY),
    (sqlite3.OperationalError("database or disk is full"), None), (OSError(28, "sem espaço"), Trouble.FULL),
    (sqlite3.OperationalError("unable to open database file"), Trouble.UNAVAILABLE),
    (sqlite3.DatabaseError("file is not a database"), None), (ValueError("x"), None), (OSError(13, "negado"), None),
    (sqlite3.OperationalError("no such table: runs"), None)])
def test_only_what_passes_is_waited_for(error, kind):
    tries, sent = [], []

    def build():
        tries.append(1)
        if len(tries) < 3:
            raise error
        return "motor"

    commands = queue.Queue()
    for name in ("state", "history"):
        commands.put({"cmd": name})
    if kind is None:
        with pytest.raises(type(error)):
            engine_start.open_when_possible(build, sent.append, commands, lambda seconds: None)
        assert tries == [1] and sent == []
        return
    assert engine_start.open_when_possible(build, sent.append, commands, lambda seconds: None) == "motor"
    assert [m["type"] for m in sent] == ["db_wait", "log"] and sent[0]["kind"] == kind.value
    assert [commands.get_nowait()["cmd"] for _ in range(commands.qsize())] == ["state", "history"]  # in the same order


def test_migration_copy_that_does_not_fit_on_the_disk_is_a_disk_full_wait():
    try:
        raise db_backup.BackupError("cópia não feita") from OSError(28, "sem espaço")
    except db_backup.BackupError as error:
        assert engine_start.waits(error) is Trouble.FULL


@pytest.mark.parametrize("error", [RuntimeError("defeito na partida"), KeyError("chave"), ValueError("URL inválida"),
                                   OSError(13, "negado")])
def test_error_at_the_start_leaves_its_stack_in_the_log(tmp_path, main, monkeypatch, error):
    def broken(*args, **kwargs):
        raise error

    monkeypatch.setattr(engine_module, "Engine", broken)
    if isinstance(error, (ValueError, OSError)):
        code, lines = main()
        assert code == 1 and lines[-1]["message"] == engine_start.NOT_STARTED
    else:
        with pytest.raises(type(error)):
            main()
    text = log_text(tmp_path)
    assert f"O motor não subiu: {type(error).__name__}" in text and "Traceback" in text


def test_full_disk_at_the_start_outside_the_database_is_called_by_its_name(tmp_path, main, monkeypatch):
    def full():
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(engine_module, "WindowsInventory", full)
    code, lines = main()
    assert code == 1 and lines[-1]["message"] == engine_start.WAITING[Trouble.FULL]


def test_corrupt_database_still_leaves_with_its_own_code_and_its_stack(tmp_path, main):
    (tmp_path / "truediv.db").write_bytes(b"isto nao e um banco " * 200)
    code, lines = main()
    assert code == db_recovery.DB_PROBLEM_EXIT
    assert [line["kind"] for line in lines if line["type"] == "db_problem"] == ["corrupt"]
    assert not any(line["type"] == "db_wait" for line in lines)
    assert "O motor não subiu: DatabaseError" in log_text(tmp_path)
    assert (tmp_path / "truediv.db").read_bytes() == b"isto nao e um banco " * 200  # nothing was moved or deleted


# Exit
def test_parts_that_fail_to_close_neither_stop_the_others_nor_hide_the_error_that_stopped_the_engine(tmp_path, main, monkeypatch):
    class Stuck:
        def submit(self, sample):
            pass

        def close(self):
            raise OSError("envio preso")

    monkeypatch.setattr(engine_module.label_bridge, "make_uploader", lambda *args: Stuck())
    engines = []

    def run(self, desktop):
        engines.append(self)
        self.store.db.execute("INSERT INTO settings VALUES ('meia', 'gravacao')")  # transaction open when it fails
        raise RuntimeError("o erro de verdade")

    monkeypatch.setattr(engine_module.Engine, "run", run)
    with pytest.raises(RuntimeError, match="o erro de verdade"):
        main()
    with pytest.raises(sqlite3.ProgrammingError):  # the database closed even though sending was blocked before it
        engines[0].store.db.execute("SELECT 1")
    text = log_text(tmp_path)
    assert "Ao fechar, o envio de recortes falhou: OSError" in text
    assert "O motor parou por erro inesperado: RuntimeError" in text
    db = sqlite3.connect(tmp_path / "truediv.db")
    assert db.execute("SELECT COUNT(*) FROM settings WHERE key = 'meia'").fetchone() == (0,)
    db.close()


def test_database_that_fails_to_close_does_not_turn_a_clean_exit_into_an_error(tmp_path, main, monkeypatch):
    def stuck(store):
        raise sqlite3.OperationalError("não fecha")

    monkeypatch.setattr(engine_start, "close_store", stuck)
    code, _ = main()
    assert code == 0 and "Ao fechar, o banco falhou: OperationalError" in log_text(tmp_path)


def test_window_that_does_not_open_still_closes_the_database(tmp_path, main, monkeypatch):
    engines, real = [], engine_module.Engine

    def build(*args, **kwargs):
        engines.append(real(*args, **kwargs))
        return engines[-1]

    def no_window():
        raise OSError("sem sessão do Windows")

    monkeypatch.setattr(engine_module, "Engine", build)
    monkeypatch.setattr(engine_module, "WindowsInventory", no_window)
    code, lines = main()
    assert code == 1 and lines[-1]["message"] == engine_start.NOT_STARTED
    with pytest.raises(sqlite3.ProgrammingError):
        engines[0].store.db.execute("SELECT 1")


def test_folder_that_cannot_be_made_does_not_stop_the_engine(tmp_path, monkeypatch):
    engine = open_engine(tmp_path, CACHE)

    def full(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(type(engine.out), "mkdir", full)
    run_once(engine, monkeypatch)
    errors = [m["message"] for m in engine.sent if m["type"] == "error"]
    assert errors and "Disco cheio" in errors[0] and any(m["type"] == "state" for m in engine.sent)
    engine.store.close()
