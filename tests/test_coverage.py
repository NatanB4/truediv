"""One rule for the numbers (L4) and the session clock (L5), in `truediv/coverage.py`.

- L4: the live total, receipt, table, and stats count the same maps. Totals add everything with a count by
  status. Rates, best map, and comparisons use only confirmed maps. "Confirmed zero", "waiting", and
  "partial profit" are distinct states.
- L5: time with the engine closed is excluded from Div/h for a resumed session, and the live total and
  receipt use the same window.
"""

from datetime import datetime, timedelta, timezone

import pytest

from truediv.costs import CostLine, RunCost
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.map_drops import aggregate, _rows
from truediv.payloads import Payloads
from truediv.runs import Run, RunTracker, Stack
from truediv.stats import session_stats
from tests.test_costs import FakeCatalog
from tests.test_engine_reset import FakeEngine
from tests.test_session_receipt import ReceiptEngine

T0 = datetime(2026, 11, 25, 12, 0, tzinfo=timezone.utc)
HIDEOUT = "HideoutRemidusMonastery_"
COUNTS = ("waiting", "partial", "confirmed")


def at(minutes):
    return T0 + timedelta(minutes=minutes)


def divine(quantity):
    return {"divine": Stack(quantity, 1.0)}


def enter(tracker, minute, seed):
    tracker.feed(AreaGenerated(at(minute), "MapPit", seed))
    tracker.feed(AreaLoaded(at(minute), "MapPit", seed))


def leave(tracker, minute):
    tracker.feed(AreaGenerated(at(minute), HIDEOUT, 1))
    tracker.feed(AreaLoaded(at(minute), HIDEOUT, 1))


def one_map(tracker, minute, seed, *, minutes=10, gain=6, read=True):
    """Baseline read in the Hideout, `minutes` in the map, and a return with `gain` extra divine.
    `read=False`: the return failed and can no longer be verified (the next read is only the baseline)."""
    have = tracker.last_inventory["divine"].quantity if tracker.last_inventory else 0
    tracker.snapshot(divine(have), at(minute))
    enter(tracker, minute, seed)
    leave(tracker, minute + minutes)
    if read:
        tracker.snapshot(divine(have + gain), at(minute + minutes))
    else:
        tracker.return_failed(at(minute + minutes), "no_icons")
        tracker.inventory_moved()


def counts(stats):
    return tuple(stats["coverage"][state] for state in COUNTS)


@pytest.mark.parametrize("missing", [1, 2])
def test_tooltip_partial_confidence_survives_reopening_the_session(tmp_path, missing):
    from truediv.engine_quality import QualityMixin
    from truediv.sessions import SessionStore
    from truediv.store import RunStore

    path = tmp_path / "runs.db"
    store = RunStore(path)
    session = SessionStore(store).create("Test", T0)
    run = Run(1, "MapPit", 1, T0, at(5), entries=missing, loot=divine(3), missing_segments=missing,
              league="test", league_confirmed=True)
    run.tooltip_partial_segments = 1
    store.save(run, session)
    store.close()
    store = RunStore(path)
    payloads = Payloads(FakeCatalog())
    loaded = SessionStore(store).runs(session)[0]
    expected = ([{"code": "no_base", "count": 1}] if missing == 2 else []) + [{"code": "tooltip_partial", "count": 1}]
    for payload in (payloads.run(loaded, 0, False), payloads.record(store.history()[0])):
        seal = QualityMixin._confidence(QualityMixin(), payload, manual=set(), counts={})
        assert seal["reasons"] == expected and seal["level"] == "unknown"
    store.close()


# L4: rates only for confirmed maps, totals with coverage visible
def three_maps_with_an_unread_return():
    tracker = RunTracker()
    one_map(tracker, 0, 1)  # +6 in 10 min
    one_map(tracker, 20, 2, read=False)  # 10 min in a map whose return went unread
    one_map(tracker, 40, 3)  # +6 in 10 min
    return tracker


