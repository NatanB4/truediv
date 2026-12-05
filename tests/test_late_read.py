"""Return without a certified frame (L2): a late read closes the entry only with evidence.

Return capture failed without an image, and passive capture reads the grid later. This read counts as the
return only if the engine can guarantee that the inventory did not change out of view. An item taken from the stash
(or acquired by trade or purchase) never becomes loot. An entry without evidence stays unread
(`missing_segments`), with manual baseline selection still available.

Same harness as test_passive_base.py: simulated time at the engine loop's 50 ms step.
"""

from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from ready_catalog import ready_catalog
from test_capture import NO_ART, Clock, Game, _run
from test_engine_capture import HIDEOUT, INVENTORIES, QUALITY, T0, _StatusEngine
from test_passive_base import A, CLOSED, D, TOOLTIP, harness, show
from truediv import engine_capture, engine_proof
from truediv.capture import Capture, Outcome
from truediv.log_watcher import AreaGenerated, AreaLoaded, HideoutArrival
from truediv.read_quality import Quality
from truediv.runs import Stack

STASH = {"divine": Stack(7, 1.0)}  # D = A + 7 divine that were not in the inventory on arrival


@pytest.fixture
def eng(monkeypatch):
    for engine in harness(monkeypatch):
        # The harness's fake occupied cells also apply to the first frame after opening.
        monkeypatch.setattr(engine_proof, "cell_art", engine_capture.cell_art)
        yield engine


def back_from_map(eng, monkeypatch, capture: Capture):
    """Baseline A read in the Hideout, one map, and the return with the given capture (no frame)."""
    show(eng, A, 0.5)
    show(eng, CLOSED, 0.5)
    at = T0 + timedelta(minutes=10)
    eng._leave_hideout()
    for event in (AreaGenerated(at, "MapPlantation", 1), AreaLoaded(at, "MapPlantation", 1),
                  AreaGenerated(at, HIDEOUT, 1), AreaLoaded(at, HIDEOUT, 1)):
        eng.tracker.feed(event)
    monkeypatch.setattr(engine_capture, "capture_grid", lambda *args: capture)
    eng._on_arrival(HideoutArrival(42, "MapPlantation", 1), eng.desktop)
    assert eng.tracker.pending
    return eng.tracker.runs[-1]


def assert_unread(eng, run):
    """The entry closed flagged and without loot. The late read becomes only the next map's baseline."""
    assert run.loot == {} and run.missing_segments == 1 and not eng.tracker.pending
    assert eng.tracker.last_inventory == INVENTORIES[30] and eng.tracker.last_inventory_fresh


def test_capture_exhausting_the_icon_wait_reaches_the_partial_return_path(eng, monkeypatch):
    clock = Clock()
    capture = _run(clock, Game(clock, is_open=True, loading=((0.0, NO_ART),)))
    monkeypatch.setitem(INVENTORIES, int(NO_ART[0, 0, 0]), {})
    monkeypatch.setitem(QUALITY, int(NO_ART[0, 0, 0]), Quality.PARTIAL)
    engine = _StatusEngine()
    engine.clock, engine.desktop = eng.clock, eng.desktop
    run = back_from_map(engine, monkeypatch, capture)
    assert engine.capture_status["phase"] == "pending" and engine.capture_status["reason"] == "blank_cells"
    assert engine._return_image[0] is NO_ART
    assert engine.tracker.return_provable and run.missing_segments == 0


@pytest.mark.parametrize("capture", [
    # Stash opened on arrival: the image never settled (the player removed items), so capture gave up.
    lambda: Capture(Outcome.GRID_TIMEOUT, seen_open=True),
    # TrueDiv opened the inventory and the game lost focus before a still frame.
    lambda: Capture(Outcome.NO_FOCUS, attempts=1, seen_open=True),
], ids=["unstable_grid", "no_focus_with_grid"])
def test_capture_that_saw_the_grid_without_a_frame_is_never_closed_by_a_late_read(eng, monkeypatch, capture):
    run = back_from_map(eng, monkeypatch, capture())
    show(eng, CLOSED, 1.0)
    show(eng, D, 0.5)  # when passive capture sees the grid again, the 7 divine from the stash are already in the inventory
    assert_unread(eng, run)


def test_capture_error_without_knowing_what_was_seen_is_never_closed_by_a_late_read(eng, monkeypatch):
    show(eng, A, 0.5)
    show(eng, CLOSED, 0.5)
    at = T0 + timedelta(minutes=10)
    eng._leave_hideout()
    for event in (AreaGenerated(at, "MapPlantation", 1), AreaLoaded(at, "MapPlantation", 1),
                  AreaGenerated(at, HIDEOUT, 1), AreaLoaded(at, HIDEOUT, 1)):
        eng.tracker.feed(event)

    def broken(*args):
        raise OSError("a janela do jogo ficou indisponível no meio da captura")

    monkeypatch.setattr(engine_capture, "capture_grid", broken)
    eng._on_arrival(HideoutArrival(42, "MapPlantation", 1), eng.desktop)
    show(eng, D, 0.5)
    assert_unread(eng, eng.tracker.runs[-1])


@pytest.mark.parametrize("capture", [
    Capture(Outcome.GRID_TIMEOUT, attempts=1),  # the key did not open the grid (chat open)
    Capture(Outcome.NO_FOCUS),  # the game lost focus during loading: nothing was seen
    Capture(Outcome.KEY_BLOCKED),
], ids=["grid_timeout", "no_focus", "key_blocked"])
def test_capture_that_never_saw_the_grid_is_still_recovered_by_the_first_read(eng, monkeypatch, capture):
    run = back_from_map(eng, monkeypatch, capture)
    show(eng, CLOSED, 1.0)  # inventory stayed closed in view of passive capture the whole time
    show(eng, D, 0.5)  # first opening: this is the arrival grid (the 7 divine dropped in the map)
    assert run.loot == STASH and run.missing_segments == 0 and not eng.tracker.pending


