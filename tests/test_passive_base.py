"""Passive capture with real timing: dirty the baseline only for a change actually seen (live test on 2026-11-26).

- 08:13: the user added an item and closed quickly. Passive capture dirtied the baseline and return came out as `no_base`.
- 08:15: re-entry without opening the inventory. The fade from TrueDiv closing it dirtied the baseline.
"""

from datetime import timedelta

from types import SimpleNamespace

from mss.exception import ScreenShotError
import numpy as np
import pytest

from test_engine_capture import HIDEOUT, INVENTORIES, QUALITY, T0, FakeEngine, _Clock, _Desktop
from truediv import engine_capture
from truediv.capture import Capture, Outcome
from truediv.log_watcher import AreaGenerated, AreaLoaded, HideoutArrival
from truediv.read_quality import Assessment, Quality
from truediv.runs import Stack

A = np.full((50, 120, 3), 10, np.uint8)  # 13 items read
D = np.full((50, 120, 3), 30, np.uint8)  # same plus the 7 div item added in the Hideout
D2 = np.full((50, 120, 3), 35, np.uint8)  # item still being dragged
TIP_CELLS = tuple((r, c) for r in (2, 3) for c in (6, 7, 8))  # cells covered by the tooltip


def tooltip(frame):
    """The same inventory with a still tooltip over it. Covered cells have no artwork."""
    out = frame.copy()
    out[20:40, 60:90] = 40
    return out


TOOLTIP = tooltip(np.full((50, 120, 3), 10, np.uint8))  # over A
READY = SimpleNamespace(ready=True, missing=())
UNDER_TIP = SimpleNamespace(ready=False, missing=TIP_CELLS)
FADE = np.full((50, 120, 3), 70, np.uint8)  # inventory closing (grid disappearing)
FADE2 = np.full((50, 120, 3), 90, np.uint8)
CLOSED = np.full((50, 120, 3), 5, np.uint8)
M = np.full((50, 120, 3), 10, np.uint8)  # A + a new item in one cell (local manual change)
M[0:10, 30:40] = 200
M[0, 0] = 12  # only the fake read key
E = np.full((50, 120, 3), 50, np.uint8)  # cells under the tooltip area are empty
F = E.copy()  # E + new item from the stash in an empty cell under the tooltip area
F[22:28, 62:68] = 200
F[0, 0] = 55  # only the fake read key: 1 pixel does not change the thumbnail
TICK = 0.05  # the engine loop


def harness(monkeypatch):
    """Fake engine with simulated time and reads based on screen color (also used in test_hand_jump)."""
    clock = _Clock()
    monkeypatch.setattr(engine_capture.time, "monotonic", clock)
    monkeypatch.setattr(engine_capture, "inventory_is_open", lambda frame: frame is not CLOSED)
    monkeypatch.setattr(engine_capture, "art_report",
                        lambda frame: UNDER_TIP if (frame[25, 75] == 40).all() else READY)
    # Occupied cells: A, D, and D2 have items under the tooltip area; in E, those cells are empty.
    monkeypatch.setattr(engine_capture, "cell_art",
                        lambda frame: dict.fromkeys(TIP_CELLS) if int(frame[0, 0, 0]) in (10, 30, 35) else {})
    monkeypatch.setattr(engine_capture, "save_capture", lambda *args, **kwargs: None)
    INVENTORIES.update({30: {"chaos": Stack(10, 0.1), "divine": Stack(7, 1.0)},
                        35: {"chaos": Stack(10, 0.1)}, 70: {"chaos": Stack(10, 0.1)},
                        50: {"chaos": Stack(10, 0.1)}, 55: {"chaos": Stack(10, 0.1), "divine": Stack(7, 1.0)},
                        90: {"chaos": Stack(10, 0.1)}, 12: {"chaos": Stack(10, 0.1), "divine": Stack(7, 1.0)}})
    fake = FakeEngine()
    fake.clock, fake.desktop = clock, _Desktop()
    yield fake
    for key in (30, 35, 70, 50, 55, 90, 12):
        INVENTORIES.pop(key, None)
    QUALITY.clear()


@pytest.fixture
def eng(monkeypatch):
    yield from harness(monkeypatch)