def test_unread_return_does_not_drag_the_session_rates_down():
    tracker = three_maps_with_an_unread_return()
    stats = tracker.session_stats(at(60))
    assert stats["loot_divine"] == 12 and stats["map_seconds"] == 30 * 60 and stats["runs"] == 3  # totals: all maps
    assert stats["rate_map"] == pytest.approx(36.0)  # 12 div in 20 min across the 2 confirmed maps (was 24)
    assert stats["rate_real"] == pytest.approx(18.0)  # the windows for the 2 confirmed maps: 20 + 20 min (was 12)
    live = session_stats(tracker, at(60), False)
    assert live["div_per_hour_map"] == pytest.approx(36.0) and live["div_per_hour_real"] == pytest.approx(18.0)
    assert counts(stats) == (0, 1, 2)


def test_map_in_progress_waits_and_does_not_move_the_rates():
    tracker = RunTracker(lambda: RunCost("profile", [CostLine("Waystone", 1, 1.0)], "T15", 1))
    one_map(tracker, 0, 1, gain=7)  # 6 profit in 10 min
    before = tracker.session_stats(at(15))
    tracker.snapshot(divine(7), at(19))
    enter(tracker, 20, 2)  # in the map, with the entry cost already charged
    stats = tracker.session_stats(at(29))
    assert stats["loot_divine"] == 5  # the total already deducts the in-progress map's cost
    assert stats["rate_map"] == before["rate_map"] == pytest.approx(36.0)  # was 15.8 and falling
    assert counts(stats) == (1, 0, 1)
    leave(tracker, 30)  # returned: the map keeps waiting until the read
    tracker.return_failed(at(30), "grid_timeout")
    assert counts(tracker.session_stats(at(31))) == (1, 0, 1)
    tracker.snapshot(divine(7), at(32))  # return read without drops: confirmed zero, with cost
    stats = tracker.session_stats(at(32))
    assert counts(stats) == (0, 0, 2)
    assert stats["rate_map"] == pytest.approx(5 / (20 / 60))


def test_run_payload_tells_waiting_from_zero_confirmed_and_partial():
    payloads, tracker = Payloads(FakeCatalog()), RunTracker()

    def state():
        run = tracker.runs[-1]
        return payloads.run(run, 0.0, run is tracker.current, tracker.waiting)["state"]

    tracker.snapshot(divine(3), at(0))
    enter(tracker, 0, 1)
    assert state() == "waiting"  # in the map
    leave(tracker, 10)
    tracker.return_failed(at(10), "grid_timeout")
    assert state() == "waiting"  # returned and the read is pending
    tracker.snapshot(divine(3), at(11))
    run = tracker.runs[-1]
    assert state() == "confirmed" and run.loot == {} and run is tracker.current  # confirmed zero, map still open
    enter(tracker, 12, 1)  # re-entry into the same map
    leave(tracker, 20)
    tracker.return_failed(at(20), "no_icons")
    tracker.inventory_moved()
    tracker.snapshot(divine(9), at(21))  # the late read does not verify the return
    assert state() == "partial" and run.missing_segments == 1
    enter(tracker, 30, 2)  # another map: the previous one closes as partial
    assert payloads.run(run, 0.0, False)["state"] == "partial" and state() == "waiting"


def test_stored_map_left_open_is_partial_and_closed_complete_is_confirmed(tmp_path):
    from truediv import coverage
    from truediv.coverage import RunState

    engine = FakeEngine(tmp_path)
    payloads = Payloads(FakeCatalog())
    closed = Run(1, "MapPit", 1, at(0), at(10), map_seconds=300, loot=divine(1))
    unread = Run(2, "MapPit", 2, at(10), at(20), map_seconds=300, loot=divine(1), missing_segments=1)
    orphan = Run(3, "MapPit", 3, at(20), None, map_seconds=300, loot=divine(1))  # the engine crashed with it open
    for run in (closed, unread, orphan):
        engine.store.save(run, engine.session_id)
    states = [payloads.record(record)["state"] for record in reversed(engine.store.history())]
    assert states == ["confirmed", "partial", "partial"]
    figures = coverage.stored_figures(engine.store.db, engine.session_id)[engine.session_id]
    assert [row.state for row in figures] == [RunState.CONFIRMED, RunState.PARTIAL, RunState.PARTIAL]
    # Per-map stats count exactly the confirmed and closed maps.
    assert [record["level"] for record in engine.store.stats_records(engine.session_id)] == ["firm", "unknown", "unknown"]
    assert aggregate(_rows(engine.store, None, engine.session_id))[0]["runs"] == 1


