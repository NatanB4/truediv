"""Mouse resting over an item (live test on 2026-11-26 13:01): the tooltip covers the grid, the icon check fails, and
the baseline used to stay dirty until entry. Now the remaining grid is read, and covered cells reuse the last full
read unless the change affected them."""

from datetime import timedelta
import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from synthetic_grids import grids
from test_engine_capture import HIDEOUT, T0, _Clock, _Desktop, _StatusEngine
from test_return_view import cell_box, coin, frame
from truediv import capture_status, covered_read, engine_capture, return_view
from truediv.capture import Capture, Outcome
from truediv.capture_art import cell_art
from truediv.contracts import SnapshotResult
from truediv.log_watcher import AreaGenerated, AreaLoaded, HideoutArrival
from truediv.read_quality import Assessment, Quality
from truediv.return_view import Piece
from truediv.runs import Stack
from truediv.segmenter import Footprint


def piece(cells, key=None, quantity=0):
    return Piece(frozenset(cells), key, quantity)


def test_compose_reuses_covered_cells_and_refuses_pieces_across_the_border():
    last = [piece({(0, 0)}, "chaos", 10), piece({(0, 1), (0, 2)}, "unique:Bow", 1), piece({(2, 0)}, "vaal", 3)]
    now = [piece({(2, 0)}, "vaal", 3), piece({(4, 4)}, "divine", 1), piece({(0, 0)}, "garbage", 9)]
    covered = frozenset({(0, 0), (0, 1), (0, 2)})
    pieces = covered_read.compose(now, last, covered, frozenset({(0, 1)}))
    assert covered_read.inventory_of(pieces, {}, {}) == {
        "vaal": Stack(3, 0.0), "divine": Stack(1, 0.0), "chaos": Stack(10, 0.0), "unique:Bow": Stack(1, 0.0)}
    assert covered_read.compose(now, last, frozenset({(0, 0), (0, 1)}), frozenset()) is None  # the bow crosses the boundary
    assert covered_read.compose(now, last, covered, frozenset({(3, 3)})) is None  # unreadable outside the tooltip


def _grid_with_coins():
    for grid, coins in grids():
        busy = frozenset(cell_art(grid))
        for i in coins:  # 1x2 block of currency that was read, both cells occupied
            pair = {(i.row, i.col), (i.row, i.col + 1)}
            if pair <= busy and any((j.row, j.col) == (i.row, i.col + 1) for j in coins):
                return grid, coins, busy, pair
    pytest.fail("nenhuma grade com duas moedas lado a lado")


def test_grid_with_a_tooltip_box_over_two_coins_reuses_them_from_the_last_read():
    grid, coins, busy, pair = _grid_with_coins()
    h, w = grid.shape[:2]
    (r, c), tip = min(pair), grid.astype(np.int16)
    y0, y1, x0, x1 = round(r * h / 5), round((r + 1) * h / 5), round(c * w / 12), round((c + 2) * w / 12)
    rng = np.random.default_rng(3)
    tip[y0:y1, x0:x1] = tip[y0:y1, x0:x1] // 4 + rng.integers(0, 90, (y1 - y0, x1 - x0, 1))  # dark box with text
    tip = np.clip(tip, 0, 255).astype(np.uint8)
    covered = covered_read.covered_cells(tip, busy)
    assert pair <= covered
    last = return_view.pieces(SnapshotResult(items=coins), (), ())
    now = [p for p in last if not p.cells & covered]  # the reader reads the rest the same way
    pieces = covered_read.compose(now, last, covered, frozenset())
    expected = {}
    for i in coins:
        expected[i.item_id] = expected.get(i.item_id, 0) + i.quantity
    assert {k: s.quantity for k, s in covered_read.inventory_of(pieces, {}, {}).items()} == expected


# Engine with a fake positional reader over synthetic grids (tinted corners = occupied).
CLOSED = np.zeros((262, 630, 3), np.uint8)
BASE = frame(items=[(0, 0), (0, 1), (2, 0)])  # chaos (0,0), common ring (0,1), vaal (2,0)
def paste(under, over):
    """`over` (only the cells it draws) over `under`."""
    return np.where(over != 20, over, under).astype(np.uint8)


MOVED = paste(BASE, frame(items=[(3, 5)]))  # took one divine from the stash into (3,5)
TIP = paste(MOVED, frame(overlay=[(0, 0), (0, 1)]))  # mouse resting on an item: tooltip over (0,0)-(0,1)
STACKED = BASE.copy()  # added to the chaos stack at (0,0): only the count corner changes
STACKED[3:18, 3:20] = 230
TIP2 = paste(STACKED, frame(overlay=[(0, 0), (0, 1)]))
BASE_READ = (SnapshotResult(items=[coin(0, 0, "chaos", 10), coin(2, 0, "vaal", 3)]), (),
             ((Footprint(1, 0, 1, 1), True),))