def show(engine, frame, seconds):
    """Screen shows `frame` for `seconds`, with the engine loop calling passive capture every 50 ms."""
    engine.desktop.frame = frame
    for _ in range(round(seconds / TICK)):
        engine.clock.now += TICK
        engine._passive_check(engine.desktop)


def map_and_back(engine, monkeypatch, seed, frame, attempts=2):
    """Map and return with TrueDiv capture (opens and closes inventory: `attempts` key presses)."""
    at = T0 + timedelta(minutes=10 * seed)
    engine._leave_hideout()
    for event in (AreaGenerated(at, "MapPlantation", seed), AreaLoaded(at, "MapPlantation", seed),
                  AreaGenerated(at, HIDEOUT, 1), AreaLoaded(at, HIDEOUT, 1)):
        engine.tracker.feed(event)
        engine._track_base("map_exit")  # like Engine._feed_log
    monkeypatch.setattr(engine_capture, "capture_grid",
                        lambda *args: Capture(Outcome.CAPTURED, frame, attempts=attempts))
    engine._on_arrival(HideoutArrival(42, "MapPlantation", seed), engine.desktop)


@pytest.mark.parametrize("start", [50.0, 100.0])
def test_0813_item_put_in_hideout_and_closed_fast_becomes_the_base(eng, monkeypatch, start):
    eng.clock.now = start
    map_and_back(eng, monkeypatch, 1, A)  # full return: baseline A
    show(eng, CLOSED, 1.0)
    show(eng, A, 1.0)  # user opens the inventory
    eng.desktop.frame = D
    # The item is visible for exactly two samples. Poll at their deadlines so
    # rounding in the simulated 50 ms loop cannot skip the second sample.
    for _ in range(2):
        eng.clock.now = eng._passive.next_check
        eng._passive_check(eng.desktop)
    show(eng, CLOSED, 1.0)
    assert eng.tracker.last_inventory == INVENTORIES[30] and eng.tracker.last_inventory_fresh
    map_and_back(eng, monkeypatch, 2, D)  # no drops in the map
    run = eng.tracker.runs[-1]
    assert run.loot == {} and run.missing_segments == 0, "item posto no Hideout não é loot nem tira a base"


def test_0815_reentry_without_opening_keeps_the_return_as_base(eng, monkeypatch):
    show(eng, A, 0.5)  # baseline before the map
    show(eng, CLOSED, 0.5)
    map_and_back(eng, monkeypatch, 1, A)
    show(eng, FADE, 0.3)  # during TrueDiv's close, the grid still appears open and changed
    show(eng, CLOSED, 2.0)
    assert eng.tracker.last_inventory_fresh
    map_and_back(eng, monkeypatch, 1, A)  # re-entry into the same map without opening inventory
    run = eng.tracker.runs[-1]
    assert run.entries == 2 and run.loot == {} and run.missing_segments == 0


def test_tooltip_over_the_grid_neither_dirties_the_base_nor_counts_as_moved(eng, monkeypatch):
    map_and_back(eng, monkeypatch, 1, A)
    show(eng, CLOSED, 1.5)
    show(eng, A, 0.5)
    show(eng, TOOLTIP, 1.0)  # mouse resting on an item
    show(eng, A, 0.5)
    assert eng.tracker.last_inventory_fresh
    # With the return pending, the tooltip also does not block the read that resolves it.
    eng.tracker.feed(AreaGenerated(T0 + timedelta(hours=1), "MapPlantation", 9))
    eng.tracker.feed(AreaLoaded(T0 + timedelta(hours=1), "MapPlantation", 9))
    eng.tracker.feed(AreaGenerated(T0 + timedelta(hours=1, minutes=2), HIDEOUT, 1))
    eng.tracker.feed(AreaLoaded(T0 + timedelta(hours=1, minutes=2), HIDEOUT, 1))
    eng._passive = engine_capture._Passive()
    QUALITY[30] = Quality.PARTIAL
    show(eng, D, 0.3)  # return (D) read partially: still pending
    assert eng.tracker.pending
    QUALITY.clear()
    show(eng, tooltip(D), 1.0)  # tooltip over the same grid
    show(eng, D, 0.3)  # full reread resolves the return (tooltip is no inventory change)
    assert eng.tracker.runs[-1].loot == {"divine": Stack(7, 1.0)} and eng.tracker.runs[-1].missing_segments == 0