def test_key_that_opened_nothing_leaves_no_blind_second_after_the_failure(eng, monkeypatch):
    run = back_from_map(eng, monkeypatch, Capture(Outcome.GRID_TIMEOUT, attempts=1))  # the key typed a letter in chat
    show(eng, A, 0.3)  # the player opens the stash immediately after: the arrival grid, without drops
    show(eng, D, 1.0)  # and takes 7 divine from the stash within the first second
    assert run.loot == {} and run.missing_segments == 0, "a chegada foi lida na primeira imagem: zero confirmado"
    assert eng.tracker.last_inventory == INVENTORIES[30] and eng.tracker.last_inventory_fresh  # the divine count only toward the baseline


def test_opening_closed_under_a_tooltip_ends_the_recovery(eng, monkeypatch):
    run = back_from_map(eng, monkeypatch, Capture(Outcome.GRID_TIMEOUT, attempts=1))
    show(eng, CLOSED, 1.0)
    show(eng, TOOLTIP, 0.5)  # arrival grid (A) visible but with the mouse over it: unreadable
    show(eng, CLOSED, 0.5)  # closes before a complete read
    assert eng.tracker.pending
    show(eng, D, 0.5)  # reopens with 7 divine absent from the earlier visible grid
    assert_unread(eng, run)


def test_partial_read_then_close_ends_the_recovery(eng, monkeypatch):
    run = back_from_map(eng, monkeypatch, Capture(Outcome.GRID_TIMEOUT, attempts=1))
    show(eng, CLOSED, 1.0)
    QUALITY[10] = Quality.PARTIAL
    show(eng, A, 0.5)  # passive capture gets a partial read of the arrival grid. The return stays pending.
    assert eng.tracker.pending
    show(eng, CLOSED, 0.5)  # closes before a complete read
    QUALITY.clear()
    show(eng, D, 0.5)  # the next grid already contains the 7 divine from the stash
    assert_unread(eng, run)


def test_partial_read_completed_in_the_same_opening_still_recovers_the_return(eng, monkeypatch):
    run = back_from_map(eng, monkeypatch, Capture(Outcome.GRID_TIMEOUT, attempts=1))
    show(eng, CLOSED, 1.0)
    QUALITY[30] = Quality.PARTIAL
    show(eng, D, 0.3)  # arrival grid partially read (new item still unread)
    assert eng.tracker.pending
    QUALITY.clear()
    show(eng, D, 1.0)  # same opening, same grid: the full reread closes the return
    assert run.loot == STASH and run.missing_segments == 0 and not eng.tracker.pending


def test_quick_open_and_close_without_a_still_frame_keeps_the_recovery(eng, monkeypatch):
    run = back_from_map(eng, monkeypatch, Capture(Outcome.GRID_TIMEOUT, attempts=1))
    show(eng, CLOSED, 1.0)
    show(eng, D, 0.05)  # one frame only: no still unread view
    show(eng, CLOSED, 0.5)
    show(eng, D, 0.5)
    assert run.loot == STASH and run.missing_segments == 0


def _blind(eng, monkeypatch, seconds):
    """Screen capture fails for `seconds` (the player keeps playing and the engine sees nothing)."""
    from mss.exception import ScreenShotError

    def failing(window):
        raise ScreenShotError("tela indisponível")

    monkeypatch.setattr(eng.desktop, "grab_grid", failing, raising=False)
    show(eng, CLOSED, seconds)
    monkeypatch.undo()


@pytest.fixture
def blind_eng(monkeypatch):
    """Like `eng`, with its own monkeypatch so the screen failure can be undone mid-test."""
    for engine in harness(monkeypatch):
        monkeypatch.setattr(engine_proof, "cell_art", engine_capture.cell_art)
        yield engine


def test_engine_that_could_not_see_the_screen_ends_the_recovery(blind_eng, monkeypatch):
    """Return without a frame. The screen stays uncaptured while the player opens the stash and takes 7 divine.
    The first grid passive capture sees already contains the items taken out of the stash, so this read cannot prove arrival."""
    run = back_from_map(blind_eng, monkeypatch, Capture(Outcome.GRID_TIMEOUT, attempts=1))
    show(blind_eng, CLOSED, 1.0)
    with pytest.MonkeyPatch.context() as patch:
        _blind(blind_eng, patch, 1.0)
    show(blind_eng, D, 0.5)
    assert_unread(blind_eng, run)


def test_two_missed_screenshots_do_not_cost_the_read(blind_eng, monkeypatch):
    run = back_from_map(blind_eng, monkeypatch, Capture(Outcome.GRID_TIMEOUT, attempts=1))
    show(blind_eng, CLOSED, 1.0)
    with pytest.MonkeyPatch.context() as patch:
        _blind(blind_eng, patch, 0.1)  # two passive checks (one every 0.1 s): nobody changes the stash during them
    show(blind_eng, CLOSED, 0.5)
    show(blind_eng, D, 0.5)
    assert run.loot == STASH and run.missing_segments == 0


