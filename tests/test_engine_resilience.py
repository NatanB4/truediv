"""F8 of the 28/11 audit: an unexpected error neither crashes the engine nor silently kills a thread.

Deliberately inject an exception into each path and check that the engine continues, the exception type and stack
go to truediv.log, and the UI gets a warning through the usual channel (`{"type": "error"}`).
"""

from datetime import timedelta
import io
import logging
import queue
import sqlite3
import threading
from types import SimpleNamespace

import pytest

from ready_catalog import ready_catalog
from test_late_read import CACHE, IN_HIDEOUT, IN_MAP, PREFIX, _engine_at_the_return, _read_the_return, _saved
from truediv import db_backup, engine_guard, price_client
from truediv import engine as engine_module
from truediv.community import CommunityDesk
from truediv.engine_guard import COMMAND_FAILED, DISK_FULL, GENERIC, Guard, keep_running
from truediv.engine_loop import daily_thread, stdin_reader
from truediv.label_upload import FAILED as LABEL_FAILED, SENT, LabelUploader
from truediv.log_watcher import AreaGenerated, AreaLoaded, AreaWatcher, ClientTail
from truediv.price_cycle import ManualRefresh
from truediv.price_client import FAILED
from truediv.runs import Location, Stack

from test_engine_capture import HIDEOUT, T0


def _engine(tmp_path, *lines):
    """The real `Engine` on a temporary database, retaining everything sent to the UI."""
    log = tmp_path / "Client.txt"
    log.write_text("".join(f"{PREFIX}{line}\n" for line in lines), encoding="utf-8")
    emitted = []
    with ready_catalog():
        engine = engine_module.Engine(log, CACHE, tmp_path / "live", tmp_path / "truediv.db", emitted.append)
    engine.emitted = emitted
    return engine


def _errors(engine):
    return [message["message"] for message in engine.emitted if message.get("type") == "error"]


def _log(tmp_path):
    return (tmp_path / "truediv.log").read_text(encoding="utf-8")


# Commands
def test_command_that_breaks_answers_every_time_and_the_next_command_runs(tmp_path, monkeypatch):
    engine = _engine(tmp_path)

    def broken(*args):
        raise RuntimeError("defeito no histórico")

    published = []
    monkeypatch.setattr(engine, "_history", broken)
    monkeypatch.setattr(engine, "publish", lambda force=False: published.append(force))
    for message in ({"cmd": "history"}, {"cmd": "history"}, {"cmd": "state"}):
        engine.commands.put(message)
    assert engine._handle_commands() is False
    assert _errors(engine) == [COMMAND_FAILED, COMMAND_FAILED]  # same broken command, two responses
    assert published == [True]  # the next command was handled
    text = _log(tmp_path)
    assert text.count("Erro inesperado em comando history: RuntimeError") == 2 and "Traceback" in text
    engine.commands.put({"cmd": "quit"})
    assert engine._handle_commands() is True
    engine.store.close()


def test_command_with_a_field_of_the_wrong_shape_is_a_validation_error(tmp_path):
    engine = _engine(tmp_path)
    engine.commands.put({"cmd": "profile_save", "profile": "não é um objeto"})
    engine.commands.put({"cmd": "profile_save", "profile": {"name": "x", "components": ["não é objeto"]}})
    assert engine._handle_commands() is False
    assert _errors(engine) == ["Estratégia inválida.", "Componente inválido."]
    engine.store.close()


def test_messages_that_are_not_commands_are_ignored(tmp_path):
    engine = _engine(tmp_path)
    for message in (["lista"], 7, {"cmd": 5}, {"cmd": ["x"]}, {"sem": "cmd"}):
        engine.commands.put(message)
    assert engine._handle_commands() is False and _errors(engine) == []
    engine.commands.put({"cmd": "quit"})
    assert engine._handle_commands() is True
    engine.store.close()