# L4: the displays agree
def test_live_session_history_and_receipt_agree_on_states_and_numbers(tmp_path):
    engine = ReceiptEngine(tmp_path)
    engine.tracker = three_maps_with_an_unread_return()
    enter(engine.tracker, 60, 4)  # a fourth map in progress
    for run in engine.tracker.runs:
        engine.store.save(run, engine.session_id)
    now = datetime.now().astimezone()
    live = engine.tracker.session_stats(now)
    engine.send(cmd="session_receipt")
    receipt = engine.emitted[-1]
    assert receipt["profit_divine"] == live["loot_divine"] == 12
    assert receipt["session_seconds"] == pytest.approx(live["session_seconds"], abs=2), "a mesma janela ao vivo e no recibo (L5)"
    assert receipt["map_seconds"] == pytest.approx(live["map_seconds"], abs=2)
    assert receipt["rate_map"] == pytest.approx(live["rate_map"]) == pytest.approx(36.0)
    assert receipt["rate_real"] == pytest.approx(session_stats(engine.tracker, now, False)["div_per_hour_real"], rel=1e-3)
    history = engine._history_runs(None, engine.session_id)
    assert sorted(run["state"] for run in history) == ["confirmed", "confirmed", "partial", "waiting"]
    assert receipt["coverage"] == live["coverage"] == {"waiting": 1, "partial": 1, "confirmed": 2, "counted": 2, "left_out": 1}
    assert receipt["profit_divine"] == sum(run["profit_divine"] for run in history)


def test_receipt_best_map_and_rates_ignore_a_partial_map(tmp_path):
    engine = ReceiptEngine(tmp_path)
    session = engine.session_id
    engine.store.save(Run(1, "MapPit", 1, at(0), at(10), map_seconds=600, loot=divine(2)), session)
    engine.store.save(Run(2, "MapIceCave", 2, at(10), at(20), entries=2, map_seconds=600, loot=divine(9),
                          missing_segments=1), session)  # one of the two entries went unread
    engine.send(cmd="session_new")  # close the session: its receipt comes from the database
    receipt = next(m for m in engine.emitted if m.get("type") == "session_receipt")
    assert receipt["maps"] == 2 and receipt["profit_divine"] == 11  # the total sums what was counted
    assert receipt["best_map"]["name"] == "Pit", "o melhor mapa sai dos confirmados"
    assert receipt["rate_map"] == pytest.approx(12.0)  # 2 div in 10 min in the confirmed map (was 33)
    assert receipt["rate_real"] == pytest.approx(12.0) and receipt["session_seconds"] == 20 * 60
    assert receipt["coverage"] == {"waiting": 0, "partial": 1, "confirmed": 1, "counted": 1, "left_out": 1}


def test_receipt_compares_rates_of_previous_sessions_by_the_same_rule(tmp_path):
    engine = ReceiptEngine(tmp_path)
    for index in range(3):  # 3 prior sessions: 6 confirmed div/h and a 1 h partial map with 30 div
        session = engine.session_id
        start = at(index * 600)
        # fixed date: otherwise the session starts on the real clock and is "later" than the current one (at(3000))
        engine.store.db.execute("UPDATE sessions SET started_at = ? WHERE id = ?", (start.isoformat(), session))
        engine.store.save(Run(1, "MapPit", 10 * index + 1, start, start + timedelta(hours=1), map_seconds=3600,
                              loot=divine(6)), session)
        engine.store.save(Run(2, "MapPit", 10 * index + 2, start + timedelta(hours=1), start + timedelta(hours=2),
                              map_seconds=3600, loot=divine(30), missing_segments=1), session)
        engine.send(cmd="session_new")
    session = engine.session_id
    engine.store.db.execute("UPDATE sessions SET started_at = ? WHERE id = ?", (at(3000).isoformat(), session))
    engine.store.save(Run(1, "MapPit", 99, at(3000), at(3060), map_seconds=3600, loot=divine(10)), session)
    engine.emitted.clear()
    engine.send(cmd="session_new")
    compare = next(m for m in engine.emitted if m.get("type") == "session_receipt")["compare"]
    assert compare["enough"] and compare["rate_p50"] == pytest.approx(6.0)  # was 18: (6 + 30) div in 2 h
    assert compare["rate_better_than"] == 100


