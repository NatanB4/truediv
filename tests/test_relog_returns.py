from contextlib import closing, contextmanager
from datetime import datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pytest

from client_log_fixture import ClientLog, HIDEOUT, MAP, OTHER_MAP, TOWN
from truediv import engine as engine_module
from truediv.contracts import DetectedItem, SnapshotResult
from truediv.engine import Engine
from truediv.log_clock import LATE, LogClock
from truediv.log_watcher import HideoutArrival
from truediv.quotes import SOURCE_CATALOG, stamped
from truediv.read_quality import Assessment, Quality
from truediv.runs import RunTracker, Stack

LOGIN = "Connected to us-east-2.login.pathofexile2.com in 42ms."


@pytest.mark.parametrize("message", [LOGIN, f"#Synthetic: {LOGIN}", f"@From Synthetic: {LOGIN}",
                                     f"Synthetic: {LOGIN}", f"{LOGIN} extra", f"{LOGIN} ",
                                     LOGIN.replace("us-east-2", "us east"),
                                     "Connecting to login server at example.com"])
def test_login_event_requires_the_full_engine_line_and_is_not_replayed(tmp_path, message):
    log = ClientLog(tmp_path / "Client.txt")
    log.append(message)
    tail = log.tail()
    assert tail.drain() == []

    log.append(message)
    tail.poll()
    assert [type(event).__name__ for event in tail.drain()] == (["LoginConnected"] if message == LOGIN else [])


def inv(quantity):
    return {"chaos": Stack(quantity, 0.1)}


@pytest.mark.parametrize("arrival", [HIDEOUT, TOWN], ids=["hideout", "town"])
@pytest.mark.parametrize("during_loading", [False, True], ids=["in_map", "loading_out"])
def test_post_login_read_requires_the_next_loaded_map_to_match(tmp_path, arrival, during_loading):
    log = ClientLog(tmp_path / "Client.txt")
    tail, tracker = log.tail(), RunTracker()
    tracker.snapshot(inv(10), log.at)
    log.visit(MAP)
    if during_loading:
        log.generate(arrival)
    log.append(LOGIN)
    if during_loading:
        log.load(arrival)
    else:
        log.visit(arrival)
    log.feed(tail, tracker)
    run = tracker.current
    read = {"chaos": stamped(15, 0.12, SOURCE_CATALOG, log.at)}
    assert tracker.snapshot(read, log.at) is None
    assert run.loot == {} and tracker.waiting and tracker.last_inventory_fresh

    # A later inventory change can become the next baseline. The held return is the first read.
    tracker.snapshot(inv(20), log.at)
    log.generate(MAP)
    log.feed(tail, tracker)
    assert run.loot == {} and run.entries == 1
    log.load(MAP)
    log.feed(tail, tracker)
    assert tracker.current is run and (run.entries, run.missing_segments) == (2, 0)
    assert [(lot.quantity, lot.unit, lot.source, lot.quoted_at) for lot in run.loot["chaos"].lots] == [
        (5, 0.12, SOURCE_CATALOG, read["chaos"].lots[0].quoted_at),
    ]
    log.visit(HIDEOUT)
    log.feed(tail, tracker)
    assert tracker.snapshot(inv(21), log.at) == inv(1)


def test_different_character_read_becomes_only_the_next_maps_baseline(tmp_path):
    log = ClientLog(tmp_path / "Client.txt")
    tail, tracker = log.tail(), RunTracker()
    tracker.snapshot(inv(10), log.at)
    log.visit(MAP)
    log.append(LOGIN)
    log.visit(HIDEOUT)
    log.feed(tail, tracker)
    cut = tracker.current
    tracker.snapshot(inv(200), log.at)
    log.visit(OTHER_MAP)
    log.feed(tail, tracker)
    assert cut.loot == {} and cut.missing_segments == 1

    log.visit(HIDEOUT)
    log.feed(tail, tracker)
    assert tracker.snapshot(inv(202), log.at) == inv(2)
    assert cut.loot == {} and cut.missing_segments == 1