def test_stdin_line_that_does_not_decode_or_is_not_an_object_is_skipped():
    commands = queue.Queue()
    stream = io.BytesIO(b'{"cmd": "state"}\n\xff\xfe\x81 lixo\n[1, 2]\nnao e json\n{"cmd": "history"}\n')
    stdin_reader(commands, stream)
    assert [commands.get_nowait()["cmd"] for _ in range(commands.qsize())] == ["state", "history", "quit"]


def test_stdin_that_breaks_still_sends_quit():
    """Reading the pipe failed permanently. The engine receives `quit` instead of staying alive without hearing the overlay."""
    def lines():
        yield b'{"cmd": "state"}\n'
        raise OSError("pipe quebrado")

    commands = queue.Queue()
    with pytest.raises(OSError):
        stdin_reader(commands, lines())
    assert [commands.get_nowait()["cmd"] for _ in range(commands.qsize())] == ["state", "quit"]


# Main loop
def test_loop_phases_that_break_are_logged_once_and_the_loop_goes_on(tmp_path, monkeypatch):
    engine = _engine(tmp_path)
    calls = {"prices": 0, "backup": 0, "community": 0, "league": 0}

    def failing(name, error):
        def step(*args):
            calls[name] += 1
            raise error
        return step

    monkeypatch.setattr(engine.prices, "tick", failing("prices", RuntimeError("cotação quebrada")))
    monkeypatch.setattr(engine._backup_job, "tick", failing("backup", PermissionError("cópia presa")))
    monkeypatch.setattr(engine.community, "drain", failing("community", KeyError("voto")))
    monkeypatch.setattr(engine, "_league_tick", lambda: calls.__setitem__("league", calls["league"] + 1))
    ticks = []

    def sleep(seconds):
        ticks.append(seconds)
        if len(ticks) == 3:
            engine.commands.put({"cmd": "quit"})

    monkeypatch.setattr(engine_module.time, "sleep", sleep)
    engine.run(SimpleNamespace())  # returns with quit: the engine did not crash
    assert len(ticks) == 3 and calls == {"prices": 3, "backup": 3, "community": 3, "league": 3}
    assert _errors(engine) == [GENERIC] * 3  # one warning per broken phase, not every 50 ms iteration
    text = _log(tmp_path)
    for where, kind in (("cotações", "RuntimeError"), ("cópia diária do banco", "PermissionError"),
                        ("preço comunitário", "KeyError")):
        assert text.count(f"Erro inesperado em {where}: {kind}") == 1
    assert text.count("Traceback") == 3
    engine.store.close()


def test_same_error_is_logged_again_after_the_quiet_period_with_the_count():
    lines, notices, now = [], [], [0.0]
    guard = Guard(lines.append, notices.append, clock=lambda: now[0])
    for at in (0.0, 1.0, 2.0, engine_guard.REPEAT_SECONDS + 1):
        now[0] = at
        guard.run("fase", lambda: 1 / 0)
    assert len(lines) == 2 and "repetiu 2x" in lines[1] and notices == [GENERIC, GENERIC]


def test_event_that_breaks_does_not_take_the_others_with_it(tmp_path, monkeypatch):
    engine = _engine(tmp_path)
    tracker, fed = engine.tracker, []
    real = tracker.feed

    def feed(event):
        if event.area == "MapIceCave":
            raise RuntimeError("defeito no tracker")
        fed.append(event.area)
        real(event)

    monkeypatch.setattr(tracker, "feed", feed)
    at = T0
    engine.tail.events = [AreaGenerated(at, "MapIceCave", 9), AreaGenerated(at, "MapPit", 7), AreaLoaded(at, "MapPit", 7)]
    engine._feed_log()
    assert fed == ["MapPit", "MapPit"] and tracker.current.area == "MapPit"
    assert "evento do Client.txt (AreaGenerated): RuntimeError" in _log(tmp_path)
    engine.store.close()