# L5: time with the engine closed
def test_time_with_the_engine_closed_stays_out_of_the_resumed_session(tmp_path):
    first = FakeEngine(tmp_path)
    first.store.set_setting("session_on_open", "continue")
    one_map(first.tracker, 0, 1, minutes=30)  # 6 div in 30 min in the map
    first.tracker.close_session(at(40))  # the player closes the app 10 min after returning
    first._persist()
    stats = first.tracker.session_stats(at(40))
    assert stats["session_seconds"] == 40 * 60 and stats["rate_real"] == pytest.approx(9.0)
    first.store.close()

    engine = FakeEngine(tmp_path)  # next day: resume the same session
    assert len(engine.tracker.runs) == 1
    next_day = engine.tracker.session_stats(at(24 * 60))
    assert next_day["session_seconds"] == 40 * 60, "20 h com o motor fechado não são tempo de sessão"
    assert next_day["rate_real"] == pytest.approx(9.0)
    paused = session_stats(engine.tracker, at(24 * 60), True)
    assert paused["seconds"] == 30 * 60 and paused["div_per_hour_real"] == pytest.approx(12.0)  # without the 10 min in the Hideout
    one_map(engine.tracker, 24 * 60 + 5, 2, minutes=30)  # resumes playing: +6 in 30 min
    stats = engine.tracker.session_stats(at(24 * 60 + 35))
    assert stats["session_seconds"] == (40 + 30) * 60
    assert stats["rate_real"] == pytest.approx(12 / (70 / 60))


def test_receipt_of_a_resumed_session_uses_the_map_windows_not_the_calendar(tmp_path):
    engine = ReceiptEngine(tmp_path)
    session = engine.session_id
    engine.store.db.execute("UPDATE sessions SET started_at = ? WHERE id = ?", (at(-30).isoformat(), session))
    engine.store.save(Run(1, "MapPit", 1, at(0), at(40), map_seconds=1800, loot=divine(6), hideout_seconds=600), session)
    engine.store.save(Run(2, "MapPit", 2, at(1445), at(1475), map_seconds=1800, loot=divine(6)), session)  # next day
    engine.send(cmd="session_new")  # the session closes now, more than one day after the first map
    receipt = next(m for m in engine.emitted if m.get("type") == "session_receipt")
    assert receipt["session_seconds"] == 70 * 60, "janela = 40 min + 30 min de mapas, não o intervalo do calendário"
    assert receipt["rate_real"] == pytest.approx(12 / (70 / 60))
    engine.store.set_setting("pause_hideout", "1")  # the Hideout pause counts in the receipt as it does in the running total
    engine.send(cmd="session_receipt", session=session)
    assert engine.emitted[-1]["rate_real"] == pytest.approx(12 / (60 / 60))


def test_window_never_goes_negative_when_the_clock_goes_back():
    from truediv import coverage
    from truediv.coverage import RunState

    # Real database from 26/11: a session "ended" before it started (the Windows clock moved back 1 h).
    figures = coverage.Figures(RunState.CONFIRMED, 3.0, 0.0, 600.0, coverage.window_seconds(at(60), at(0), 600.0))
    assert figures.window_seconds == 600.0 and coverage.totals([figures])["rate_real"] == pytest.approx(18.0)