READS = {
    id(BASE): BASE_READ,
    id(MOVED): (SnapshotResult(items=[coin(0, 0, "chaos", 10), coin(2, 0, "vaal", 3), coin(3, 5, "divine", 1)]),
                (), ((Footprint(1, 0, 1, 1), True),)),
    id(TIP): (SnapshotResult(items=[coin(2, 0, "vaal", 3), coin(3, 5, "divine", 1)]), (), ()),
    id(STACKED): (SnapshotResult(items=[coin(0, 0, "chaos", 14), coin(2, 0, "vaal", 3)]), (),
                  ((Footprint(1, 0, 1, 1), True),)),
    id(TIP2): (SnapshotResult(items=[coin(2, 0, "vaal", 3)]), (), ()),
}


class _PositionalEngine(_StatusEngine):
    def _read_grid(self, f):
        self.reads += 1
        result, items, others = READS[id(f)]
        self._last_value_items, self._last_others = items, others
        return result, {}, 1.0

    def _assess(self, f, result):
        return Assessment(Quality.COMPLETE)


@pytest.fixture
def eng(monkeypatch, tmp_path):
    clock = _Clock()
    monkeypatch.setattr(engine_capture.time, "monotonic", clock)
    monkeypatch.setattr(engine_capture, "inventory_is_open", lambda f: f is not CLOSED)
    monkeypatch.setattr(engine_capture, "art_report", lambda f: SimpleNamespace(ready=True, missing=()))
    monkeypatch.setattr(engine_capture, "save_capture", lambda *args, **kwargs: None)
    monkeypatch.setattr(engine_capture, "median_comparison", lambda store, run: None)
    e = _PositionalEngine()
    e.clock, e.desktop = clock, _Desktop()
    e.capture_log_path = tmp_path / "capture_log.jsonl"
    return e


def show(e, f, seconds):
    e.desktop.frame = f
    for _ in range(round(seconds / 0.05)):
        e.clock.now += 0.05
        e._passive_check(e.desktop)


def back_with_base(e, monkeypatch):
    show(e, BASE, 0.5)
    show(e, CLOSED, 0.5)
    at = T0 + timedelta(minutes=10)
    e._leave_hideout()
    for event in (AreaGenerated(at, "MapAridPlains", 1), AreaLoaded(at, "MapAridPlains", 1),
                  AreaGenerated(at, HIDEOUT, 1), AreaLoaded(at, HIDEOUT, 1)):
        e.tracker.feed(event)
    monkeypatch.setattr(engine_capture, "capture_grid", lambda *args: Capture(Outcome.CAPTURED, BASE, attempts=2))
    e._on_arrival(HideoutArrival(42, "MapAridPlains", 1), e.desktop)
    show(e, CLOSED, 1.5)
    assert e.tracker.last_inventory_fresh


def test_1301_mouse_parked_on_an_item_after_moving_still_gives_a_fresh_base(eng, monkeypatch):
    back_with_base(eng, monkeypatch)
    show(eng, BASE, 0.3)
    show(eng, MOVED, 0.1)  # take a divine from the stash (empty cell) and immediately rest the mouse on an item
    show(eng, TIP, 1.0)  # tooltip stays over (0,0)-(0,1): read the rest, and use the return for covered cells
    assert eng.tracker.last_inventory_fresh
    assert eng.tracker.last_inventory == {"chaos": Stack(10, 1.0), "vaal": Stack(3, 1.0), "divine": Stack(1, 1.0)}
    assert eng.capture_status["phase"] == "base"


def test_change_under_the_tooltip_asks_to_move_the_mouse_and_closing_dirties_the_base(eng, monkeypatch):
    back_with_base(eng, monkeypatch)
    show(eng, BASE, 0.3)
    show(eng, STACKED, 0.1)  # added chaos to the stack at (0,0)...
    show(eng, TIP2, 1.0)  # ...and the tooltip covers that exact cell: cannot compose the read
    assert eng.capture_status["phase"] == "pending" and eng.capture_status["reason"] == capture_status.MOUSE_OVER_ITEMS
    show(eng, CLOSED, 0.5)  # closed with the mouse there: the recorded frame dirties the baseline
    assert not eng.tracker.last_inventory_fresh