def _go(engine, at, area, seed):
    engine.tail.events = [AreaGenerated(at, area, seed), AreaLoaded(at, area, seed)]
    engine._feed_log()


def test_event_that_breaks_the_tracker_halfway_leaves_no_loot_from_an_old_base(tmp_path, monkeypatch):
    """Reader review, decision (a): the tracker changed location (left the Hideout) and raised before freezing the new map's
    baseline. Without the safe fallback, the new entry would use the baseline from before the previous map and add
    its loot (20 − 10 = 10 chaos, 4 from MapPit)."""
    engine = _engine(tmp_path)
    tracker, minute = engine.tracker, timedelta(minutes=1)
    tracker.snapshot({"chaos": Stack(10, 0.1)}, T0)
    _go(engine, T0, "MapPit", 7)
    _go(engine, T0 + 5 * minute, HIDEOUT, 1)
    assert tracker.snapshot({"chaos": Stack(14, 0.1)}, T0 + 5 * minute) == {"chaos": Stack(4, 0.1)}
    real = tracker._abandon_pending

    def broken():  # runs after `_leave` (location already changed) and before the new map's baseline is frozen
        raise RuntimeError("defeito no meio do evento")

    monkeypatch.setattr(tracker, "_abandon_pending", broken)
    engine.tail.events = [AreaGenerated(T0 + 6 * minute, "MapIceCave", 9)]
    engine._feed_log()
    monkeypatch.setattr(tracker, "_abandon_pending", real)
    assert tracker.location is Location.UNKNOWN and not tracker.last_inventory_fresh
    engine.tail.events = [AreaLoaded(T0 + 6 * minute, "MapIceCave", 9)]
    engine._feed_log()
    _go(engine, T0 + 12 * minute, HIDEOUT, 1)
    assert tracker.snapshot({"chaos": Stack(20, 0.1)}, T0 + 12 * minute) is None  # the next return adds no loot
    pit, ice = tracker.runs
    assert (ice.area, ice.loot, ice.missing_segments) == ("MapIceCave", {}, 1)
    assert (pit.loot, pit.missing_segments) == ({"chaos": Stack(4, 0.1)}, 0)  # the read entry gets no mark
    assert "evento do Client.txt (AreaGenerated): RuntimeError" in _log(tmp_path) and GENERIC in _errors(engine)
    _go(engine, T0 + 20 * minute, "MapSteppe", 11)  # the next map is measured normally with the new baseline
    _go(engine, T0 + 25 * minute, HIDEOUT, 1)
    assert tracker.snapshot({"chaos": Stack(25, 0.1)}, T0 + 25 * minute) == {"chaos": Stack(5, 0.1)}
    engine.store.close()


def test_event_that_breaks_inside_the_map_marks_the_entry_once(tmp_path, monkeypatch):
    engine = _engine(tmp_path)
    tracker, minute = engine.tracker, timedelta(minutes=1)
    tracker.snapshot({"chaos": Stack(10, 0.1)}, T0)
    _go(engine, T0, "MapPit", 7)

    def broken(area, seed):
        raise RuntimeError("defeito no começo do evento")

    monkeypatch.setattr(tracker, "_inside", broken)
    engine.tail.events = [AreaGenerated(T0 + 5 * minute, HIDEOUT, 1)]
    engine._feed_log()
    monkeypatch.undo()
    engine.tail.events = [AreaLoaded(T0 + 5 * minute, HIDEOUT, 1)]
    engine._feed_log()
    assert tracker.snapshot({"chaos": Stack(30, 0.1)}, T0 + 5 * minute) is None
    run = tracker.runs[0]
    assert (run.entries, run.missing_segments, run.loot) == (1, 1, {})  # marked on error; the return does not mark it again
    engine.store.close()


