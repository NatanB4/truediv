"""Partial return resolved by passive capture: count only what the return image supports.

Measurement case: return came out partial (map text and "ALT Inspect" over the top of the inventory), and 7 s
later passive capture read ~10 more cells. Cells beneath the text were occupied at return. Cells empty in the
return image cannot be loot.
"""

from datetime import timedelta
import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from mss.exception import ScreenShotError

from test_engine_capture import HIDEOUT, T0, _Clock, _Desktop, _StatusEngine
from truediv import engine_capture, return_view
from truediv.capture import Capture, Outcome, signature
from truediv.contracts import DetectedItem, SnapshotResult
from truediv.log_watcher import AreaGenerated, AreaLoaded, HideoutArrival
from truediv.read_quality import Assessment, Quality
from truediv.reading_records import ReadingRecords
from truediv.quotes import SOURCE_CATALOG, stamped
from truediv.runs import Stack
from truediv.segmenter import Footprint
from truediv.stats import StatsDesk
from truediv.store import RunStore

H, W = 262, 630
RNG = np.random.default_rng(7)


def cell_box(r, c):
    return round(r * H / 5), round((r + 1) * H / 5), round(c * W / 12), round((c + 1) * W / 12)


def frame(items=(), overlay=(), veil=()):
    """Grid: flat gray empty cells, items with tinted background and artwork. `overlay`: map text over the
    entire cell (no occupied background). `veil`: text over the middle of an item (tinted corners visible,
    unreadable artwork)."""
    out = np.full((H, W, 3), 20, np.uint8)
    for r, c in list(items) + list(veil):
        y0, y1, x0, x1 = cell_box(r, c)
        out[y0:y1, x0:x1] = (60, 20, 15)
        out[y0 + 9:y1 - 9, x0 + 9:x1 - 9] = RNG.integers(0, 255, (y1 - y0 - 18, x1 - x0 - 18, 3))
    for r, c in overlay:
        y0, y1, x0, x1 = cell_box(r, c)
        gray = RNG.integers(0, 120, (y1 - y0, x1 - x0, 1))
        out[y0:y1, x0:x1] = np.repeat(gray, 3, axis=2)
    return out


def coin(r, c, key, qty):
    return DetectedItem(r, c, key, key, qty, 0.9, 1.0, 1.0 * qty, 0.0)


def stacks(**items):
    return {key: Stack(qty, 1.0) for key, qty in items.items()}


def test_recovery_without_tooltip_uses_only_the_corrected_piece_at_the_recovered_cell():
    at_return = frame(items=[(0, 1)])
    y0, y1, x0, x1 = cell_box(0, 0)
    at_return[y0:y1, x0:x1] = (60, 20, 15)
    later = frame(items=[(0, 0), (0, 1)])
    wrong = SnapshotResult([coin(0, 0, "chaos", 2), coin(0, 1, "chaos", 3)])
    right = SnapshotResult([coin(0, 0, "divine", 5), coin(0, 1, "chaos", 3)])
    original = return_view.pieces(wrong, (), None)
    passive = return_view.pieces(right, (), None)
    image = return_view.return_image(at_return, wrong, (), None, stacks(chaos=5))
    assert image.unknown == {(0, 0)} and not image.tooltip
    assert return_view.view_pieces(image, original, passive) == [original[1], passive[0]]
    assert return_view.resolve(image, passive, stacks(divine=5, chaos=3)) == stacks(divine=5, chaos=3)
    part = return_view.PartialReturn(at_return, wrong, (), None, stacks(chaos=5), frozenset())
    grid, read, _ = return_view.reconciled_evidence(part, image, later, right, passive, Assessment(Quality.COMPLETE))
    assert read.items == [wrong.items[1], right.items[0]]
    assert np.array_equal(grid[y0:y1, x0:x1], later[y0:y1, x0:x1])
    assert np.array_equal(grid[:, x1:], at_return[:, x1:])


# Return: readable chaos (2,0) and divine (3,0); map text over occupied (0,0) and (0,1) (tinted corners),
# and empty (0,2) (no occupied background).
RET = frame(items=[(2, 0), (3, 0)], veil=[(0, 0), (0, 1)], overlay=[(0, 2)])
RET_READ = (SnapshotResult(items=[coin(2, 0, "chaos", 10), coin(3, 0, "divine", 2)]), (), ())
RET_INV = stacks(chaos=10, divine=2)