def test_blind_screen_goes_to_the_capture_log(blind_eng, monkeypatch, tmp_path):
    import json

    blind_eng.capture_log_path = tmp_path / "capture_log.jsonl"
    back_from_map(blind_eng, monkeypatch, Capture(Outcome.GRID_TIMEOUT, attempts=1))
    with pytest.MonkeyPatch.context() as patch:
        _blind(blind_eng, patch, 1.0)
    lines = [json.loads(line) for line in blind_eng.capture_log_path.read_text().splitlines()]
    assert [(line.get("reason"), line.get("pending")) for line in lines if line.get("event") == "dirty"] == [
        ("screen_blind", True)]


def test_engine_loop_stalled_for_seconds_ends_the_recovery(eng, monkeypatch):
    """The engine loop stopped for 5 s (disk, sleep) with the return pending. That is enough time to open the stash,
    change it, and close it without the engine seeing."""
    run = back_from_map(eng, monkeypatch, Capture(Outcome.GRID_TIMEOUT, attempts=1))
    show(eng, CLOSED, 1.0)
    eng.clock.now += 5.0
    show(eng, D, 0.5)
    assert_unread(eng, run)


def test_long_wait_with_the_engine_watching_still_recovers(eng, monkeypatch):
    run = back_from_map(eng, monkeypatch, Capture(Outcome.GRID_TIMEOUT, attempts=1))
    show(eng, CLOSED, 120.0)  # two minutes with the inventory closed and passive capture checking every 0.1 s
    show(eng, D, 0.5)
    assert run.loot == STASH and run.missing_segments == 0


def test_unproven_return_goes_to_the_capture_log_with_its_reason(eng, monkeypatch, tmp_path):
    import json

    eng.capture_log_path = tmp_path / "capture_log.jsonl"
    back_from_map(eng, monkeypatch, Capture(Outcome.NO_ICONS))
    lines = [json.loads(line) for line in eng.capture_log_path.read_text().splitlines()]
    failed = next(line for line in lines if line.get("trigger") == "return")
    assert failed["reason"] == "no_icons" and failed["seen_open"] is True and failed["quality"] == "failed"
    assert [(line.get("event"), line.get("reason"), line.get("pending")) for line in lines if line.get("event")][-1] == (
        "dirty", "capture_saw_grid", True)


# Engine reopened with a map open: the entry without a read return is flagged exactly once.
CACHE = Path(__file__).resolve().parents[1] / "data" / "cache"
PREFIX = "2026/11/23 05:08:09 123794375 2caa22f9 [DEBUG Client 34116] "
IN_MAP = ['Generating level 79 area "MapPit" with seed 240446755', "[SCENE] Set Source [Pit]",
          "[LOADING SCREEN] (Pit) Duration = 9.65118 seconds"]
IN_HIDEOUT = ['Generating level 65 area "HideoutRemidusMonastery_" with seed 1',
              "[SCENE] Set Source [Saints End Monastery Hideout]",
              "[LOADING SCREEN] (Saints End Monastery Hideout) Duration = 2.50205 seconds"]


def open_engine(tmp_path, *client_lines):
    """The real `Engine` on a temporary database, with Client.txt reporting the game's location."""
    from truediv.engine import Engine

    log = tmp_path / "Client.txt"
    log.write_text("".join(f"{PREFIX}{line}\n" for line in client_lines), encoding="utf-8")
    with ready_catalog():
        return Engine(log, CACHE, tmp_path / "live", tmp_path / "truediv.db", lambda message: None)


def play_until_the_return(engine, *, read_return: bool):
    """Baseline read, entry into MapPit, then return to Hideout. With `read_return`, the return was read and saved."""
    tracker, at = engine.tracker, T0 + timedelta(minutes=10)
    tracker.snapshot({"chaos": Stack(10, 0.1)}, T0)
    for event in (AreaGenerated(at, "MapPit", 240446755), AreaLoaded(at, "MapPit", 240446755),
                  AreaGenerated(at + timedelta(minutes=5), HIDEOUT, 1), AreaLoaded(at + timedelta(minutes=5), HIDEOUT, 1)):
        tracker.feed(event)
    if read_return:
        back = {"chaos": Stack(14, 0.1)}
        read_id = engine.quality.add_read(at + timedelta(minutes=5), "volta", engine.session_id, back)
        tracker.snapshot(back, at + timedelta(minutes=5), ref=read_id)
        engine.quality.link_return(read_id, tracker.last_return)
    engine._persist()
    engine.store.close()  # the process dies here: without `quit`, the session was never closed


def test_reopened_engine_marks_the_entry_left_without_a_return_read(tmp_path):
    play_until_the_return(open_engine(tmp_path), read_return=False)  # the return failed and the engine crashed
    engine = open_engine(tmp_path, *IN_MAP, *IN_HIDEOUT)  # reopen with the player in the Hideout
    run = engine.tracker.runs[-1]
    assert run.missing_segments == 1 and run.loot == {}, "entrada sem prova fica não lida, não some em silêncio"
    assert engine.store.history()[0]["missing_segments"] == 1
    engine.tracker.snapshot({"chaos": Stack(30, 0.1)}, T0 + timedelta(hours=1))  # the late read is just the baseline
    assert run.loot == {} and run.missing_segments == 1
    engine.store.close()
    again = open_engine(tmp_path, *IN_MAP, *IN_HIDEOUT)  # reopening again does not flag it again
    assert again.tracker.runs[-1].missing_segments == 1
    again.store.close()


def test_reopened_engine_keeps_an_entry_whose_return_was_read(tmp_path):
    play_until_the_return(open_engine(tmp_path), read_return=True)
    engine = open_engine(tmp_path, *IN_MAP, *IN_HIDEOUT)
    run = engine.tracker.runs[-1]
    assert run.missing_segments == 0 and run.loot == {"chaos": Stack(4, 0.1)}
    engine.store.close()