def test_reading_on_leaving_the_hideout_that_breaks_leaves_the_base_dirty(tmp_path, monkeypatch):
    engine = _engine(tmp_path, *IN_MAP, *IN_HIDEOUT)
    tracker, minute = engine.tracker, timedelta(minutes=1)
    tracker.snapshot({"chaos": Stack(10, 0.1)}, T0)

    def broken():
        raise RuntimeError("defeito na leitura passiva")

    monkeypatch.setattr(engine, "_leave_hideout", broken)
    _go(engine, T0, "MapIceCave", 9)  # the event reaches the tracker even when reading fails
    assert tracker.current.area == "MapIceCave" and not tracker.baseline_fresh
    _go(engine, T0 + 5 * minute, HIDEOUT, 1)
    assert tracker.snapshot({"chaos": Stack(30, 0.1)}, T0 + 5 * minute) is None  # a baseline from before the failure does not qualify
    engine.store.close()


# Database write
def test_saves_that_fail_are_kept_and_written_when_the_disk_recovers(tmp_path, monkeypatch):
    """A full disk rejects session switching and preserves maps to save when space is available again."""
    from truediv.sessions import ACTIVE_SETTING

    engine = _engine(tmp_path)
    real = engine.store.save
    db = engine.store.db

    def full(run, session_id=None):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(engine.store, "save", full)
    for i, seed in enumerate((1, 2, 3)):
        at = T0 + timedelta(minutes=10 * i)
        engine.tracker.feed(AreaGenerated(at, "MapPit", seed))
        engine.tracker.feed(AreaLoaded(at, "MapPit", seed))
        engine._persist()
    played_in = engine.session_id
    tracker, current = engine.tracker, engine.tracker.current
    sessions = engine.sessions.list()
    pending = dict(engine._unsaved)
    assert sorted((run.seed, session) for run, session in pending.values()) == [(1, played_in), (2, played_in), (3, played_in)]
    assert DISK_FULL in _errors(engine)

    engine.commands.put({"cmd": "session_new"})
    assert engine._handle_commands() is False
    assert {
        "type": "error", "cmd": "session_new",
        "code": "engine.error.disk_full", "params": {},
        "message": DISK_FULL
    } in engine.emitted
    assert engine.session_id == played_in and engine.store.setting(ACTIVE_SETTING) == str(played_in)
    assert engine.tracker is tracker and tracker.current is current and current.ended_at is None
    assert engine.sessions.list() == sessions and engine._unsaved == pending
    assert db.execute("SELECT seed FROM runs").fetchall() == [] and not db.in_transaction

    monkeypatch.setattr(engine.store, "save", real)
    engine.emitted.clear()
    engine.commands.put({"cmd": "session_new"})
    assert engine._handle_commands() is False
    assert engine.session_id != played_in and engine.store.setting(ACTIVE_SETTING) == str(engine.session_id)
    assert _errors(engine) == [] and engine._unsaved == {}
    rows = db.execute("SELECT seed, session_id FROM runs ORDER BY seed").fetchall()
    assert rows == [(1, played_in), (2, played_in), (3, played_in)]
    assert db.execute("SELECT ended_at FROM runs WHERE seed = 3").fetchone()[0] is not None
    assert "gravação no banco: OperationalError" in _log(tmp_path)
    engine.store.close()


def test_daily_backup_that_cannot_clean_old_copies_is_a_message(tmp_path, monkeypatch):
    db = sqlite3.connect(":memory:")
    job = db_backup.DailyJob(db, tmp_path / "backups")

    def stuck(*args, **kwargs):
        raise PermissionError("arquivo aberto pelo antivírus")

    monkeypatch.setattr(db_backup, "daily", stuck)
    note = job.tick(1000.0, busy=False)
    db.close()
    assert note is not None and "PermissionError" in note