def _crashed_engine_with_an_open_map(tmp_path, started, *, read=True, open_mode=None, other_session=False):
    """The real `Engine` runs a map (10 min), and the process dies without closing the session. `read`:
    the return was read (6 divine). Without it, the entry waits for the return. `open_mode`: the saved
    choice for the next app opening. `other_session`: a different session is already active and the
    map's session was left open (database state from before startup settled the previous session)."""
    from test_late_read import HIDEOUT as HOME, open_engine

    engine = open_engine(tmp_path)
    tracker, back = engine.tracker, started + timedelta(minutes=10)
    tracker.snapshot(divine(0), started)
    for event in (AreaGenerated(started, "MapPit", 240446755), AreaLoaded(started, "MapPit", 240446755),
                  AreaGenerated(back, HOME, 1), AreaLoaded(back, HOME, 1)):
        tracker.feed(event)
    if read:
        read_id = engine.quality.add_read(back, "volta", engine.session_id, divine(6))
        tracker.snapshot(divine(6), back, ref=read_id)
        engine._after_read(read_id)
    engine._persist()
    if open_mode:
        engine.store.set_setting("session_on_open", open_mode)
    if other_session:
        engine._start_session("Outra", close=False)
    engine.store.close()
    return back


def test_map_left_open_by_a_crash_is_closed_at_the_last_seen_instant_when_reopened_later(tmp_path):
    from test_late_read import IN_HIDEOUT, IN_MAP, open_engine

    yesterday = datetime.now().astimezone() - timedelta(days=1)  # more than 30 min without the engine
    back = _crashed_engine_with_an_open_map(tmp_path, yesterday)
    engine = open_engine(tmp_path, *IN_MAP, *IN_HIDEOUT)
    run = engine.tracker.runs[-1]
    assert run.ended_at == back and engine.tracker.current is None, "fechado na última leitura, não na reabertura"
    stats = engine.tracker.session_stats(datetime.now().astimezone())
    assert stats["session_seconds"] == 10 * 60 and stats["rate_real"] == pytest.approx(36.0)
    assert run.missing_segments == 0 and engine.store.history()[0]["ended_at"] == back.isoformat()
    engine.store.close()


def test_map_left_open_by_a_quick_restart_stays_open_for_a_reentry(tmp_path):
    from test_late_read import IN_HIDEOUT, IN_MAP, open_engine

    now = datetime.now().astimezone()
    _crashed_engine_with_an_open_map(tmp_path, now - timedelta(minutes=20))  # the engine crashed and restarted mid-game
    engine = open_engine(tmp_path, *IN_MAP, *IN_HIDEOUT)
    run = engine.tracker.current
    assert run is not None and run.ended_at is None and run.missing_segments == 0
    engine.tracker.feed(AreaGenerated(now, "MapPit", 240446755))  # re-enter the same map: the same run, with no further cost
    engine.tracker.feed(AreaLoaded(now, "MapPit", 240446755))
    assert len(engine.tracker.runs) == 1 and run.entries == 2
    engine.store.close()


# L5 (A1): the session activated via the list or closed by app startup, with a map open
OTHER_MAP = ['Generating level 79 area "MapIceCave" with seed 555', "[SCENE] Set Source [Ice Cave]",
             "[LOADING SCREEN] (Ice Cave) Duration = 4.5 seconds"]


def _stored_run(engine, seed=240446755):
    return engine.store.db.execute("SELECT ended_at, entries, missing_segments FROM runs WHERE seed = ?", (seed,)).fetchone()


def _activate(engine, session_id):
    engine._session_command("session_activate", {"id": session_id})
    assert engine.session_id == session_id


def test_old_session_activated_from_the_list_closes_its_open_map_at_the_last_seen_instant(tmp_path):
    from test_late_read import IN_HIDEOUT, IN_MAP, open_engine

    yesterday = datetime.now().astimezone() - timedelta(days=1)
    back = _crashed_engine_with_an_open_map(tmp_path, yesterday, other_session=True)
    engine = open_engine(tmp_path, *IN_MAP, *IN_HIDEOUT)
    assert engine.session_id == 2 and _stored_run(engine)[0] is None  # the old session was left with the map open
    _activate(engine, 1)
    run = engine.tracker.runs[-1]
    assert run.ended_at == back and engine.tracker.current is None and run.missing_segments == 0
    stats = engine.tracker.session_stats(datetime.now().astimezone())
    assert stats["session_seconds"] == 10 * 60, "a noite com o motor fechado não é tempo da sessão retomada"
    assert stats["rate_real"] == pytest.approx(36.0)
    _activate(engine, 2)  # leaving the old session does not stamp the end of the map with the current time
    assert _stored_run(engine) == (back.isoformat(), 1, 0)
    engine.store.close()