def test_reopened_engine_inside_the_same_map_marks_the_entry_only_at_the_return(tmp_path):
    play_until_the_return(open_engine(tmp_path), read_return=False)
    engine = open_engine(tmp_path, *IN_MAP)  # the player re-entered and is still in the map
    run = engine.tracker.runs[-1]
    assert run.missing_segments == 0  # the current entry continues; its return is what gets marked (no baseline)
    engine.store.close()


def test_reopened_map_with_a_previously_saved_base_reports_the_restart(tmp_path):
    engine = open_engine(tmp_path)
    tracker = engine.tracker
    base = {"chaos": Stack(10, 0.1)}
    read_id = engine.quality.add_read(T0, "passiva", engine.session_id, base)
    tracker.snapshot(base, T0, ref=read_id)
    at = T0 + timedelta(minutes=1)
    for event in (AreaGenerated(at, "MapPit", 240446755), AreaLoaded(at, "MapPit", 240446755)):
        tracker.feed(event)
    engine._persist()
    assert engine._visible_capture(at)["base_at"] is not None
    engine.store.close()

    reopened = open_engine(tmp_path, *IN_MAP)
    try:
        emitted = []
        reopened.emit = emitted.append
        reopened.publish(force=True)
        state = next(reply for reply in reversed(emitted) if reply["type"] == "state")
        assert state["capture"]["reason"] == "base_lost_on_restart"
    finally:
        reopened.store.close()


def test_unproven_return_shows_its_own_reason_and_becomes_a_notice(eng, monkeypatch, tmp_path):
    """State and log report the exact reason (rather than "no baseline"), and the warnings box offers manual baseline selection."""
    import json

    from test_engine_capture import _StatusEngine
    from truediv.notices import LOST_RETURN

    monkeypatch.setattr(engine_capture, "median_comparison", lambda store, run: None)
    clock, desktop = eng.clock, eng.desktop
    eng = _StatusEngine()  # with the real `_snapshot`: state.capture and the log line for the read
    eng.clock, eng.desktop = clock, desktop
    eng.capture_log_path = tmp_path / "capture_log.jsonl"
    back_from_map(eng, monkeypatch, Capture(Outcome.NO_ICONS))
    show(eng, CLOSED, 1.0)
    show(eng, D, 0.5)
    status = eng.capture_status
    assert status["phase"] == "base" and status["reason"] == "return_unproven" and not status["return_pending"]
    assert status["reason"] in LOST_RETURN
    reads = [json.loads(line) for line in eng.capture_log_path.read_text().splitlines()]
    assert [r["reason"] for r in reads if r.get("trigger") == "passive" and "quality" in r][-1] == "return_unproven"
    assert eng.tracker.runs[-1].missing_segments == 1 and eng.tracker.runs[-1].loot == {}


# First opening with icons still loading: content arriving after the first frame is not the return.
GH, GW = 262, 630
CLOSED_GRID = np.zeros((GH, GW, 3), np.uint8)


def _box(r, c):
    return round(r * GH / 5), round((r + 1) * GH / 5), round(c * GW / 12), round((c + 1) * GW / 12)


def grid(loaded=(), loading=(), numbered=(), stacks=None, covered=()):
    """Full-size grid: empty cells are gray and flat, occupied cells have a tinted background, with artwork
    (`loaded`) or without it yet (`loading`, as the game renders just after opening). `numbered`:
    no artwork, but the stack count is visible (three digits extend past the corner ignored by the badge).
    `stacks`: {cell: digits} for the stack count, with or without artwork. `covered`: cells under a tooltip
    box (dark, with text, and no occupied background)."""
    out, rng = np.full((GH, GW, 3), 20, np.uint8), np.random.default_rng(7)
    digits = {**{cell: 3 for cell in numbered}, **(stacks or {})}
    for r, c in (*loaded, *loading, *numbered):
        y0, y1, x0, x1 = _box(r, c)
        out[y0:y1, x0:x1] = (60, 20, 15)
    for r, c in loaded:
        y0, y1, x0, x1 = _box(r, c)
        out[y0 + 9:y1 - 9, x0 + 9:x1 - 9] = rng.integers(0, 255, (y1 - y0 - 18, x1 - x0 - 18, 3))
    for (r, c), count in digits.items():  # the number appears over the artwork
        y0, _, x0, _ = _box(r, c)
        for digit in range(count):
            out[y0 + 6:y0 + 16, x0 + 7 + 9 * digit:x0 + 13 + 9 * digit] = 235
    for r, c in covered:
        y0, y1, x0, x1 = _box(r, c)
        out[y0:y1, x0:x1] = np.random.default_rng(r * 12 + c).integers(5, 70, (y1 - y0, x1 - x0, 1))
    return out


BASE_GRID = grid(loaded=[(2, 0)])  # before the map: 3 chaos
ARRIVING = grid(loaded=[(2, 0)], loading=[(3, 0)])  # arrival: the divine from the map still has no icon
STASH_LOADING = grid(loaded=[(2, 0)], loading=[(3, 0), (1, 6)])  # ctrl-click a mirror in the stash
ARRIVING_NUMBERED = grid(loaded=[(2, 0)], numbered=[(3, 0)])  # same, with the stack's "120" already drawn
FULL = grid(loaded=[(2, 0), (3, 0)])
FULL_STASH = grid(loaded=[(2, 0), (3, 0), (1, 6)])
GRIDS = {id(BASE_GRID): {"chaos": Stack(3, 1.0)}, id(FULL): {"chaos": Stack(3, 1.0), "divine": Stack(2, 1.0)},
         id(FULL_STASH): {"chaos": Stack(3, 1.0), "divine": Stack(2, 1.0), "mirror": Stack(1, 100.0)}}