# Return capture
def test_return_capture_that_breaks_before_the_read_leaves_the_entry_pending(tmp_path, monkeypatch):
    engine = _engine(tmp_path)
    tracker = engine.tracker
    tracker.snapshot({"chaos": Stack(10, 0.1)}, T0)
    for event in (AreaGenerated(T0, "MapPit", 7), AreaLoaded(T0, "MapPit", 7),
                  AreaGenerated(T0 + timedelta(minutes=5), HIDEOUT, 1), AreaLoaded(T0 + timedelta(minutes=5), HIDEOUT, 1)):
        tracker.feed(event)

    def broken(*args):
        raise RuntimeError("defeito na captura")

    monkeypatch.setattr(engine, "_on_arrival", broken)
    engine._engine_guard.run("captura da volta", engine._arrival_guarded, object(), SimpleNamespace())
    assert tracker.pending and tracker.last_failure is not None
    assert engine.capture_status["phase"] == "failed"  # does not stay "reading" forever
    assert "captura da volta: RuntimeError" in _log(tmp_path)
    engine.store.close()


def test_unexpected_error_while_writing_the_evidence_marks_the_entry_like_a_disk_error(tmp_path, monkeypatch):
    engine = _engine_at_the_return(tmp_path)

    def broken(*args, **kwargs):
        raise RuntimeError("defeito na conferência")

    monkeypatch.setattr(engine.picks, "add_pieces", broken)
    _read_the_return(engine)
    run = engine.tracker.runs[-1]
    assert run.missing_segments == 1  # without the evidence, the entry cannot remain marked as read
    assert "Conferência da volta não gravada: RuntimeError" in _log(tmp_path) and "Traceback" in _log(tmp_path)
    engine.store.db.close()
    assert _saved(tmp_path) == ({"chaos": 4}, 1, 0)


# Reading Client.txt
def test_line_with_an_impossible_time_is_skipped():
    watcher = AreaWatcher()
    assert watcher.feed("2026/13/45 99:99:99 1 abc [INFO Client 7] : Exile_One has been slain.") is None
    event = watcher.feed(f"{PREFIX}{IN_MAP[0]}")
    assert isinstance(event, AreaGenerated) and event.area == "MapPit"


def test_tail_skips_a_line_that_breaks_the_watcher_and_logs_the_stack_once(tmp_path, monkeypatch, caplog):
    log = tmp_path / "Client.txt"
    log.write_text("", encoding="utf-8")
    tail = ClientTail(log)
    real = AreaWatcher.feed

    def feed(self, line):
        if "BOOM" in line:
            raise RuntimeError("defeito no leitor do log")
        return real(self, line)

    monkeypatch.setattr(AreaWatcher, "feed", feed)
    bad = [f"{PREFIX}BOOM {i}" for i in range(150)]
    log.write_text("\n".join([*bad[:75], *(f"{PREFIX}{line}" for line in IN_MAP), *bad[75:]]) + "\n", encoding="utf-8")
    with caplog.at_level(logging.ERROR, logger="truediv.log_watcher"):
        tail.poll()
    assert [type(e).__name__ for e in tail.drain()] == ["AreaGenerated", "AreaLoaded"]
    assert tail.bad_lines == {"RuntimeError": 150} and tail.status == "reading"
    records = [r for r in caplog.records if r.name == "truediv.log_watcher"]
    assert len(records) == 2 and records[0].exc_info is not None and "100" in records[1].getMessage()


# Threads
def test_feed_thread_survives_an_unexpected_error(monkeypatch, caplog):
    class Feed(price_client.PolledFeed):
        name = "feed de teste"
        calls = 0

        def fetch(self):
            self.calls += 1
            if self.calls == 1:
                raise AttributeError("defeito no feed")
            self.stop.set()

    monkeypatch.setattr(price_client, "_CHECK_SECONDS", 0)
    feed = Feed()
    with caplog.at_level(logging.ERROR, logger="truediv.engine_guard"):
        feed._run()  # the failed iteration does not stop the thread loop
    assert feed.calls == 2
    assert any(r.exc_info and "feed de teste" in r.getMessage() for r in caplog.records)