def test_wait_lines_are_limited(eng, monkeypatch):
    eng.tracker.last_inventory_fresh = False
    for step in range(100):  # 10 s of checks every 0.1 s without a read, always for the same reason
        eng._wait(200.0 + step * 0.1, "tooltip", [(0, 0)])
    eng._wait(205.0, "tooltip", [(0, 1)])  # cells changed: new line (1 s has elapsed)
    for step in range(20):  # 2 s with a different reason on each check
        eng._wait(300.0 + step * 0.1, "not_stable" if step % 2 else "tooltip")
    lines = [json.loads(line) for line in eng.capture_log_path.read_text().splitlines()]
    waits = [(r["reason"], r["cells"]) for r in lines if r.get("event") == "wait"]
    # same reason and cells: one every 10 s; changes: immediately, but at most one per second
    assert waits == [("tooltip", [[0, 0]]), ("tooltip", [[0, 1]]), ("tooltip", []), ("not_stable", [])]


# Reader review probes (r7): hovering over items is no inventory change; a new item under the tooltip is.
NEW = frame(items=[(0, 0), (0, 1), (2, 0), (0, 2)])  # ctrl-click: a divine from the stash lands in empty (0,2)
TIPX = frame(items=[(2, 0)], overlay=[(0, 0), (0, 1), (0, 2)])  # an item's tooltip covers (0,0)-(0,2)
TIPA = frame(items=[(2, 0)], overlay=[(0, 0), (0, 1)])
TIPB = frame(items=[(0, 0)], overlay=[(0, 1), (1, 1), (2, 0), (2, 1)])  # the mouse moved to another item
READS.update({
    id(NEW): (SnapshotResult(items=[coin(0, 0, "chaos", 10), coin(2, 0, "vaal", 3), coin(0, 2, "divine", 1)]),
              (), ((Footprint(1, 0, 1, 1), True),)),
    id(TIPX): (SnapshotResult(items=[coin(2, 0, "vaal", 3)]), (), ()),
    id(TIPA): (SnapshotResult(items=[coin(2, 0, "vaal", 3)]), (), ()),
    id(TIPB): (SnapshotResult(items=[coin(0, 0, "chaos", 10)]), (), ()),
})


def test_item_into_empty_cell_then_tooltip_over_it_never_leaves_a_base_without_it(eng, monkeypatch):
    back_with_base(eng, monkeypatch)
    show(eng, BASE, 0.3)
    show(eng, NEW, 0.1)
    show(eng, TIPX, 1.0)
    show(eng, CLOSED, 0.5)
    inv = eng.tracker.last_inventory
    assert not eng.tracker.last_inventory_fresh or "divine" in inv, f"base fresca sem o divine: {inv}"


def test_sliding_between_items_then_mouse_off_keeps_the_base(eng, monkeypatch):
    back_with_base(eng, monkeypatch)
    show(eng, BASE, 0.3)
    show(eng, TIPA, 0.5)
    show(eng, TIPB, 0.5)
    show(eng, BASE, 1.0)  # move the mouse off the items: grid matches the last read
    assert eng.tracker.last_inventory_fresh, eng.capture_status


def test_sliding_between_items_then_close_on_an_item_keeps_the_base(eng, monkeypatch):
    back_with_base(eng, monkeypatch)
    show(eng, BASE, 0.3)
    show(eng, TIPA, 0.5)
    show(eng, TIPB, 0.5)
    show(eng, CLOSED, 0.5)
    assert eng.tracker.last_inventory_fresh, eng.capture_status


def test_fast_slide_then_stop_on_an_item_then_close_keeps_the_base(eng, monkeypatch):
    back_with_base(eng, monkeypatch)
    show(eng, BASE, 0.3)
    show(eng, TIPA, 0.1)
    show(eng, TIPB, 1.0)
    show(eng, CLOSED, 0.5)
    assert eng.tracker.last_inventory_fresh, eng.capture_status


@pytest.mark.parametrize("added_item", [False, True], ids=["so_tooltip", "com_item_novo"])
def test_sliding_from_a_read_tooltip_only_dirties_the_base_for_a_visible_change(eng, monkeypatch, added_item):
    # One piece of equipment occupies the first two cells. The first tooltip hides the entire piece,
    # while the second crosses its edge and prevents composing another read.
    wide_piece = ((Footprint(0, 0, 2, 1), True),)
    first_tip = paste(BASE, frame(overlay=[(0, 0), (0, 1)]))
    second_tip = paste(BASE, frame(overlay=[(0, 1), (2, 0)]))
    y0, y1, x0, x1 = cell_box(0, 1)
    second_tip[y0:y1, x0:x1] = 12
    second_tip[y0:y1, x0:x1:2] = 48  # the shared cell's text changes too
    if added_item:
        second_tip = paste(second_tip, frame(items=[(3, 5)]))  # new item outside both tooltips
    monkeypatch.setitem(READS, id(BASE), (SnapshotResult(items=[coin(2, 0, "vaal", 3)]), (), wide_piece))
    monkeypatch.setitem(READS, id(first_tip), (SnapshotResult(items=[coin(2, 0, "vaal", 3)]), (), ()))
    monkeypatch.setitem(READS, id(second_tip), (SnapshotResult(), (), ()))
    show(eng, BASE, 0.5)
    show(eng, first_tip, 2.2)
    base_id, reads = eng.read_ids, eng.reads
    assert base_id == 2 and eng.capture_status["phase"] == "base"

    show(eng, second_tip, 0.5)
    assert eng.reads > reads and eng.read_ids == base_id  # tried but could not compose a read
    assert eng.tracker.last_inventory_fresh is not added_item, eng.capture_status
    if added_item:
        assert (eng.capture_status["phase"], eng.capture_status["reason"], eng.capture_status["return_pending"]) == (
            "pending", "no_base", False)
    show(eng, CLOSED, 0.5)
    assert eng.tracker.last_inventory_fresh is not added_item
    assert [r["reason"] for r in map(json.loads, eng.capture_log_path.read_text().splitlines())
            if r.get("event") == "dirty"] == (["moved"] if added_item else [])