def test_return_image_marks_cells_under_the_overlay_as_unknown_and_the_rest_as_empty():
    image = return_view.return_image(RET, *RET_READ, RET_INV)
    assert image.unknown == {(0, 0), (0, 1), (0, 2)} and image.legible == RET_INV
    assert image.unknown & image.tinted == {(0, 0), (0, 1)}


def test_items_under_the_overlay_count_and_items_in_empty_cells_do_not():
    image = return_view.return_image(RET, *RET_READ, RET_INV)
    passive = return_view.pieces(
        SnapshotResult(items=[coin(2, 0, "chaos", 10), coin(3, 0, "divine", 2), coin(0, 0, "exalted", 5),
                              coin(1, 6, "mirror", 1)]),  # the mirror came from the stash: (1,6) was empty
        (), ((Footprint(1, 0, 1, 1), True),))  # common ring under text at (0,1)
    view = return_view.resolve(image, passive, stacks(chaos=10, divine=2, exalted=5, mirror=1))
    assert view == stacks(chaos=10, divine=2, exalted=5)


def test_item_under_text_over_a_cell_without_occupied_background_is_never_confirmed():
    image = return_view.return_image(RET, *RET_READ, RET_INV)
    passive = return_view.pieces(SnapshotResult(items=[coin(0, 0, "exalted", 5), coin(0, 2, "divine", 10)]),
                                 (), ((Footprint(1, 0, 1, 1), True),))  # divine from stash under text at (0,2)
    assert return_view.resolve(image, passive, stacks(exalted=5, divine=10)) is None


# Local development fixture, supplied separately.
RELEASED = Path(__file__).resolve().parents[1] / "data" / "experiment" / "volta_com_texto"
REAL_RETURN = RELEASED / "inventario"


def test_return_image_with_chest_items_under_the_map_text_is_not_confirmed():
    if not REAL_RETURN.with_suffix(".png").exists():
        pytest.skip("fixture opcional de inventário com texto sobreposto indisponível")
    data = json.loads(REAL_RETURN.with_suffix(".json").read_text(encoding="utf-8"))
    read = SnapshotResult(items=[DetectedItem(**item) for item in data["inventory"]["items"]])
    legible = {i.item_id: Stack(i.quantity, i.value_divine_unit) for i in read.items if i.item_id}
    image = return_view.return_image(cv2.imread(str(REAL_RETURN.with_suffix(".png"))), read, (), None, legible)
    chest = {(0, 0), (0, 1), (1, 2)}  # Headhunter and divine x10 from the stash, under the map text (empty at baseline)
    assert chest <= image.unknown and not chest & image.tinted
    rest = tuple((Footprint(c, r, 1, 1), True) for r, c in sorted(image.unknown & image.tinted))  # the rest matches
    passive = return_view.pieces(SnapshotResult(items=[coin(1, 2, "divine", 10)]),
                                 ((Footprint(0, 0, 2, 1), "unique:Headhunter", 1),), rest)
    assert return_view.resolve(image, passive, stacks(divine=10, **{"unique:Headhunter": 1})) is None


def test_piece_crossing_the_border_of_the_unknown_cells_makes_the_return_unreadable():
    image = return_view.return_image(RET, *RET_READ, RET_INV)
    passive = return_view.pieces(SnapshotResult(items=[coin(0, 0, "exalted", 5)]),
                                 ((Footprint(1, 0, 2, 1), "unique:Staff", 1),), ())  # (0,1)-(0,2): crosses
    assert return_view.resolve(image, passive, stacks(exalted=5)) is None