def test_old_session_activated_from_the_list_marks_its_unread_entry_once(tmp_path):
    from test_late_read import IN_HIDEOUT, IN_MAP, open_engine

    yesterday = datetime.now().astimezone() - timedelta(days=1)
    back = _crashed_engine_with_an_open_map(tmp_path, yesterday, read=False, other_session=True)
    engine = open_engine(tmp_path, *IN_MAP, *IN_HIDEOUT)
    for _ in range(2):  # activating it again does not mark it again
        _activate(engine, 1)
        run = engine.tracker.runs[-1]
        assert (run.missing_segments, run.loot, run.ended_at) == (1, {}, back), "sem prova fica não lida, não zero em silêncio"
        assert engine._history_runs(None, 1)[0]["state"] == "partial"
        assert engine.tracker.session_stats(datetime.now().astimezone())["session_seconds"] == 10 * 60
        _activate(engine, 2)
    assert _stored_run(engine) == (back.isoformat(), 1, 1)
    engine.store.close()


@pytest.mark.parametrize("read, marked", [(True, 0), (False, 1)])
def test_app_opened_in_always_new_mode_settles_the_map_the_previous_session_left_open(tmp_path, read, marked):
    from test_late_read import IN_HIDEOUT, IN_MAP, open_engine

    yesterday = datetime.now().astimezone() - timedelta(days=1)
    back = _crashed_engine_with_an_open_map(tmp_path, yesterday, read=read, open_mode="new")
    engine = open_engine(tmp_path, *IN_MAP, *IN_HIDEOUT)  # starts a new session automatically
    assert engine.session_id == 2 and engine.tracker.runs == []
    assert _stored_run(engine) == (back.isoformat(), 1, marked), "a sessão anterior fecha com o mapa assentado"
    engine.store.close()


def test_app_opened_in_always_new_mode_inside_the_map_still_settles_the_previous_session(tmp_path):
    """The engine reopens while the player is still in the map and starts a new session. The old session
    closes, so its entry in progress is marked and the map cannot stay open forever."""
    from test_late_read import IN_MAP, open_engine

    recent = datetime.now().astimezone() - timedelta(minutes=5)
    _crashed_engine_with_an_open_map(tmp_path, recent, read=False, open_mode="new")
    engine = open_engine(tmp_path, *IN_MAP)
    ended, entries, missing = _stored_run(engine)
    assert engine.session_id == 2 and ended is not None and (entries, missing) == (1, 1)
    engine.store.close()


def test_recent_open_map_is_closed_when_the_player_is_already_inside_another_map(tmp_path):
    """Still within the window for re-entering an open map, but the player is in a different map. The old
    map closes, and the tracker does not treat the current map as the old one."""
    from test_late_read import IN_HIDEOUT, open_engine

    recent = datetime.now().astimezone() - timedelta(minutes=20)
    back = _crashed_engine_with_an_open_map(tmp_path, recent, other_session=True)
    engine = open_engine(tmp_path, *IN_HIDEOUT, *OTHER_MAP)
    _activate(engine, 1)
    assert engine.tracker.current is None and engine.tracker.runs[-1].ended_at == back
    assert not engine.tracker.waiting
    engine.store.close()


# L4 (M3): confidence follows map status
def _engine_with_a_read_map_and_one_in_progress(tmp_path):
    """Map 1 read (6 divine) and map 2 in progress in the real `Engine`. Also return the messages."""
    from test_late_read import HIDEOUT as HOME, open_engine

    engine, messages = open_engine(tmp_path), []
    engine.emit = messages.append
    tracker, start = engine.tracker, datetime.now().astimezone() - timedelta(minutes=30)
    tracker.snapshot(divine(0), start)
    for event in (AreaGenerated(start, "MapPit", 1), AreaLoaded(start, "MapPit", 1),
                  AreaGenerated(start + timedelta(minutes=10), HOME, 1), AreaLoaded(start + timedelta(minutes=10), HOME, 1)):
        tracker.feed(event)
    read_id = engine.quality.add_read(start + timedelta(minutes=10), "volta", engine.session_id, divine(6))
    tracker.snapshot(divine(6), start + timedelta(minutes=10), ref=read_id)
    engine._after_read(read_id)
    for event in (AreaGenerated(start + timedelta(minutes=12), "MapIceCave", 2),
                  AreaLoaded(start + timedelta(minutes=12), "MapIceCave", 2)):
        tracker.feed(event)
    engine._persist()
    return engine, messages, start