@pytest.fixture
def grid_eng(monkeypatch):
    from test_engine_capture import FakeEngine, _Clock, _Desktop

    clock = _Clock()
    monkeypatch.setattr(engine_capture.time, "monotonic", clock)
    monkeypatch.setattr(engine_capture, "inventory_is_open", lambda frame: frame is not CLOSED_GRID)
    # Frames with icons still loading fail the icon check: cell (3,0) has no artwork.
    monkeypatch.setattr(engine_capture, "art_report", lambda frame: SimpleNamespace(
        ready=id(frame) in GRIDS, missing=() if id(frame) in GRIDS else ((3, 0),)))
    monkeypatch.setattr(engine_capture, "save_capture", lambda *args, **kwargs: None)

    class GridEngine(FakeEngine):
        def _read_grid(self, frame):
            self.reads += 1
            return None, GRIDS[id(frame)], 1.0

    engine = GridEngine()
    engine.clock, engine.desktop = clock, _Desktop()
    return engine


def _failed_return_on_the_real_grid(engine, monkeypatch):
    show(engine, BASE_GRID, 0.5)
    show(engine, CLOSED_GRID, 0.5)
    at = T0 + timedelta(minutes=10)
    engine._leave_hideout()
    for event in (AreaGenerated(at, "MapPlantation", 1), AreaLoaded(at, "MapPlantation", 1),
                  AreaGenerated(at, HIDEOUT, 1), AreaLoaded(at, HIDEOUT, 1)):
        engine.tracker.feed(event)
    monkeypatch.setattr(engine_capture, "capture_grid", lambda *args: Capture(Outcome.GRID_TIMEOUT, attempts=1))
    engine._on_arrival(HideoutArrival(42, "MapPlantation", 1), engine.desktop)
    show(engine, CLOSED_GRID, 1.0)
    return engine.tracker.runs[-1]


def test_item_that_arrives_while_icons_load_in_the_first_opening_is_not_the_return(grid_eng, monkeypatch):
    run = _failed_return_on_the_real_grid(grid_eng, monkeypatch)
    show(grid_eng, ARRIVING, 0.1)  # open the stash: arrival grid with one icon still loading
    show(grid_eng, STASH_LOADING, 0.1)  # take the mirror from the stash before the image settles
    show(grid_eng, FULL_STASH, 0.5)  # the icons arrive and the grid settles
    assert run.loot == {} and run.missing_segments == 1, "o espelho do baú não é loot do mapa"
    assert grid_eng.tracker.last_inventory == GRIDS[id(FULL_STASH)] and grid_eng.tracker.last_inventory_fresh


def test_item_arriving_in_an_opening_that_closed_before_any_still_frame_is_not_the_return(grid_eng, monkeypatch):
    """Icons were still loading (no still frame) when the player took the mirror from the stash and closed it.
    The next opening's read must match the first inventory view after the return, rather than its own first frame."""
    run = _failed_return_on_the_real_grid(grid_eng, monkeypatch)
    show(grid_eng, ARRIVING, 0.1)  # arrival visible for one frame
    show(grid_eng, STASH_LOADING, 0.1)  # the mirror enters, everything is still loading
    show(grid_eng, CLOSED_GRID, 0.5)  # close (or game loses focus) before the image settles
    assert grid_eng.tracker.pending
    show(grid_eng, FULL_STASH, 0.5)  # reopen: full grid with the mirror
    assert run.loot == {} and run.missing_segments == 1, "o espelho do baú não é loot do mapa"


def test_arrival_seen_for_one_frame_and_read_in_the_next_opening_still_recovers(grid_eng, monkeypatch):
    run = _failed_return_on_the_real_grid(grid_eng, monkeypatch)
    show(grid_eng, ARRIVING, 0.1)
    show(grid_eng, CLOSED_GRID, 0.5)
    show(grid_eng, FULL, 0.5)  # the same inventory as the first view, now with the icon
    assert run.loot == {"divine": Stack(2, 1.0)} and run.missing_segments == 0


def test_icons_that_finish_loading_in_the_first_opening_still_recover_the_return(grid_eng, monkeypatch):
    run = _failed_return_on_the_real_grid(grid_eng, monkeypatch)
    show(grid_eng, ARRIVING, 0.2)
    show(grid_eng, FULL, 0.5)  # only icons loaded: same occupied cells as the first frame
    assert run.loot == {"divine": Stack(2, 1.0)} and run.missing_segments == 0


def test_icon_arriving_in_a_cell_that_already_shows_its_stack_number_still_recovers(grid_eng, monkeypatch):
    """The cell with the stack count does not look "flat" to the badge. Previously its icon arriving on the first
    opening counted as an inventory change, leaving the genuine return unread."""
    from truediv.read_quality import flat_cells

    assert (3, 0) in flat_cells(ARRIVING) and (3, 0) not in flat_cells(ARRIVING_NUMBERED)
    run = _failed_return_on_the_real_grid(grid_eng, monkeypatch)
    show(grid_eng, ARRIVING_NUMBERED, 0.25)  # still and without the icon yet
    show(grid_eng, FULL, 0.5)
    assert run.loot == {"divine": Stack(2, 1.0)} and run.missing_segments == 0