def test_second_login_cannot_confirm_the_earlier_characters_held_grid(tmp_path):
    log = ClientLog(tmp_path / "Client.txt")
    tail, tracker = log.tail(), RunTracker()
    tracker.snapshot(inv(10), log.at)
    log.visit(MAP)
    log.append(LOGIN)
    log.visit(HIDEOUT)
    log.feed(tail, tracker)
    run = tracker.current
    tracker.snapshot(inv(200), log.at)

    log.append(LOGIN)  # Another character logs in before the first held grid was confirmed.
    log.visit(MAP)
    log.feed(tail, tracker)
    assert tracker.current is run
    assert (run.loot, run.entries, run.missing_segments) == ({}, 2, 1)
    assert not tracker.baseline_fresh


@pytest.mark.parametrize("departure", [HIDEOUT, TOWN], ids=["hideout", "town"])
def test_login_outside_a_map_keeps_the_existing_baseline_rules(tmp_path, departure):
    log = ClientLog(tmp_path / "Client.txt")
    tail, tracker = log.tail(), RunTracker()
    log.visit(departure)
    log.feed(tail, tracker)
    tracker.snapshot(inv(10), log.at)
    log.append(LOGIN)
    log.feed(tail, tracker)
    assert tracker.last_inventory_fresh and not tracker.pending
    log.visit(MAP)
    log.feed(tail, tracker)
    log.visit(HIDEOUT)
    log.feed(tail, tracker)
    assert tracker.snapshot(inv(12), log.at) == inv(2)


@pytest.fixture
def engine_log(tmp_path, monkeypatch):
    log = ClientLog(tmp_path / "Client.txt")
    messages = []
    monkeypatch.delenv("TRUEDIV_DEV_RECORDS", raising=False)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return log.at.astimezone(tz)

    for module in ("engine_quality", "engine_snapshot", "engine_league", "engine_sessions"):
        monkeypatch.setattr(f"truediv.{module}.datetime", Clock)

    @contextmanager
    def open_engine(*, log_delay=timedelta(0)):
        engine = Engine(log.path, tmp_path / "cache", tmp_path / "captures", tmp_path / "runs.db", messages.append,
                        offline=True)
        engine.tail.times = LogClock(lambda: log.at + log_delay,
                                     lambda: (log.at - log.start).total_seconds(), live=True)
        with closing(engine.store):
            yield engine

    return log, messages, open_engine


def poll(engine):
    engine.tail.poll()
    engine._feed_log()


def read(engine, quantity, source="passiva"):
    result = SnapshotResult([DetectedItem(0, 0, "chaos", "Chaos Orb", quantity, 1.0, 0.1, quantity * 0.1, 0.0)])
    engine._snapshot(result, source, {}, 0, np.zeros((262, 630, 3), dtype=np.uint8), Assessment(Quality.COMPLETE))


def test_engine_links_and_reveals_the_held_grid_only_after_proof(engine_log):
    log, messages, open_engine = engine_log
    with open_engine() as engine:
        read(engine, 10)
        log.visit(MAP)
        log.append(LOGIN)
        log.visit(HIDEOUT)
        poll(engine)
        run = engine.tracker.current
        key = (run.started_at.isoformat(), run.seed)
        read(engine, 15, "volta")

        held = next(reply for reply in reversed(messages) if reply["type"] == "state")
        assert held["capture"]["phase"] == "pending" and held["capture"]["reason"] == "relog_return"
        assert held["current"]["state"] == "waiting"
        assert not engine.quality.entries(key)
        assert engine.store.history()[0]["loot"] == {}
        assert not [reply for reply in messages if reply["type"] == "loot_revelation"]

        log.visit(MAP)
        poll(engine)
        entry, = engine.quality.entries(key)
        assert entry.entry == 1 and entry.loot["chaos"].quantity == 5
        assert entry.loot["chaos"].lots == run.loot["chaos"].lots
        assert len([reply for reply in messages if reply["type"] == "loot_revelation"]) == 1
        assert engine.reading_records.for_map(*key)


def test_crash_then_reentry_counts_the_held_entry_even_when_live_log_times_were_corrected(engine_log):
    log, _, open_engine = engine_log
    with open_engine(log_delay=LATE + timedelta(seconds=30)) as engine:
        read(engine, 10)
        log.visit(MAP)
        log.append(LOGIN)
        log.visit(HIDEOUT)
        poll(engine)
        assert engine.tail.times.fixed > 0
        read(engine, 15)

    log.visit(MAP)
    with open_engine() as reopened:
        run, = reopened.tracker.runs
        assert (run.entries, run.missing_segments, run.loot) == (2, 1, {})