def _ask(engine, messages, command, kind):
    engine.commands.put({"cmd": command})
    assert engine._handle_commands() is False
    return next(m for m in reversed(messages) if m.get("type") == kind)


def _csv_confidence(engine, messages):
    import csv
    import io

    text = _ask(engine, messages, "session_csv", "session_csv")["text"]
    return [row[9] for row in list(csv.reader(io.StringIO(text[1:]), delimiter=";"))[1:]]


def test_waiting_map_is_never_firm_in_the_csv_or_in_the_confidence_counts(tmp_path):
    from test_late_read import HIDEOUT as HOME

    engine, messages, start = _engine_with_a_read_map_and_one_in_progress(tmp_path)
    tracker = engine.tracker

    for run in tracker.runs:  # no uncertainty: with the league confirmed, the map awaiting the return would be firm
        run.league, run.league_confirmed = "Runes of Aldur", True
    engine._persist()

    def counted(confidence):  # maps included in the count of firm and uncertain maps
        return sum(confidence["maps"].values())

    read_map, waiting_map = _csv_confidence(engine, messages)
    # The read map has its badge; the in-progress map used to get the same badge, as if it were a confirmed zero.
    assert read_map == "firme" and waiting_map == "aguardando a volta"
    assert counted(_ask(engine, messages, "session_receipt", "session_receipt")["confidence"]) == 1
    assert counted(engine._runs_confidence(tracker.runs)) == 1
    back = start + timedelta(minutes=20)
    tracker.feed(AreaGenerated(back, HOME, 1))
    tracker.feed(AreaLoaded(back, HOME, 1))
    assert _csv_confidence(engine, messages)[1] == "aguardando a volta"  # returned; the read has not come in yet
    read_id = engine.quality.add_read(back, "volta", engine.session_id, divine(6))
    tracker.snapshot(divine(6), back, ref=read_id)  # return read without drops: confirmed zero
    engine._after_read(read_id)
    engine._persist()
    assert _csv_confidence(engine, messages) == [read_map, read_map]
    assert counted(_ask(engine, messages, "session_receipt", "session_receipt")["confidence"]) == 2
    assert counted(engine._runs_confidence(tracker.runs)) == 2
    engine.store.close()


def test_session_with_only_a_waiting_map_has_no_confidence_yet(tmp_path):
    from test_late_read import open_engine

    engine = open_engine(tmp_path)
    engine.tracker.snapshot(divine(0), at(0))
    enter(engine.tracker, 0, 1)
    assert engine._runs_confidence(engine.tracker.runs) is None
    engine.store.close()


@pytest.mark.parametrize("mark,level", [({}, None), ({"league_confirmed": False}, "approx"), ({"missing_segments": 1}, "unknown"),
                                        ({"stale_baseline_entries": [1]}, "approx")], ids=["firme", "liga", "reentrada", "base velha"])