# The first frame on opening must match the read in occupancy and stack counts.
STACK_LOADING = grid(loaded=[(2, 0)], loading=[(3, 0)], stacks={(3, 0): 2})  # the stack of 2 divine without artwork
STACK_SAME = grid(loaded=[(2, 0), (3, 0)], stacks={(3, 0): 2})
STACK_GREW = grid(loaded=[(2, 0), (3, 0)], stacks={(3, 0): 3})  # ctrl-click a divine from the stash: it lands in the same stack
TWO_LOADING = grid(loaded=[(2, 0)], loading=[(3, 0), (3, 1)])  # the divine and one more item dropped in the map
TIP_ON_ITEM = grid(loaded=[(2, 0)], covered=[(3, 0), (3, 1)])  # the tooltip covers the divine's cell
TIP_ON_EMPTY = grid(loaded=[(2, 0), (3, 0)], covered=[(0, 5), (0, 6)])  # the box only covers empty cells
GRIDS.update({id(STACK_SAME): {"chaos": Stack(3, 1.0), "divine": Stack(2, 1.0)},
              id(STACK_GREW): {"chaos": Stack(3, 1.0), "divine": Stack(3, 1.0)}})
# Read pieces with positions (what the real reader returns in `SnapshotResult.items`).
PIECES = {id(STACK_SAME): [(2, 0, "chaos", 3), (3, 0, "divine", 2)], id(STACK_GREW): [(2, 0, "chaos", 3), (3, 0, "divine", 3)]}


def _digits(cell_bgr) -> int:
    """Stack reader for test grids: count the digits (bright blocks) in the corner."""
    count = sum(1 for digit in range(3) if cell_bgr[6:16, 7 + 9 * digit:13 + 9 * digit].mean() > 200)
    return count or 1


@pytest.fixture
def stack_eng(grid_eng):
    """`grid_eng` with the pieces from the read (position and item) and a stack count reader."""
    from truediv.contracts import DetectedItem, SnapshotResult

    def read(frame):
        grid_eng.reads += 1
        items = [DetectedItem(row, col, key, key, quantity, 0.99, 1.0, quantity, 0.0)
                 for row, col, key, quantity in PIECES.get(id(frame), ())]
        return SnapshotResult(items=items), GRIDS[id(frame)], 1.0

    grid_eng._read_grid = read
    grid_eng.reader = SimpleNamespace(read_quantity=_digits)
    return grid_eng


def test_stack_that_grows_while_icons_load_in_the_first_opening_is_not_the_return(stack_eng, monkeypatch, tmp_path):
    """No new cell: only the stack count changes while its icon loads."""
    import json

    stack_eng.capture_log_path = tmp_path / "capture_log.jsonl"
    run = _failed_return_on_the_real_grid(stack_eng, monkeypatch)
    show(stack_eng, STACK_LOADING, 0.25)  # arrival: 2 divine, with the icon still loading
    show(stack_eng, STACK_GREW, 0.5)  # the divine from the stash joined the stack before the grid became readable
    assert run.loot == {} and run.missing_segments == 1, "o divine do baú não é loot do mapa"
    lines = [json.loads(line) for line in stack_eng.capture_log_path.read_text().splitlines()]
    assert ("dirty", "stack_after_open") in [(line.get("event"), line.get("reason")) for line in lines]


def test_same_stack_number_when_its_icon_arrives_still_recovers_the_return(stack_eng, monkeypatch):
    run = _failed_return_on_the_real_grid(stack_eng, monkeypatch)
    show(stack_eng, STACK_LOADING, 0.25)
    show(stack_eng, STACK_SAME, 0.5)
    assert run.loot == {"divine": Stack(2, 1.0)} and run.missing_segments == 0


def test_stack_whose_number_cannot_be_read_in_the_first_frame_is_never_proven(stack_eng, monkeypatch):
    stack_eng.reader = None  # reader with no stack read: the changed cell cannot be verified
    run = _failed_return_on_the_real_grid(stack_eng, monkeypatch)
    show(stack_eng, STACK_LOADING, 0.25)
    show(stack_eng, STACK_SAME, 0.5)
    assert run.loot == {} and run.missing_segments == 1


def test_first_frame_already_complete_needs_no_stack_reader(stack_eng, monkeypatch):
    stack_eng.reader = None
    run = _failed_return_on_the_real_grid(stack_eng, monkeypatch)
    show(stack_eng, STACK_SAME, 0.5)  # the first frame is the one read: nothing in between
    assert run.loot == {"divine": Stack(2, 1.0)} and run.missing_segments == 0


def test_item_stashed_while_icons_load_in_the_first_opening_is_not_a_smaller_confirmed_loot(grid_eng, monkeypatch):
    """The player stashes an item dropped in the map before the grid becomes readable. The read no longer has it,
    so the entry cannot close as "read" with loot missing."""
    run = _failed_return_on_the_real_grid(grid_eng, monkeypatch)
    show(grid_eng, TWO_LOADING, 0.25)
    show(grid_eng, FULL, 0.5)  # cell (3, 1) became empty
    assert run.loot == {} and run.missing_segments == 1


def test_tooltip_over_an_item_in_the_first_frame_ends_the_recovery(grid_eng, monkeypatch):
    """The cell was covered in the first frame. There is no way to know whether the item was already there."""
    run = _failed_return_on_the_real_grid(grid_eng, monkeypatch)
    show(grid_eng, TIP_ON_ITEM, 0.3)
    show(grid_eng, FULL, 0.5)  # move the mouse away: the grid becomes readable with the divine where the tooltip was
    assert run.loot == {} and run.missing_segments == 1