def test_0837_normal_close_with_animation_keeps_the_base(eng, monkeypatch):
    """Real sequence at 08:37 (a714730): full read, user closes (the grid disappears over a few frames that
    still register as open), enters the map, and returns unchanged."""
    eng.capture_log_path = None
    show(eng, A, 0.5)
    show(eng, CLOSED, 0.5)
    map_and_back(eng, monkeypatch, 1, A)
    show(eng, CLOSED, 1.5)
    show(eng, A, 1.0)  # opens: passive capture checks the grid
    for frame in (FADE, FADE2):  # closing: the grid disappears, with different frames at each check
        eng.desktop.frame = frame
        eng.clock.now += 0.1
        eng._passive_check(eng.desktop)
    show(eng, CLOSED, 0.5)
    assert eng.tracker.last_inventory_fresh
    eng._leave_hideout()
    map_and_back(eng, monkeypatch, 1, A)  # unchanged return
    run = eng.tracker.runs[-1]
    assert run.loot == {} and run.missing_segments == 0


def test_unsettled_frames_never_dirty_the_base(eng, monkeypatch):
    map_and_back(eng, monkeypatch, 1, A)
    show(eng, CLOSED, 1.5)
    show(eng, A, 0.5)
    for frame in (D2, D, D2):  # frames that never settle (dragging or fading out)
        eng.desktop.frame = frame
        eng.clock.now += 0.1
        eng._passive_check(eng.desktop)
    eng._leave_hideout()  # leaves with them: only a still frame confirms a change
    assert eng.tracker.last_inventory_fresh
    show(eng, D2, 0.1)
    show(eng, CLOSED, 0.3)
    assert eng.tracker.last_inventory_fresh


def test_dirty_and_clean_base_events_go_to_the_capture_log(eng, monkeypatch, tmp_path):
    import json

    from test_engine_capture import _StatusEngine
    monkeypatch.setattr(engine_capture, "median_comparison", lambda store, run: None)
    clock, desktop = eng.clock, eng.desktop
    eng = _StatusEngine()  # with the real _snapshot
    eng.clock, eng.desktop = clock, desktop
    eng.capture_log_path = tmp_path / "capture_log.jsonl"
    show(eng, A, 0.5)  # baseline
    show(eng, CLOSED, 0.5)
    map_and_back(eng, monkeypatch, 1, A)
    show(eng, CLOSED, 1.5)
    show(eng, A, 0.5)
    show(eng, tooltip(D), 0.6)  # still change under a tooltip: cannot read
    show(eng, CLOSED, 0.5)
    events = [(r.get("event"), r.get("reason")) for r in map(json.loads, eng.capture_log_path.read_text().splitlines())
              if r.get("event") in ("dirty", "base_clean")]
    # The still grid under the tooltip differs outside covered cells: changed (confirmed by a still frame).
    assert events == [("base_clean", None), ("dirty", "map_exit"), ("base_clean", None), ("dirty", "moved")]


def test_last_settled_partial_grid_is_reread_when_the_inventory_closes(eng, monkeypatch):
    seen = []

    def assess(frame, result):  # first D read partial (new uncertain item); second already complete
        seen.append(int(frame[0, 0, 0]))
        partial = seen.count(30) == 1 and int(frame[0, 0, 0]) == 30
        return Assessment(Quality.PARTIAL if partial else Quality.COMPLETE, new_uncertain=int(partial))

    eng._assess = assess
    map_and_back(eng, monkeypatch, 1, A)
    show(eng, CLOSED, 1.5)
    show(eng, A, 0.5)
    show(eng, D, 0.3)  # still: read, but partial; reread waits for the minimum interval
    assert not eng.tracker.last_inventory_fresh
    show(eng, CLOSED, 0.2)  # close before the interval: read the last still frame immediately
    assert eng.tracker.last_inventory == INVENTORIES[30] and eng.tracker.last_inventory_fresh


def test_screenshot_error_does_not_dirty_the_base(eng, monkeypatch):
    map_and_back(eng, monkeypatch, 1, A)
    show(eng, CLOSED, 1.5)

    def broken(window):
        raise ScreenShotError("falhou")

    monkeypatch.setattr(eng.desktop, "grab_grid", broken)
    show(eng, A, 1.0)
    assert eng.tracker.last_inventory_fresh