def test_waiting_map_is_out_of_the_firm_count_only(tmp_path, mark, level):
    """The map awaiting a return is still uncertain. Its uncertainty counts because its loot already read is in the total.
    The overlay (session badge) and receipt agree. Once its return is read, it counts like the others."""
    from test_late_read import HIDEOUT as HOME

    engine, messages, start = _engine_with_a_read_map_and_one_in_progress(tmp_path)
    tracker = engine.tracker
    read, run = tracker.runs
    for each in (read, run):
        each.league, each.league_confirmed = "Runes of Aldur", True
        each.cost = None
    for field, value in mark.items():
        setattr(run, field, value)
    engine._persist()

    def found(runs):
        return [(c["level"], c["maps"]) if c else None for c in (
            engine._runs_confidence(runs), _ask(engine, messages, "session_receipt", "session_receipt")["confidence"])]

    def marks(*levels):
        return max(levels, key=("firm", "approx", "unknown").index), {k: levels.count(k) for k in ("firm", "approx", "unknown")}

    assert tracker.waiting and tracker.current is run
    assert found(tracker.runs) == [marks(*(["firm", level] if level else ["firm"]))] * 2
    back = start + timedelta(minutes=20)
    for event in (AreaGenerated(back, HOME, 1), AreaLoaded(back, HOME, 1)):
        tracker.feed(event)
    read_id = engine.quality.add_read(back, "volta", engine.session_id, divine(6))
    tracker.snapshot(divine(6), back, ref=read_id)
    engine._after_read(read_id)
    engine._persist()
    assert found(tracker.runs) == [marks("firm", level or "firm")] * 2
    engine.store.close()


def test_receipt_of_a_session_with_only_a_waiting_map_has_no_seal(tmp_path):
    engine, messages, _ = _engine_with_a_read_map_and_one_in_progress(tmp_path)
    for run in engine.tracker.runs:
        run.league, run.league_confirmed, run.cost = "Runes of Aldur", True, None
    engine._persist()
    engine.store.db.execute("DELETE FROM runs WHERE ended_at IS NOT NULL")
    engine.store.db.commit()
    del engine.tracker.runs[0]
    assert engine._runs_confidence(engine.tracker.runs) is None
    assert _ask(engine, messages, "session_receipt", "session_receipt")["confidence"] is None
    engine.store.close()


def test_map_left_open_outside_the_tracker_is_partial_and_never_firm(tmp_path):
    from test_late_read import open_engine

    engine = open_engine(tmp_path)
    orphan = Run(1, "MapPit", 3, at(0), None, map_seconds=300, loot=divine(1))  # left open in another session
    engine.store.save(orphan, engine.sessions.create("Antiga", at(0)))
    record = engine._history_runs(None, None)[0]
    assert (record["state"], record["incomplete"], record["confidence"]["level"]) == ("partial", False, "unknown")
    engine.store.close()


def test_demo_links_the_return_read_without_saving_the_map_in_progress(tmp_path):
    """In demo mode, simulated sessions are slices of saved history. The map in progress cannot become
    another row in it (that would shift every session), but the return read stays linked."""
    from truediv.demo_quality import DemoQuality
    from truediv.store import RunStore

    store, tracker = RunStore(tmp_path / "demo.db"), RunTracker()
    quality = DemoQuality(store, FakeCatalog(), Payloads(FakeCatalog()), tracker, lambda message: None)
    quality.read(divine(0), at(0))
    enter(tracker, 0, 1)
    leave(tracker, 10)
    assert quality.read(divine(6), at(10), "volta") == divine(6)
    run = tracker.runs[-1]
    assert store.history() == [], "o mapa em andamento do demo não entra no histórico gravado"
    assert [entry.entry for entry in quality.quality.entries((run.started_at.isoformat(), run.seed))] == [1]
    store.close()


# B3: loading back into the same map is already the entry in progress
def test_loading_back_into_the_same_map_already_counts_as_waiting():
    tracker = RunTracker()
    tracker.snapshot(divine(3), at(0))
    enter(tracker, 0, 1)
    leave(tracker, 10)
    tracker.snapshot(divine(3), at(10))
    assert not tracker.waiting  # confirmed zero in the Hideout
    tracker.feed(AreaGenerated(at(12), "MapPit", 1))  # loading during re-entry: the status does not flicker
    assert tracker.waiting
    tracker.feed(AreaLoaded(at(12), "MapPit", 1))
    assert tracker.waiting and tracker.runs[-1].entries == 2
    leave(tracker, 20)
    tracker.snapshot(divine(3), at(20))
    tracker.feed(AreaGenerated(at(22), "MapPit", 2))  # loading another map: the current map stays confirmed until it closes
    assert not tracker.waiting
    tracker.feed(AreaGenerated(at(23), HIDEOUT, 1))  # canceled during loading and returned: nothing in progress
    assert not tracker.waiting