@pytest.mark.parametrize("stop", ["quit", "crash", "crash_then_reenter", "game_exit"])
def test_held_return_is_left_unread_once_without_persisting_loot(engine_log, stop):
    log, messages, open_engine = engine_log
    with open_engine() as engine:
        read(engine, 10)
        log.visit(MAP)
        log.append(LOGIN)
        log.visit(HIDEOUT)
        poll(engine)
        read(engine, 15)
        if stop == "quit":
            engine._quit()
        elif stop == "game_exit":
            log.pid += 1
            log.append("Synthetic game opening")
            poll(engine)
            assert engine.capture_status["phase"] == "failed"
            assert engine.capture_status["reason"] == "return_unproven"

    if stop == "crash_then_reenter":
        log.visit(MAP)

    with open_engine() as reopened:
        run = reopened.tracker.runs[0]
        assert run.missing_segments == 1 and run.loot == {}
        assert run.entries == (2 if stop == "crash_then_reenter" else 1)
        assert not reopened.quality.entries((run.started_at.isoformat(), run.seed))
        assert not [reply for reply in messages if reply["type"] == "loot_revelation"]
        assert [n["reason"] for n in reopened._notices_state()["items"]] == ["return_unproven"]
        if stop != "game_exit":
            assert (reopened.capture_status["phase"], reopened.capture_status["reason"]) == ("failed", "return_unproven")


@pytest.mark.parametrize("reload, credits", [
    (MAP, True),
    (("Abyss_Depths", 11, "Abyssal Depths"), True),
    (("Abyss_Depths", 12, "Abyssal Depths"), False),
    (("Abyss_Boss", 11, "Abyssal Depths"), False),
], ids=["map", "same-subarea", "different-seed", "different-area"])
def test_relog_reload_proves_only_the_map_or_original_subarea(tmp_path, reload, credits):
    log = ClientLog(tmp_path / "Client.txt")
    tail, tracker = log.tail(), RunTracker()
    tracker.snapshot(inv(10), log.at)
    log.visit(MAP)
    if reload != MAP:
        log.visit(("Abyss_Depths", 11, "Abyssal Depths"))
    log.append(LOGIN)
    log.visit(reload)
    log.visit(HIDEOUT)
    log.feed(tail, tracker)
    run = tracker.current
    tracker.snapshot(inv(15), log.at)
    assert (run.entries, run.loot) == (1, inv(5) if credits else {})
    log.visit(OTHER_MAP)
    log.feed(tail, tracker)
    assert (run.missing_segments, run.loot) == (int(not credits), inv(5) if credits else {})


@pytest.mark.parametrize("same", [True, False], ids=["proven", "abandoned"])
def test_held_notice_settles_and_never_reappears_on_an_ordinary_exit(engine_log, same):
    log, _, open_engine = engine_log
    with open_engine() as engine:
        engine.tracker.league = lambda: ("Synthetic League", True)
        engine.community.pricing.reprice = lambda inventory: {
            key: stamped(stack.quantity, 0.1, "manual") for key, stack in inventory.items()}
        engine.tracker.snapshot(inv(10), log.at)
        log.visit(MAP)
        log.append(LOGIN)
        log.visit(HIDEOUT)
        poll(engine)
        run = engine.tracker.current
        read(engine, 15)
        assert engine._run(run, log.at)["confidence"]["level"] == "unknown"
        notice, = engine._notices_state()["items"]
        assert (notice["phase"], notice["reason"], notice["action"]) == ("pending", "relog_return", "wait")

        log.visit(MAP if same else OTHER_MAP)
        poll(engine)
        assert (engine.capture_status["phase"], engine.capture_status["reason"]) == (
            ("done", None) if same else ("failed", "relog_abandoned"))
        visible = engine._visible_capture(log.at)
        assert (visible["phase"], visible["reason"]) == ("map", None if same else "relog_abandoned")
        assert visible["base_at"] is not None
        assert (run.missing_segments, set(run.loot)) == ((0, {"chaos"}) if same else (1, set()))
        assert engine._run(run, log.at)["confidence"]["level"] == ("firm" if same else "unknown")
        notices = engine._notices_state()["items"]
        assert [(n["reason"], n["run"]["seed"]) for n in notices] == ([] if same else [("relog_abandoned", run.seed)])

        log.visit(TOWN)
        poll(engine)
        visible = engine._visible_capture(log.at)
        assert visible["phase"] == "pending" and visible["reason"] is None
        assert all(n["reason"] != "relog_return" for n in engine._notices_state()["items"])


