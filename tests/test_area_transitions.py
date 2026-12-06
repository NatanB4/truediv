"""League launch scenarios through a synthetic Client.txt and the live run state."""

from types import SimpleNamespace

import pytest

from test_runs import at, inv
from test_subareas import _go_lines
from truediv.engine_screen import ScreenMixin
from truediv.log_watcher import ClientTail
from truediv.payloads import display_area
from truediv.runs import Location, RunTracker

HIDEOUT = "HideoutConquerorsCitadel"
MAP = "MapCitadelOnFire"
BEFORE = inv(chaos=1, divine=1)
AFTER = inv(chaos=3, divine=2)
DROPS = inv(chaos=2, divine=1)


@pytest.fixture
def world(tmp_path):
    path = tmp_path / "Client.txt"
    path.touch()
    tail, tracker = ClientTail(path), RunTracker()

    def move(seconds, area, seed, *, loaded=True):
        lines = _go_lines(seconds, area, seed, area)
        if not loaded:
            lines = lines[:-1]
        with path.open("a", encoding="utf-8") as stream:
            stream.write("\n".join(lines) + "\n")
        arrival = tail.poll()
        for event in tail.drain():
            tracker.feed(event)
        return arrival

    return tracker, move


def capture_state(tracker):
    return ScreenMixin._visible_capture(SimpleNamespace(tracker=tracker, capture_status=None), at(800))


@pytest.mark.parametrize("hideout", [HIDEOUT, "PlayerSanctuaryNewStyle"])
def test_known_campaign_map_and_hideout_names(world, hideout):
    tracker, move = world
    assert move(0, "G8_TheConquerorsMarch", 10) is None
    assert tracker.location is Location.OTHER and not tracker.runs
    assert move(60, hideout, 20) is None
    assert tracker.location is Location.HIDEOUT
    assert display_area(tracker.area) == "Hideout"
    tracker.snapshot(BEFORE, at(70))
    assert move(120, MAP, 30) is None
    arrival = move(422, hideout, 20)
    assert (arrival.map_area, arrival.map_seed) == (MAP, 30)
    assert tracker.snapshot(AFTER, at(430)) == DROPS
    run, = tracker.runs
    assert (run.entries, run.map_seconds, run.missing_segments) == (1, 300, 0)


def test_canceled_unknown_load_preserves_the_passive_return_loot(world):
    tracker, move = world
    move(60, HIDEOUT, 20)
    tracker.snapshot(inv(chaos=4, divine=2), at(70))
    move(120, MAP, 30)
    assert move(422, "EndgameCitadelOnFire", 50, loaded=False) is None
    assert tracker.location is Location.LOADING and tracker.pending
    assert move(480, HIDEOUT, 20) is None  # The log did not establish a direct map-to-Hideout arrival.

    run, = tracker.runs
    assert tracker.snapshot(inv(chaos=4, divine=5), at(490)) == inv(divine=3)
    assert run.loot_divine == 3 and run.missing_segments == 0 and not tracker.pending


@pytest.mark.parametrize("unknown", ["EndgameCitadelOnFire", "PersonalRefugeNewStyle", "EndgameCitadelDowntown"])
@pytest.mark.parametrize("confirmed_hideout", [True, False])
def test_unknown_transition_waits_without_capture_or_credit(world, unknown, confirmed_hideout):
    tracker, move = world
    assert move(0, unknown, 10) is None
    assert tracker.location is Location.OTHER and not tracker.runs
    assert capture_state(tracker) is None
    move(60, HIDEOUT, 20)
    tracker.snapshot(BEFORE, at(70))
    move(120, MAP, 30)
    assert move(422, unknown, 50) is None
    run, = tracker.runs
    assert tracker.location is Location.OTHER and tracker.pending
    assert (run.map_seconds, run.loot) == (300, {})
    capture = capture_state(tracker)
    assert (capture["phase"], capture["reason"], capture["return_pending"]) == (
        "pending", "unclassified_transition", True)
    assert tracker.unclassified_transition == (at(424), unknown)
    assert tracker.credit_visible_return(AFTER, [], frozenset(), ()) is None
    assert tracker.snapshot(AFTER, at(430)) is None
    assert tracker.pending and run.loot == {}

    if confirmed_hideout:
        assert move(480, HIDEOUT, 20) is None  # Reaching the Hideout does not prove the route taken.
        assert tracker.pending and capture_state(tracker)["reason"] == "unclassified_transition"
        assert tracker.snapshot(AFTER, at(490)) is None
        assert tracker.last_inventory == AFTER and tracker.last_inventory_fresh
    else:
        tracker.close_session(at(480))
    assert not tracker.pending and run.missing_segments == 1 and run.loot == {}
    assert move(540, "MapConquerorsRedux", 60) is None
    assert tracker.current.area == "MapConquerorsRedux"


@pytest.mark.parametrize("destination", ["G8_TheConquerorsMarch", "G_Endgame_Town", "G1_town", "P1_Town", "Delirium_Act1Town"])
def test_known_non_hideout_transition_keeps_existing_pending_state(world, destination):
    tracker, move = world
    move(60, HIDEOUT, 20)
    tracker.snapshot(BEFORE, at(70))
    move(120, MAP, 30)
    assert move(422, destination, 50) is None
    assert tracker.location is Location.OTHER and tracker.pending
    assert capture_state(tracker)["reason"] is None
    tracker.close_session(at(480))
    assert tracker.runs[-1].missing_segments == 1 and not tracker.runs[-1].loot