def test_stash_then_tooltip_then_close_keeps_the_change_and_dirties_the_base(eng, monkeypatch):
    show(eng, A, 0.5)
    show(eng, CLOSED, 0.5)
    map_and_back(eng, monkeypatch, 1, A)
    show(eng, CLOSED, 1.5)
    show(eng, A, 0.5)
    show(eng, D2, 0.1)  # take orbs from the stash: the grid changes
    show(eng, tooltip(D), 0.6)  # rest the mouse on an item: still tooltip
    show(eng, CLOSED, 0.5)  # close with the cursor still there
    assert not eng.tracker.last_inventory_fresh and eng.capture_status["reason"] == "no_base"
    map_and_back(eng, monkeypatch, 2, D)  # no drops: the item came from the stash
    run = eng.tracker.runs[-1]
    assert run.loot == {} and run.missing_segments == 1


def test_only_tooltip_then_close_keeps_the_base(eng, monkeypatch):
    show(eng, A, 0.5)
    show(eng, CLOSED, 0.5)
    map_and_back(eng, monkeypatch, 1, A)
    show(eng, CLOSED, 1.5)
    show(eng, A, 0.5)
    show(eng, TOOLTIP, 0.6)
    show(eng, CLOSED, 0.5)
    assert eng.tracker.last_inventory_fresh
    map_and_back(eng, monkeypatch, 1, A)
    assert eng.tracker.runs[-1].missing_segments == 0 and eng.tracker.runs[-1].loot == {}


def _failed_return(eng, monkeypatch):
    show(eng, A, 0.5)
    show(eng, CLOSED, 0.5)
    at = T0 + timedelta(minutes=10)
    eng._leave_hideout()
    for event in (AreaGenerated(at, "MapPlantation", 1), AreaLoaded(at, "MapPlantation", 1),
                  AreaGenerated(at, HIDEOUT, 1), AreaLoaded(at, HIDEOUT, 1)):
        eng.tracker.feed(event)
    # The grid did not appear (no key response): the inventory never came into view for capture.
    monkeypatch.setattr(engine_capture, "capture_grid", lambda *args: Capture(Outcome.GRID_TIMEOUT, attempts=1))
    eng._on_arrival(HideoutArrival(42, "MapPlantation", 1), eng.desktop)
    show(eng, CLOSED, 1.5)
    assert eng.tracker.pending


def test_pending_return_opened_and_moved_right_away_is_never_resolved(eng, monkeypatch):
    _failed_return(eng, monkeypatch)
    show(eng, A, 0.1)  # open (one frame) and immediately ctrl-click items out, without letting the image settle
    show(eng, D2, 0.1)
    show(eng, D, 0.5)  # settles
    run = eng.tracker.runs[-1]
    assert run.loot == {} and run.missing_segments == 1 and not eng.tracker.pending
    assert eng.tracker.last_inventory == INVENTORIES[30] and eng.tracker.last_inventory_fresh


def test_pending_return_with_tooltip_then_moved_is_never_resolved(eng, monkeypatch):
    _failed_return(eng, monkeypatch)
    show(eng, TOOLTIP, 0.5)  # open with the mouse over an item: still tooltip
    show(eng, D2, 0.1)  # remove items
    show(eng, D, 0.5)  # settles
    run = eng.tracker.runs[-1]
    assert run.loot == {} and run.missing_segments == 1
    assert eng.tracker.last_inventory == INVENTORIES[30] and eng.tracker.last_inventory_fresh


def test_new_item_dropped_under_its_own_tooltip_is_a_change_not_a_tooltip(eng, monkeypatch):
    show(eng, E, 0.5)
    show(eng, CLOSED, 0.5)
    map_and_back(eng, monkeypatch, 1, E)  # full return: baseline E (cell under the tooltip is empty)
    show(eng, CLOSED, 1.5)
    show(eng, E, 0.5)
    show(eng, tooltip(F), 0.6)  # drop the item, and its tooltip appears in the first changed frame
    show(eng, CLOSED, 0.5)  # close with the cursor still over it
    assert not eng.tracker.last_inventory_fresh and eng.capture_status["reason"] == "no_base"
    map_and_back(eng, monkeypatch, 2, F)  # no drops: the item came from the stash
    run = eng.tracker.runs[-1]
    assert run.loot == {} and run.missing_segments == 1