def test_tooltip_over_empty_cells_in_the_first_frame_still_recovers(grid_eng, monkeypatch):
    run = _failed_return_on_the_real_grid(grid_eng, monkeypatch)
    show(grid_eng, TIP_ON_EMPTY, 0.3)
    show(grid_eng, FULL, 0.5)  # what the box covered stays empty: nothing came in
    assert run.loot == {"divine": Stack(2, 1.0)} and run.missing_segments == 0


def test_only_icons_arriving_between_the_first_frame_and_the_read_proves_the_arrival():
    """Grids with catalog artwork and the real stack reader."""
    import cv2
    from synthetic_grids import grids
    from test_capture import _erase_icon
    from truediv import covered_read
    from truediv.catalog import LocalCatalog
    from truediv.vision import InventoryReader

    quantity = InventoryReader(LocalCatalog(CACHE)).read_quantity
    checked = stacks = 0
    for k, (full, items) in enumerate(grids(6)):
        name = f"grade {k}"
        cells = [(r, c) for r in range(5) for c in range(12)]
        busy = [cell for cell in cells if covered_read._state(full, cell) == "tinted"]
        empty = [cell for cell in cells if covered_read._state(full, cell) == "empty"]
        assert full.shape[:2] == (GH, GW) and len(busy) >= 4 and empty
        # Recognized items from one cell: these are the stacks the engine checks.
        known = {(item.row, item.col) for item in items}
        loading = full
        for row, col in busy:  # all occupied cells still have no icon (tinted background and count already visible)
            loading = _erase_icon(loading, row, col)
        reason, both = covered_read.since_first(loading, full)
        assert reason is None, f"{name}: ícone chegando não é mudança ({reason})"
        assert not covered_read.stack_changes(loading, full, both & known, quantity), f"{name}: o número não mudou"
        (r, c), (er, ec) = busy[len(busy) // 2], empty[0]
        y0, y1, x0, x1 = _box(r, c)
        ey0, ey1, ex0, ex1 = _box(er, ec)
        without = full.copy()  # the same grid with this cell empty
        without[y0:y1, x0:x1] = cv2.resize(full[ey0:ey1, ex0:ex1], (x1 - x0, y1 - y0), interpolation=cv2.INTER_NEAREST)
        assert covered_read.since_first(without, full) == ("item_after_open", frozenset({(r, c)})), name
        assert covered_read.since_first(full, without) == ("item_gone_after_open", frozenset({(r, c)})), name
        tip = full.copy()  # a tooltip over that cell in the first frame
        tip[y0:y1, x0:x1] = np.random.default_rng(3).integers(5, 70, (y1 - y0, x1 - x0, 1))
        assert covered_read.since_first(tip, full) == ("hidden_at_open", frozenset({(r, c)})), name
        numbers = {cell: quantity(covered_read._cell(full, *cell)) for cell in busy if cell in known}
        pair = next(((a, b) for a in numbers for b in numbers if numbers[a] != numbers[b] and min(numbers[a], numbers[b]) > 1), None)
        if pair is not None:  # two stacks with different counts: the first showed the other's count
            a, b = pair
            ay0, ay1, ax0, ax1 = _box(*a)
            by0, by1, bx0, bx1 = _box(*b)
            other = _erase_icon(full, *b)
            grew = _erase_icon(full, *a)
            grew[ay0:ay1, ax0:ax1] = cv2.resize(other[by0:by1, bx0:bx1], (ax1 - ax0, ay1 - ay0), interpolation=cv2.INTER_NEAREST)
            assert covered_read.stack_changes(grew, full, {a}, quantity) == {a}, f"{name}: {numbers[b]} virou {numbers[a]}"
            stacks += 1
        checked += 1
    assert checked >= 3 and stacks >= 1


def _engine_at_the_return(tmp_path):
    engine = open_engine(tmp_path)
    tracker, at = engine.tracker, T0 + timedelta(minutes=10)
    tracker.snapshot({"chaos": Stack(10, 0.1)}, T0)
    for event in (AreaGenerated(at, "MapPit", 240446755), AreaLoaded(at, "MapPit", 240446755),
                  AreaGenerated(at + timedelta(minutes=5), HIDEOUT, 1), AreaLoaded(at + timedelta(minutes=5), HIDEOUT, 1)):
        tracker.feed(event)
    engine._persist()
    return engine


def _read_the_return(engine):
    from truediv.contracts import SnapshotResult
    from truediv.read_quality import Assessment, Quality

    engine._snapshot(SnapshotResult(), "volta", {}, 1.0, np.full((GH, GW, 3), 20, np.uint8),
                     Assessment(Quality.COMPLETE), inventory={"chaos": Stack(14, 0.1)})


def _quantities(loot):
    return {key: stack.quantity for key, stack in loot.items()}


def _saved(tmp_path):
    """(loot, flagged entries, reads linked to the map) as saved."""
    import json
    import sqlite3

    db = sqlite3.connect(tmp_path / "truediv.db")
    try:
        loot, missing = db.execute("SELECT loot_json, missing_segments FROM runs").fetchone()
        linked = db.execute("SELECT COUNT(*) FROM inventory_reads WHERE run_started_at IS NOT NULL").fetchone()[0]
        return {key: value[0] for key, value in json.loads(loot).items()}, missing, linked
    finally:
        db.close()


@pytest.mark.parametrize("dies_at", ["link", "save"])
def test_engine_killed_while_writing_a_return_leaves_nothing_of_it_and_the_entry_is_marked(tmp_path, monkeypatch, dies_at):
    """Link the read, save unrecognized cells, and save map loot in one transaction. If the process dies
    partway through, none of the return is saved and the entry comes back marked unread. It is never
    "read" without loot, or with loot but without the read that supports it."""
    engine = _engine_at_the_return(tmp_path)

    def killed(*args, **kwargs):
        raise KeyboardInterrupt  # the process dies here

    target = engine.quality if dies_at == "link" else engine.store
    monkeypatch.setattr(target, "link_return" if dies_at == "link" else "save", killed)
    with pytest.raises(KeyboardInterrupt):
        _read_the_return(engine)
    engine.store.db.close()  # no commit: pending changes are lost, as in a crash
    assert _saved(tmp_path) == ({}, 0, 0)
    reopened = open_engine(tmp_path, *IN_MAP, *IN_HIDEOUT)
    run = reopened.tracker.runs[-1]
    assert (run.loot, run.missing_segments) == ({}, 1)
    reopened.store.close()


def test_return_written_whole_survives_a_restart_without_a_mark(tmp_path):
    engine = _engine_at_the_return(tmp_path)
    _read_the_return(engine)
    engine.store.db.close()
    assert _saved(tmp_path) == ({"chaos": 4}, 0, 1)
    reopened = open_engine(tmp_path, *IN_MAP, *IN_HIDEOUT)
    run = reopened.tracker.runs[-1]
    assert (_quantities(run.loot), run.missing_segments) == ({"chaos": 4}, 0)
    reopened.store.close()


def test_disk_error_while_writing_the_evidence_of_a_return_marks_the_entry_once(tmp_path, monkeypatch):
    """The engine stays alive (disk error only on the evidence). The loot read remains, but the entry is
    not "read" without the saved read. Reopening does not flag it again."""
    import sqlite3

    engine = _engine_at_the_return(tmp_path)

    def broken(*args, **kwargs):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(engine.quality, "link_return", broken)
    _read_the_return(engine)
    run = engine.tracker.runs[-1]
    assert (_quantities(run.loot), run.missing_segments) == ({"chaos": 4}, 1)
    engine.store.db.close()
    assert _saved(tmp_path) == ({"chaos": 4}, 1, 0)
    reopened = open_engine(tmp_path, *IN_MAP, *IN_HIDEOUT)
    assert reopened.tracker.runs[-1].missing_segments == 1
    reopened.store.close()


def test_disk_error_on_the_evidence_of_a_return_already_without_base_does_not_mark_it_twice(tmp_path, monkeypatch):
    import sqlite3

    engine = _engine_at_the_return(tmp_path)
    engine.tracker.inventory_moved()  # the return can no longer be verified: the read closes the entry flagged and without loot

    def broken(*args, **kwargs):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(engine.quality, "link_return", broken)
    _read_the_return(engine)
    run = engine.tracker.runs[-1]
    assert (run.loot, run.missing_segments) == ({}, 1)
    engine.store.db.close()
    assert _saved(tmp_path) == ({}, 1, 0)


def test_entry_abandoned_at_the_next_map_loading_is_not_marked_again_when_the_engine_reopens(tmp_path):
    """The return went unread and the next map began loading (entry already flagged). The engine crashed during
    loading. On reopening, the number still to flag is zero."""
    engine = open_engine(tmp_path)
    tracker, at = engine.tracker, T0 + timedelta(minutes=10)
    tracker.snapshot({"chaos": Stack(10, 0.1)}, T0)
    for event in (AreaGenerated(at, "MapPit", 240446755), AreaLoaded(at, "MapPit", 240446755),
                  AreaGenerated(at + timedelta(minutes=5), HIDEOUT, 1), AreaLoaded(at + timedelta(minutes=5), HIDEOUT, 1),
                  AreaGenerated(at + timedelta(minutes=6), "MapIceCave", 9)):
        tracker.feed(event)
    assert tracker.runs[-1].missing_segments == 1
    engine._persist()
    engine.store.close()
    for _ in range(2):
        reopened = open_engine(tmp_path, *IN_MAP, *IN_HIDEOUT)
        assert reopened.tracker.runs[-1].missing_segments == 1
        reopened.store.close()


def test_reopen_marks_only_the_entry_in_progress_of_a_map_that_already_has_a_marked_entry(tmp_path):
    engine = open_engine(tmp_path)
    tracker, at = engine.tracker, T0 + timedelta(minutes=10)
    tracker.snapshot({"chaos": Stack(10, 0.1)}, T0)
    for event in (AreaGenerated(at, "MapPit", 240446755), AreaLoaded(at, "MapPit", 240446755),
                  AreaGenerated(at + timedelta(minutes=5), HIDEOUT, 1), AreaLoaded(at + timedelta(minutes=5), HIDEOUT, 1),
                  AreaGenerated(at + timedelta(minutes=6), "MapPit", 240446755),  # return 1 went unread: flagged
                  AreaLoaded(at + timedelta(minutes=6), "MapPit", 240446755)):  # entry 2 in progress
        tracker.feed(event)
    assert (tracker.runs[-1].entries, tracker.runs[-1].missing_segments) == (2, 1)
    engine._persist()
    engine.store.close()  # the engine crashes with the player inside the map
    for _ in range(2):  # reopen with the player already in the Hideout: only entry 2 gets flagged, once
        reopened = open_engine(tmp_path, *IN_MAP, *IN_HIDEOUT)
        assert (reopened.tracker.runs[-1].entries, reopened.tracker.runs[-1].missing_segments) == (2, 2)
        reopened.store.close()
