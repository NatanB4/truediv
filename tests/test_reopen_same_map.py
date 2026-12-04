"""F4 of the 28/11 audit: closing and reopening the app between re-entries continues the same map.

The map closes with the app (`quit` saves its end). On reopening, seeing the same map (area and seed) within
`REENTRY_WINDOW` continues the run. The strategy is charged and the tablet spends a use only once.
Client.txt lines are synthetic, in game format, with times near now (`quit` uses the clock).
"""

from datetime import datetime, timedelta

from ready_catalog import ready_catalog
from test_late_read import CACHE
from truediv.costs import CostLine, RunCost
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.runs import REENTRY_WINDOW, Location, RunTracker, Stack

MAP, OTHER_MAP, HIDEOUT = ("MapPit", 7, "Pit"), ("MapIceCave", 8, "Ice Cave"), ("HideoutSummit", 1, "Summit Hideout")
TABLET = "tablet:Breach Precursor Tablet"
PROFILE = {"name": "Breach", "components": [
    {"kind": "tablet", "label": "Breach Tablet", "price": 2, "unit": "div", "uses": 3, "quantity": 1, "item_id": TABLET}]}


def _lines(at, area, seed, scene):
    stamp = lambda moment: moment.astimezone().strftime("%Y/%m/%d %H:%M:%S")  # noqa: E731 - local time, as used by the game
    prefix = "1000 abc [DEBUG Client 4242]"
    return [f"{stamp(at)} {prefix} Generating level 80 area \"{area}\" with seed {seed}",
            f"{stamp(at)} {prefix} [SCENE] Set Source [{scene}]",
            f"{stamp(at + timedelta(seconds=2))} {prefix} [LOADING SCREEN] ({scene}) Duration = 2.5 seconds"]


def _engine(tmp_path, *steps):
    """The real `Engine` on the same database, with Client.txt reporting what the game did (`steps`: time and area)."""
    from truediv.engine import Engine

    log = tmp_path / "Client.txt"
    log.write_text("".join(f"{line}\n" for at, where in steps for line in _lines(at, *where)), encoding="utf-8")
    with ready_catalog():
        return Engine(log, CACHE, tmp_path / "live", tmp_path / "truediv.db", lambda message: None)


def _go(tracker, at, area, seed, _scene=None):
    tracker.feed(AreaGenerated(at, area, seed, 80))
    tracker.feed(AreaLoaded(at + timedelta(seconds=2), area, seed, 2.5))


def _tablet_uses(engine):
    return engine.costs.profiles()[0]["components"][0]["uses_spent"]


def _first_session(tmp_path, *, quit_inside: bool):
    """Baseline, entry into MapPit with the tablet strategy, and (unless `quit_inside`) a read return. Close via X.
    Return the closing time and what Client.txt contained up to then."""
    engine = _engine(tmp_path)
    engine.costs.handle("profile_save", {"profile": PROFILE}, engine.tracker)
    engine.costs.handle("profile_activate", {"id": engine.store.profiles()[0]["id"]}, engine.tracker)
    tracker, start = engine.tracker, datetime.now().astimezone() - timedelta(minutes=12)
    tracker.snapshot({"chaos": Stack(10, 0.1)}, start)
    _go(tracker, start + timedelta(minutes=1), *MAP)
    steps = [(start + timedelta(minutes=1), MAP)]
    if not quit_inside:
        _go(tracker, start + timedelta(minutes=6), *HIDEOUT)
        tracker.snapshot({"chaos": Stack(14, 0.1)}, start + timedelta(minutes=6))
        steps.append((start + timedelta(minutes=6), HIDEOUT))
    engine._persist()
    engine.commands.put({"cmd": "quit"})
    assert engine._handle_commands() is True
    closed = tracker.runs[-1].ended_at
    assert closed is not None and _tablet_uses(engine) == 1
    engine.store.close()
    return closed, steps


def test_reentry_after_closing_and_reopening_the_app_continues_the_map(tmp_path):
    closed, steps = _first_session(tmp_path, quit_inside=False)
    engine = _engine(tmp_path, *steps)  # reopened with player in the Hideout
    tracker = engine.tracker
    assert tracker.location is Location.HIDEOUT and tracker.current is None and len(tracker.runs) == 1
    tracker.snapshot({"chaos": Stack(14, 0.1)}, closed + timedelta(minutes=1))  # baseline after reopening
    _go(tracker, closed + timedelta(minutes=2), *MAP)
    _go(tracker, closed + timedelta(minutes=6), *HIDEOUT)
    assert tracker.snapshot({"chaos": Stack(20, 0.1)}, closed + timedelta(minutes=6)) == {"chaos": Stack(6, 0.1)}
    run = tracker.runs[-1]
    assert len(tracker.runs) == 1 and (run.entries, run.missing_segments) == (2, 0)
    assert run.loot == {"chaos": Stack(10, 0.1)} and run.cost.total == 2 / 3  # one use of the 2 div tablet with 3 uses
    assert _tablet_uses(engine) == 1, "a reentrada não gasta outro uso do tablet"
    engine._persist()
    assert [(row["entries"], row["ended_at"]) for row in engine.store.history()] == [(2, None)]
    engine.store.close()