def test_relog_screen_waits_for_a_read_and_reports_an_invalidated_hold(engine_log):
    log, _, open_engine = engine_log
    with open_engine() as engine:
        read(engine, 10)
        log.visit(MAP)
        log.append(LOGIN)
        log.visit(HIDEOUT)
        poll(engine)
        assert engine.tracker.awaiting_character
        visible = engine._visible_capture(log.at)
        assert (visible["phase"], visible["reason"], visible["return_pending"]) == ("pending", None, True)

        engine._wait_focus(HideoutArrival(log.pid, *MAP[:2]), desktop=SimpleNamespace())
        visible = engine._visible_capture(log.at)
        assert (visible["phase"], visible["reason"]) == ("waiting", "game_unfocused")
        read(engine, 15)
        assert engine._visible_capture(log.at)["reason"] == "relog_return"

        log.append(LOGIN)
        poll(engine)
        visible = engine._visible_capture(log.at)
        assert (visible["phase"], visible["reason"]) == ("pending", "return_unproven")
        assert all(n["reason"] != "relog_return" for n in engine._notices_state()["items"])
        log.visit(MAP)
        poll(engine)
        run = engine.tracker.current
        assert (run.entries, run.missing_segments, run.loot) == (2, 1, {})


def test_relog_screen_reports_unconfirmed_if_inventory_moved_before_the_held_read(engine_log):
    log, _, open_engine = engine_log
    with open_engine() as engine:
        read(engine, 10)
        log.visit(MAP)
        log.append(LOGIN)
        log.visit(HIDEOUT)
        poll(engine)
        engine.tracker.inventory_moved()
        read(engine, 15)
        assert engine._visible_capture(log.at)["reason"] == "return_unproven"
        log.visit(MAP)
        poll(engine)
        run = engine.tracker.current
        assert (run.entries, run.missing_segments, run.loot) == (2, 1, {})


def test_first_league_choice_does_not_carry_a_return_waiting_for_the_character(engine_log):
    log, _, open_engine = engine_log
    with open_engine() as engine:
        engine.league.set_available([{"id": "Synthetic League", "name": "Synthetic League"}], log.at)
        read(engine, 10)
        log.visit(MAP)
        log.append(LOGIN)
        log.visit(HIDEOUT)
        poll(engine)
        previous = engine.tracker.current
        read(engine, 15)

        engine._choose_league("Synthetic League", False)
        read(engine, 40)
        assert previous.ended_at is not None
        assert (previous.missing_segments, previous.loot) == (1, {})
        assert engine.tracker.current is None and engine.tracker.last_inventory["chaos"].quantity == 40


@pytest.mark.parametrize("on_leave", [False, True], ids=["while-in-town", "while-leaving-town"])
def test_engine_passively_reads_town_after_relog(engine_log, monkeypatch, on_leave):
    log, _, open_engine = engine_log
    with open_engine() as engine:
        read(engine, 10)
        log.visit(MAP)
        log.append(LOGIN)
        log.visit(TOWN)
        poll(engine)
        run = engine.tracker.current

        if on_leave:
            monkeypatch.setattr(engine, "_passive_closed", lambda *_: read(engine, 15))
        else:
            class EndTick(Exception):
                pass

            def stop(_):
                raise EndTick

            monkeypatch.setattr(engine_module, "time", SimpleNamespace(sleep=stop))
            monkeypatch.setattr(engine, "_passive_check", lambda _: read(engine, 15))
            with pytest.raises(EndTick):
                engine.run(SimpleNamespace())
            assert run.loot == {} and engine.capture_status["reason"] == "relog_return"

        log.visit(MAP)
        poll(engine)
        assert (run.entries, run.missing_segments, run.loot["chaos"].quantity) == (2, 0, 5)