def test_fast_slide_then_mouse_off_restores_the_base(eng, monkeypatch):
    back_with_base(eng, monkeypatch)
    show(eng, BASE, 0.3)
    show(eng, TIPA, 0.1)
    show(eng, TIPB, 1.0)
    show(eng, BASE, 1.0)
    assert eng.tracker.last_inventory_fresh, eng.capture_status


SAMPLE = Path(__file__).resolve().parents[1] / "data" / "samples" / "tooltip_item_real_1.png"


def test_real_item_tooltip_print_hides_no_cell():
    """Real screenshot (1080p, outside git) with the mouse over a wand. The item tooltip sits above the grid, and
    only the hints box (ALT/SHIFT) extends into it, over items that remain tinted."""
    if not SAMPLE.exists():
        pytest.skip("sem o print real do tooltip em data/samples")
    from truediv.capture_art import art_report
    from truediv.layout import grid_rect_for, inventory_is_open
    shot = cv2.imread(str(SAMPLE))
    rect = grid_rect_for(shot.shape[1], shot.shape[0])
    grid = shot[rect.top:rect.top + rect.height, rect.left:rect.left + rect.width]
    assert inventory_is_open(grid)
    busy = frozenset(cell_art(grid))
    assert not any(covered_read.is_box(grid, (r, c)) for r in range(5) for c in range(12))
    assert covered_read.covered_cells(grid, busy, art_report(grid).missing) <= set(art_report(grid).missing)


# Reader review (r8): replacement in an occupied cell and the reread loop.
GONE = BASE.copy()  # moved the chaos from (0,0) to the stash: the cell is empty and flat
GONE[0:52, 0:52] = 20
SWAP = GONE.copy()  # a divine (bright artwork, different from chaos) lands at (0,0)
SWAP[0:52, 0:52] = (60, 20, 15)
SWAP[9:43, 9:43] = 200
SWAP[20:32, 20:32] = 90
TIPS = paste(SWAP, frame(overlay=[(0, 0), (0, 1)]))  # mouse still: box over (0,0)-(0,1)
READS.update({
    id(GONE): (SnapshotResult(items=[coin(2, 0, "vaal", 3)]), (), ((Footprint(1, 0, 1, 1), True),)),
    id(SWAP): (SnapshotResult(items=[coin(0, 0, "divine", 1), coin(2, 0, "vaal", 3)]), (),
               ((Footprint(1, 0, 1, 1), True),)),
    id(TIPS): (SnapshotResult(items=[coin(2, 0, "vaal", 3)]), (), ()),
})


def test_item_swapped_in_an_occupied_cell_then_covered_never_reuses_the_old_piece(eng, monkeypatch):
    back_with_base(eng, monkeypatch)
    show(eng, BASE, 0.3)
    show(eng, GONE, 0.1)  # remove the chaos (the cell empties)...
    show(eng, SWAP, 0.1)  # ...put a divine in its place...
    show(eng, TIPS, 1.0)  # ...and rest the mouse there: tooltip covers the changed cell
    assert eng.capture_status["reason"] == capture_status.MOUSE_OVER_ITEMS or "divine" in eng.tracker.last_inventory
    show(eng, CLOSED, 0.5)
    inventory = eng.tracker.last_inventory
    assert not eng.tracker.last_inventory_fresh or "divine" in inventory, inventory


def test_partial_reread_of_the_same_grid_with_dirty_base_is_bounded(eng, monkeypatch):
    back_with_base(eng, monkeypatch)
    eng.tracker.inventory_changed()  # dirty baseline (e.g. a change that was detected and then reversed)
    eng._assess = lambda f, result: Assessment(Quality.PARTIAL, blank=1)
    reads = eng.reads
    show(eng, BASE, 3.0)  # grid matches the last read, but reads always stay partial
    assert eng.reads - reads <= 3