def test_reentry_after_the_window_is_a_new_map_and_charges_again(tmp_path):
    closed, steps = _first_session(tmp_path, quit_inside=False)
    engine = _engine(tmp_path, *steps)
    _go(engine.tracker, closed + REENTRY_WINDOW + timedelta(minutes=1), *MAP)
    assert len(engine.tracker.runs) == 2 and _tablet_uses(engine) == 2
    engine.store.close()


def test_app_reopened_with_the_player_still_inside_continues_the_same_entry(tmp_path):
    closed, steps = _first_session(tmp_path, quit_inside=True)  # closing flagged the entry in progress
    engine = _engine(tmp_path, *steps)  # Client.txt shows the player in the map since before closing
    tracker, run = engine.tracker, engine.tracker.runs[-1]
    assert tracker.current is run and tracker.location is Location.MAP
    assert (run.entries, run.missing_segments) == (1, 0)  # the badge returns when the entry closes without a baseline
    _go(tracker, closed + timedelta(minutes=3), *HIDEOUT)
    assert tracker.snapshot({"chaos": Stack(30, 0.1)}, closed + timedelta(minutes=3)) is None
    assert (len(tracker.runs), run.entries, run.missing_segments) == (1, 1, 1)
    assert _tablet_uses(engine) == 1
    engine.store.close()


def test_entry_made_with_the_app_closed_is_counted_as_unread(tmp_path):
    closed, steps = _first_session(tmp_path, quit_inside=False)
    played = [(closed + timedelta(minutes=1), MAP), (closed + timedelta(minutes=4), HIDEOUT)]  # without the app
    engine = _engine(tmp_path, *steps, *played)
    tracker = engine.tracker
    tracker.snapshot({"chaos": Stack(40, 0.1)}, closed + timedelta(minutes=5))  # loot from that entry is here
    _go(tracker, closed + timedelta(minutes=6), *MAP)
    _go(tracker, closed + timedelta(minutes=9), *HIDEOUT)
    assert tracker.snapshot({"chaos": Stack(41, 0.1)}, closed + timedelta(minutes=9)) == {"chaos": Stack(1, 0.1)}
    run = tracker.runs[-1]
    assert len(tracker.runs) == 1 and (run.entries, run.missing_segments) == (3, 1)
    assert _tablet_uses(engine) == 1
    engine.store.close()


def test_other_map_seen_with_the_app_closed_never_reopens(tmp_path):
    closed, steps = _first_session(tmp_path, quit_inside=False)
    played = [(closed + timedelta(minutes=1), OTHER_MAP), (closed + timedelta(minutes=4), HIDEOUT)]
    engine = _engine(tmp_path, *steps, *played)
    _go(engine.tracker, closed + timedelta(minutes=6), *MAP)
    assert len(engine.tracker.runs) == 2 and _tablet_uses(engine) == 2
    engine.store.close()


def test_reopened_tracker_charges_one_map_once():
    """Reproduction: reopen the tracker with the session's maps (`engine_sessions._continue`)."""
    calls = []

    def pricing():
        calls.append(1)
        return RunCost("profile", [CostLine("Tablet", 1, 0.5)], "Estrat", 1)

    at = datetime(2026, 11, 28, 10, 0).astimezone()
    first = RunTracker(pricing)
    _go(first, at, "HideoutX", 1)
    _go(first, at + timedelta(minutes=1), "MapPit", 7)
    _go(first, at + timedelta(minutes=5), "HideoutX", 1)
    first.close_session(at + timedelta(minutes=6))
    second = RunTracker(pricing)
    second.runs, second.location = first.runs, first.location
    _go(second, at + timedelta(minutes=8), "MapPit", 7)
    assert [(r.area, r.seed, r.entries, r.cost_divine) for r in second.runs] == [("MapPit", 7, 2, 0.5)]
    assert len(calls) == 1


def test_reopened_inside_without_the_history_of_the_closing_counts_a_new_entry():
    """The Client.txt history read at startup (256 KiB) does not always reach the close. Without it, the entry in
    progress counts as new (the close's mark remains), and marks never outnumber entries."""
    at = datetime(2026, 11, 28, 10, 0).astimezone()
    first = RunTracker()
    _go(first, at, "MapPit", 7)
    first.close_session(at + timedelta(minutes=2))  # closed inside the map: flagged entry
    second = RunTracker()
    second.runs = first.runs
    second.replayed([], since=at + timedelta(minutes=5))  # history starts after the close
    second.resume("MapPit", 7, at + timedelta(minutes=6))
    run = second.current
    assert run is first.runs[0] and (run.entries, run.missing_segments) == (2, 1)
    _go(second, at + timedelta(minutes=8), "HideoutX", 1)
    second.snapshot({"chaos": Stack(5, 0.1)}, at + timedelta(minutes=8))
    assert (run.entries, run.missing_segments) == (2, 2)
