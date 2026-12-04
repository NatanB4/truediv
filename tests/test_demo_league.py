"""League in demo mode (W7): switching league behaves as in the engine so the demo does not mislead testers."""

from test_league import ALDUR, RITES, T0, write_catalog
from truediv.catalog import LocalCatalog
from truediv.demo_league import OTHER_LEAGUE, DemoLeague
from truediv.demo_sessions import EMPTY_PERIOD
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.runs import Location, RunTracker


def open_map(tmp_path):
    league = DemoLeague(LocalCatalog(write_catalog(tmp_path / "cache")), T0)
    tracker = RunTracker(None, league.tag)
    tracker.feed(AreaGenerated(T0, "MapPit", 7))
    tracker.feed(AreaLoaded(T0, "MapPit", 7))
    return league, tracker


def test_switching_league_closes_the_open_map_and_leaves_the_map(tmp_path):
    league, tracker = open_map(tmp_path)
    assert (league.id, OTHER_LEAGUE) == (ALDUR, RITES) and tracker.current and tracker.location is Location.MAP
    version = tracker.version

    reply = league.handle({"league": RITES}, tracker)

    assert reply["type"] == "notice" and league.tag() == (RITES, True)
    run = tracker.runs[0]
    assert tracker.current is None and run.ended_at is not None and run.missing_segments == 1
    assert (tracker.location, tracker.area, tracker.since) == (Location.UNKNOWN, None, None)
    assert tracker.version > version  # the dashboard reloads the maps
    assert (run.league, run.league_confirmed) == (ALDUR, False)  # the completed map stays in the league where it was saved
    assert league.state(tracker.runs)["session"] == [{"league": ALDUR, "maps": 1}]

    tracker.feed(AreaGenerated(T0, "MapIceCave", 8))  # the next map belongs to the new league
    tracker.feed(AreaLoaded(T0, "MapIceCave", 8))
    assert (tracker.current.league, tracker.current.league_confirmed) == (RITES, True)


def test_statistics_keep_the_simulated_maps_in_their_league(tmp_path):
    league, tracker = open_map(tmp_path)
    periods = {"all": {"overall": {"runs": 12}}, "today": {"overall": {"runs": 3}}}
    shown = [{"league": name, "runs": 6, "left_out": 0} for name in (ALDUR, None)]
    assert league.buckets() == shown
    assert league.periods(None, periods) is periods

    league.handle({"league": RITES}, tracker)

    assert league.buckets() == shown  # they do not become part of the new league
    assert league.periods(None, periods) == {"all": EMPTY_PERIOD, "today": EMPTY_PERIOD}  # new league: no maps
    assert league.periods(ALDUR, periods) is periods and league.periods("unknown", periods) is periods


def test_confirming_the_league_in_use_does_not_close_the_map(tmp_path):
    league, tracker = open_map(tmp_path)
    reply = league.handle({"league": ALDUR}, tracker)
    assert reply == {
        "type": "notice", "code": "engine.league.confirmed", "params": {"league": ALDUR},
        "message": f"Liga confirmada: {ALDUR}."
    }
    assert tracker.current is not None and tracker.location is Location.MAP and tracker.current.league_confirmed
    assert league.handle({"league": "Liga Inventada"}, tracker)["type"] == "error"