def test_manual_price_refresh_that_breaks_finishes_as_failed():
    class Broken:
        def fetch(self):
            raise RuntimeError("defeito no download")

    refresh = ManualRefresh({"ninja": Broken()}, spawn=lambda target: target())
    refresh.request()
    assert refresh.drain() == [{"ninja": FAILED}]  # the engine does not stay "downloading" forever


def test_daily_sync_error_goes_to_the_log_with_the_stack_and_the_thread_keeps_waiting():
    logged, done = [], threading.Event()

    def sync():
        raise RuntimeError("defeito no catálogo")

    def log(text):
        logged.append(text)
        done.set()

    stop = daily_thread(sync, "Catálogo de teste", log)
    assert done.wait(5)
    stop.set()
    assert "erro inesperado (RuntimeError)" in logged[0] and "Traceback" in logged[0]


def test_community_vote_that_breaks_still_answers_the_screen():
    def post(url, body):
        raise RuntimeError("defeito no envio")

    desk = SimpleNamespace(post=post, client=SimpleNamespace(base="https://example.com"), results=queue.SimpleQueue())
    CommunityDesk._send(desk, {"vote": 1}, "exchange:chaos")
    result = desk.results.get_nowait()  # the UI does not stay on "Enviando a sugestão..." forever
    assert (result["type"], result["ok"], result["item_id"]) == ("vote_result", False, "exchange:chaos")


def test_label_upload_that_breaks_marks_the_sample_and_goes_on():
    uploader = LabelUploader("https://example.com", "install", enabled=lambda: True, sleep=lambda seconds: False)
    samples = [SimpleNamespace(label_id="a"), SimpleNamespace(label_id="b")]

    def send(sample):
        if sample.label_id == "a":
            raise RuntimeError("defeito no envio")
        uploader.stop.set()
        return SENT

    uploader._send = send
    for sample in samples:
        uploader._queue.put(sample)
    uploader._run()
    assert (uploader.status("a"), uploader.status("b")) == (LABEL_FAILED, SENT)


def test_thread_that_dies_leaves_its_stack_in_the_engine_log(monkeypatch):
    lines = []
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)  # restored at test end
    monkeypatch.setattr(engine_guard._HANDLER, "sink", None)
    engine_guard.route_logging(lines.append)
    engine_guard.install_thread_hook()

    def die():
        raise RuntimeError("defeito numa thread")

    thread = threading.Thread(target=die, name="thread-de-teste")
    thread.start()
    thread.join()
    assert any("thread-de-teste" in line and "RuntimeError" in line and "Traceback" in line for line in lines)


def test_keep_running_logs_and_returns():
    keep_running(lambda: 1 / 0, "laço de teste")  # does not raise


def test_engine_reopened_after_fixes_still_reads_the_log(tmp_path):
    engine = _engine(tmp_path, *IN_MAP, *IN_HIDEOUT)
    assert engine.tail.status == "reading" and engine.tail.bad_lines == {}
    engine.store.close()


def test_failed_trade_static_sync_retries_after_five_fifteen_and_sixty_minutes(monkeypatch):
    from truediv import engine_loop

    delays = []
    attempts = iter([False, False, False, False, True, False])
    stop = SimpleNamespace(is_set=lambda: len(delays) >= 6, wait=delays.append)
    monkeypatch.setattr(engine_loop.threading, "Event", lambda: stop)
    monkeypatch.setattr(engine_loop.threading, "Thread", lambda target, **_opts: SimpleNamespace(start=target))

    def sync():
        if not next(attempts):
            raise OSError("trade2 unavailable")
        return 1

    daily_thread(sync, "trade2", lambda _line: None, retry_delays=(5 * 60, 15 * 60, 60 * 60))
    assert delays == [300, 900, 3600, 86400, 86400, 300]