@pytest.fixture
def eng(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(engine_capture.time, "monotonic", clock)
    monkeypatch.setattr(engine_capture, "inventory_is_open", lambda f: f is not CLOSED)
    monkeypatch.setattr(engine_capture, "art_report", lambda f: SimpleNamespace(ready=True, missing=()))
    monkeypatch.setattr(engine_capture, "save_capture", lambda *args, **kwargs: None)
    monkeypatch.setattr(engine_capture, "median_comparison", lambda store, run: None)
    e = _ReaderEngine()
    e.clock, e.desktop = clock, _Desktop()
    return e


CLOSED = np.zeros((H, W, 3), np.uint8)
BASE = frame(items=[(2, 0), (0, 0), (0, 1)])  # before the map: 3 chaos, and (0,0)/(0,1) occupied
PAS = frame(items=[(2, 0), (3, 0), (0, 0), (0, 1), (1, 6)])  # 7 s after return
PAS_MOVED = frame(items=[(2, 0), (3, 0), (0, 0), (0, 1), (0, 2)])  # piece (0,1)-(0,2) crosses the boundary
READS = {
    id(BASE): (SnapshotResult(items=[coin(2, 0, "chaos", 3), coin(0, 0, "exalted", 1)]), (),
               ((Footprint(1, 0, 1, 1), True),), stacks(chaos=3, exalted=1)),
    id(RET): (*RET_READ, RET_INV),
    id(PAS): (SnapshotResult(items=[coin(2, 0, "chaos", 10), coin(3, 0, "divine", 2), coin(0, 0, "exalted", 5),
                                    coin(1, 6, "mirror", 1)]), (), ((Footprint(1, 0, 1, 1), True),),
              stacks(chaos=10, divine=2, exalted=5, mirror=1)),
    id(PAS_MOVED): (SnapshotResult(items=[coin(2, 0, "chaos", 10), coin(3, 0, "divine", 2), coin(0, 0, "exalted", 5)]),
                    ((Footprint(1, 0, 2, 1), "unique:Staff", 1),), (), stacks(chaos=10, divine=2, exalted=5)),
}


class _ReaderEngine(_StatusEngine):
    def _read_grid(self, f):
        result, items, others, inventory = READS[id(f)]
        self._last_value_items, self._last_others = items, others
        return result, {key: s for key, s in inventory.items() if key not in {i.item_id for i in result.items}}, 1.0

    def _assess(self, f, result):
        partial = f is RET
        return Assessment(Quality.PARTIAL if partial else Quality.COMPLETE, uncertain=int(partial),
                          new_uncertain=int(partial))


def show(e, f, seconds):
    e.desktop.frame = f
    for _ in range(round(seconds / 0.05)):
        e.clock.now += 0.05
        e._passive_check(e.desktop)


def map_and_back_partial(e, monkeypatch):
    at = T0 + timedelta(minutes=10)
    e._leave_hideout()
    for event in (AreaGenerated(at, "MapAridPlains", 1), AreaLoaded(at, "MapAridPlains", 1),
                  AreaGenerated(at, HIDEOUT, 1), AreaLoaded(at, HIDEOUT, 1)):
        e.tracker.feed(event)
    monkeypatch.setattr(engine_capture, "capture_grid", lambda *args: Capture(Outcome.CAPTURED, RET, attempts=2))
    e._on_arrival(HideoutArrival(42, "MapAridPlains", 1), e.desktop)
    show(e, CLOSED, 1.5)
    assert e.tracker.pending


def test_0850_partial_return_resolved_by_passive_counts_only_what_the_return_image_allows(eng, monkeypatch):
    show(eng, BASE, 0.5)
    show(eng, CLOSED, 0.5)
    map_and_back_partial(eng, monkeypatch)
    show(eng, PAS, 0.5)  # passive capture reads fully 7 s later: mirror from the stash is no loot
    run = eng.tracker.runs[-1]
    assert run.loot == {"chaos": Stack(7, 1.0), "divine": Stack(2, 1.0), "exalted": Stack(4, 1.0)}
    assert run.missing_segments == 0 and not eng.tracker.pending
    assert eng.tracker.last_inventory == stacks(chaos=10, divine=2, exalted=5, mirror=1)  # new baseline


def test_0850_passive_that_does_not_match_the_return_image_leaves_the_entry_unread(eng, monkeypatch, tmp_path):
    eng.capture_log_path = tmp_path / "capture_log.jsonl"
    show(eng, BASE, 0.5)
    show(eng, CLOSED, 0.5)
    map_and_back_partial(eng, monkeypatch)
    show(eng, PAS_MOVED, 0.5)
    run = eng.tracker.runs[-1]
    assert run.loot == {} and run.missing_segments == 1 and eng.tracker.last_inventory_fresh
    assert eng.capture_status["phase"] == "base" and eng.capture_status["reason"] == "return_mismatch"
    lines = [json.loads(line) for line in eng.capture_log_path.read_text().splitlines()]
    read = [r for r in lines if r.get("trigger") == "passive" and "quality" in r][-1]
    assert read["reason"] == "return_mismatch" and read["quality"] == "complete"


def tooltip_return(eng, monkeypatch, *, new_stack=False, visible_exalted=0, hidden_exalted=6,
                   outcome=Outcome.CAPTURED_OPEN, visible_gain=True, has_base=True, hidden_key="exalted", resume=False):
    hidden = frozenset({(0, 0), (0, 1)})
    baseline_slots = [(2, 0)] if visible_gain else [(2, 0), (3, 0)]
    before = frame(items=baseline_slots if new_stack else [*baseline_slots, (0, 0)])
    visible = [coin(2, 0, "chaos", 8), coin(3, 0, "divine", 2)]
    if visible_exalted:
        visible.append(coin(4, 0, "exalted", visible_exalted))
    slots = [(item.row, item.col) for item in visible]
    back = frame(items=slots, overlay=hidden)
    clean = back.copy()
    uncovered = frame(items=[(0, 0)] if hidden_exalted else [])
    for row, col in hidden:
        y0, y1, x0, x1 = cell_box(row, col)
        clean[y0:y1, x0:x1] = uncovered[y0:y1, x0:x1]
    base = [coin(2, 0, "chaos", 3)] if visible_gain else visible.copy()
    if not new_stack:
        base.append(coin(0, 0, "exalted", 4))
    hidden_read = [coin(0, 0, hidden_key, hidden_exalted)] if hidden_exalted else []
    for pixels, read in ((before, base), (back, visible), (clean, [*visible, *hidden_read])):
        monkeypatch.setitem(READS, id(pixels), (SnapshotResult(items=read), (), (), {}))
    if has_base:
        show(eng, before, 0.5)
        show(eng, CLOSED, 0.5)
    at = T0 + timedelta(minutes=10)
    for event in (AreaGenerated(at, "MapAridPlains", 1), AreaLoaded(at, "MapAridPlains", 1)):
        eng.tracker.feed(event)
    if resume:
        previous = eng.tracker
        eng.tracker = type(previous)()
        eng.tracker.runs = previous.runs
        eng.tracker.resume("MapAridPlains", 1, at)
    for event in (AreaGenerated(at, HIDEOUT, 1), AreaLoaded(at, HIDEOUT, 1)):
        eng.tracker.feed(event)
    monkeypatch.setattr(engine_capture, "covered_tooltip_cells", lambda f: hidden if f is back else frozenset(),
                        raising=False)
    def capture(*args):
        if outcome is Outcome.GRID_TIMEOUT:
            return Capture(outcome)
        return Capture(outcome, back, attempts=2 if outcome is Outcome.CAPTURED else 0)

    eng.desktop.frame = back
    monkeypatch.setattr(engine_capture, "capture_grid", capture)
    eng._on_arrival(HideoutArrival(42, "MapAridPlains", 1), eng.desktop)
    return eng.tracker.runs[-1], clean


def test_tooltip_return_without_an_entry_base_reports_no_base(eng, monkeypatch, tmp_path):
    eng.capture_log_path = tmp_path / "capture_log.jsonl"
    run, clean = tooltip_return(eng, monkeypatch, has_base=False, outcome=Outcome.CAPTURED)
    show(eng, CLOSED, 0.5)
    show(eng, clean, 0.5)
    assert run.loot == {} and run.missing_segments == 1
    assert (eng.capture_status["phase"], eng.capture_status["reason"]) == ("base", "no_base")
    read = json.loads(eng.capture_log_path.read_text().splitlines()[-1])
    assert (read["trigger"], read["quality"], read["reason"]) == ("passive", "complete", "no_base")


def test_return_after_reopening_with_an_entry_baseline_reports_restart(eng, monkeypatch):
    run, clean = tooltip_return(eng, monkeypatch, resume=True, outcome=Outcome.CAPTURED)
    show(eng, CLOSED, 0.5)
    show(eng, clean, 0.5)
    assert run.loot == {} and run.missing_segments == 1
    assert (eng.capture_status["phase"], eng.capture_status["reason"]) == ("base", "base_lost_on_restart")


def test_tooltip_credits_visible_loot_and_marks_only_the_return_incomplete(eng, monkeypatch):
    run, _ = tooltip_return(eng, monkeypatch, visible_exalted=3)
    # The four Exalted in the hidden baseline cell must not reduce the three visible drops.
    assert run.loot == stacks(chaos=5, divine=2, exalted=3)
    assert (run.missing_segments, eng.tracker.pending, eng.tracker.waiting) == (1, True, False)
    assert eng.capture_status["reason"] == "tooltip_partial"


@pytest.mark.parametrize(("new_stack", "gain"), [(False, 2), (True, 6)])
def test_first_full_read_credits_hidden_stack_once(eng, monkeypatch, new_stack, gain):
    run, clean = tooltip_return(eng, monkeypatch, new_stack=new_stack)
    show(eng, eng.desktop.frame, 0.3)
    for _ in range(2):
        show(eng, clean, 1.5)
        assert run.loot == stacks(chaos=5, divine=2, exalted=gain)
        assert (run.missing_segments, eng.tracker.pending) == (0, False)


@pytest.mark.parametrize(("stash", "failed_store"), [
    (False, None), (True, None), (False, "developer"), (False, "previews"),
])
def test_recovered_return_replaces_the_partial_record_with_the_confirmed_grid(eng, monkeypatch, tmp_path, stash, failed_store):
    eng.reading_records = ReadingRecords(tmp_path / "reading-records", tmp_path / "developer")
    eng.ui_language = "en"
    eng.payloads.name = lambda key: {"chaos": "Chaos Orb", "divine": "Divine Orb", "mirror": "Mirror of Kalandra"}[key]
    eng._confidence = lambda _payload: {}

    def payload(run, _at):
        loot = sum(stack.quantity * stack.value_divine_unit for stack in run.loot.values())
        return {"loot_divine": loot, "cost_divine": 0, "profit_divine": loot}

    eng._run_payload = payload
    stores = (eng.reading_records.previews, eng.reading_records.developer)
    mkdir = type(tmp_path).mkdir
    blocked = getattr(eng.reading_records, failed_store) if failed_store else None

    def fail_store(path, *args, **kwargs):
        if path == blocked:
            raise PermissionError("Synthetic sharing violation")
        return mkdir(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(type(tmp_path), "mkdir", fail_store)
        run, clean = tooltip_return(eng, monkeypatch, new_stack=True, hidden_exalted=13, hidden_key="divine", visible_gain=False)
    key = (run.started_at.isoformat(), run.seed)
    partial, = {record.name for parent in stores if parent.exists() for record in parent.glob("rr-*")}
    assert payload(run, None)["profit_divine"] == 0
    expected = clean.copy()
    if stash:
        reading, *extra = READS[id(clean)]
        reading.items.append(coin(1, 6, "mirror", 1))
        READS[id(clean)] = (reading, *extra)
        y0, y1, x0, x1 = cell_box(1, 6)
        clean[y0:y1, x0:x1] = frame(items=[(1, 6)])[y0:y1, x0:x1]
        # The passive snapshot was already accepted by capture. Exercise reconciliation with a
        # later full inventory regardless of how the passive watcher happened to see the change.
        eng._snapshot(reading, "passiva", {}, 1, clean, Assessment(Quality.COMPLETE))
    else:
        show(eng, clean, 1.5)
        show(eng, clean, 1.5)
    assert payload(run, None)["profit_divine"] == 13
    recovered, = eng.reading_records.for_map(*key)
    assert recovered != partial
    for parent in stores:
        assert not (parent / partial).exists()
        folder = parent / recovered
        data = json.loads((folder / "reading.json").read_text(encoding="utf-8"))
        assert data["profit_divine"] == 13 and data["loot"]["return_divine"] == 13
        assert data["excluded_cells"] == {"tooltip": [], "unreadable": []}
        assert {"name": "Divine Orb", "quantity": 13, "confidence": .9, "cells": [[0, 0]]} in data["items"]
        assert all(item["name"] != "Mirror of Kalandra" for item in data["items"])
        assert np.array_equal(cv2.imread(str(folder / "grid.png")), expected)


def test_leaving_with_tooltip_keeps_visible_loot_and_one_missing_segment(eng, monkeypatch):
    run, _ = tooltip_return(eng, monkeypatch)
    eng._leave_hideout()
    eng.tracker.feed(AreaGenerated(T0 + timedelta(minutes=20), "MapAridPlains", 2))
    assert run.loot == stacks(chaos=5, divine=2)
    assert run.missing_segments == 1


def test_recovered_divines_keep_the_cached_quote(eng, monkeypatch):
    quote_at = "2026-11-20T18:30:00Z"
    pricing = eng.community.pricing
    monkeypatch.setattr(pricing, "reprice", lambda inventory: {
        key: stamped(stack.quantity, stack.value_divine_unit, SOURCE_CATALOG, quote_at)
        for key, stack in inventory.items()
    })
    run, clean = tooltip_return(eng, monkeypatch, new_stack=True, hidden_exalted=3, hidden_key="divine")
    show(eng, clean, 1.5)
    assert [(lot.quantity, lot.unit, lot.source, lot.quoted_at) for lot in run.loot["divine"].lots] == [
        (5, 1.0, SOURCE_CATALOG, quote_at),
    ]


def test_recovered_zero_price_item_keeps_closed_map_out_of_statistics(eng, monkeypatch, tmp_path):
    monkeypatch.setattr(eng.community.pricing, "reprice", lambda inventory: {
        key: stamped(stack.quantity, 0.0 if key == "exalted" else stack.value_divine_unit, SOURCE_CATALOG)
        for key, stack in inventory.items()
    })
    run, clean = tooltip_return(eng, monkeypatch, new_stack=True, visible_gain=False)
    show(eng, clean, 1.5)
    assert run.missing_segments == 0
    assert set(run.loot) == {"exalted"}
    run.ended_at = run.started_at + timedelta(minutes=5)
    run.league, run.league_confirmed = "Runes of Aldur", True
    store = RunStore(tmp_path / "stats.db")
    try:
        store.save(run)
        period = StatsDesk(store).periods(None, eng.tracker, run.ended_at, False)["all"]
        assert (period["overall"]["runs"], period["overall"]["left_out"]) == (0, 1)
    finally:
        store.close()


def test_reconciliation_corrects_the_visible_diff_if_the_hidden_stack_shrank(eng, monkeypatch):
    run, clean = tooltip_return(eng, monkeypatch, visible_exalted=3, hidden_exalted=0)
    assert run.loot == stacks(chaos=5, divine=2, exalted=3)
    show(eng, clean, 1.5)
    assert run.loot == stacks(chaos=5, divine=2)
    assert run.missing_segments == 0


@pytest.mark.parametrize("gap", ["db_late", "not_watching", "screen_blind", "closed", "auto_closed"])
def test_gap_prevents_a_new_stack_behind_the_tooltip_from_becoming_loot(eng, monkeypatch, gap):
    outcome = Outcome.CAPTURED if gap == "auto_closed" else Outcome.CAPTURED_OPEN
    run, clean = tooltip_return(eng, monkeypatch, new_stack=True, outcome=outcome)
    if gap == "auto_closed":
        assert eng.capture_status["return_pending"] is False
    if gap == "db_late":
        eng._db_spent += 1.0
    elif gap == "not_watching":
        eng.clock.now += 4.0  # even the first check after capture missed the interval
    elif gap == "screen_blind":
        def fail(window):
            raise ScreenShotError("screenshot indisponível")

        with monkeypatch.context() as patch:
            patch.setattr(eng.desktop, "grab_grid", fail)
            show(eng, eng.desktop.frame, 0.15)
    elif gap == "closed":
        show(eng, CLOSED, 0.3)
    show(eng, clean, 1.5)
    assert run.loot == stacks(chaos=5, divine=2)
    assert (run.missing_segments, eng.tracker.pending) == (1, False)
    assert eng.tracker.last_inventory == stacks(chaos=8, divine=2, exalted=6)
    assert eng.capture_status["reason"] == "tooltip_partial"


def test_passive_tooltip_after_failed_capture_does_not_claim_to_have_credited_loot(eng, monkeypatch):
    run, _ = tooltip_return(eng, monkeypatch, outcome=Outcome.GRID_TIMEOUT)
    back = eng.desktop.frame
    eng._passive_read(back, signature(back), eng.clock.now)
    assert not run.loot and eng.tracker.waiting
    assert (eng.capture_status["phase"], eng.capture_status["reason"], eng.capture_status["gained"]) == (
        "pending", "tooltip_covered", None)


def test_auto_closed_tooltip_without_visible_gain_stops_waiting_for_the_return(eng, monkeypatch):
    run, clean = tooltip_return(eng, monkeypatch, new_stack=True, visible_gain=False, outcome=Outcome.CAPTURED)
    assert run.loot == {} and run.missing_segments == 1
    assert (eng.capture_status["reason"], eng.capture_status["return_pending"]) == ("tooltip_covered", False)
    show(eng, CLOSED, 0.5)
    show(eng, clean, 0.5)
    assert run.loot == {} and not eng.tracker.pending
    assert (eng.capture_status["phase"], eng.capture_status["reason"]) == ("base", "tooltip_covered")
