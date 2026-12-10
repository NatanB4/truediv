import numpy as np
import pytest

from client_log_fixture import ClientLog, HIDEOUT, MAP, OTHER_MAP
from test_relog_returns import LOGIN, engine_log as log_fixture, inv, poll
from test_return_view import coin, frame
from truediv import engine_capture
from truediv.contracts import UNIDENTIFIED_UNIQUE_KEY, SnapshotResult, UnidentifiedUnique
from truediv.quality_store import BaseKind
from truediv.read_quality import Assessment, Quality
from truediv.runs import RunTracker, Stack
from truediv.unknown_cells import UnknownCell

engine_log = log_fixture


@pytest.mark.parametrize("same", [True, False], ids=["proven", "abandoned"])
def test_held_return_can_seed_consumption_only_after_character_confirmation(tmp_path, same):
    log = ClientLog(tmp_path / "Client.txt")
    tail, tracker = log.tail(), RunTracker()
    tracker.snapshot(inv(10), log.at)
    log.visit(MAP)
    log.append(LOGIN)
    log.visit(HIDEOUT)
    log.feed(tail, tracker)
    tracker.snapshot(inv(15), log.at, return_view=inv(15), return_estimated_counts=True)
    assert tracker._consumption_ref is None and not tracker._consumption_estimated_counts
    tracker.snapshot(inv(13), log.at)
    log.visit(MAP if same else OTHER_MAP)
    log.feed(tail, tracker)
    next_entry = tracker.current
    assert next_entry.consumed == (inv(2) if same else {})
    assert next_entry.estimated_counts is same


@pytest.mark.parametrize("flow", ["normal", "proven", "abandoned"])
def test_tooltip_return_resolved_passively_during_relog_matches_a_normal_return(engine_log, monkeypatch, flow):
    log, messages, open_engine = engine_log
    with open_engine() as engine:
        covered = frozenset({(0, 0)})
        before = SnapshotResult([coin(2, 0, "chaos", 10), coin(0, 0, "exalted", 3)])
        visible = SnapshotResult([coin(2, 0, "chaos", 15)])
        after = SnapshotResult([*visible.items, coin(0, 0, "exalted", 7)])
        engine._snapshot(before, "passiva", {}, 0, frame(items=[(0, 0), (2, 0)]), Assessment(Quality.COMPLETE))
        log.visit(MAP)
        if flow != "normal":
            log.append(LOGIN)
        log.visit(HIDEOUT)
        poll(engine)
        run = engine.tracker.current
        key = (run.started_at.isoformat(), run.seed)
        engine._snapshot(visible, "volta", {}, 0, frame(items=[(2, 0)], overlay=covered),
                         Assessment(Quality.PARTIAL, unreadable=covered, tooltip=covered))
        if flow == "normal":
            assert run.loot["chaos"].quantity == 5 and run.tooltip_partial_segments == 1
        else:
            assert run.loot == {} and run.missing_segments == 0
            assert engine.capture_status["reason"] == "relog_return"

        clear = frame(items=[(0, 0), (2, 0)])
        monkeypatch.setattr(engine_capture, "covered_tooltip_cells", lambda _: frozenset())
        monkeypatch.setattr(engine, "_read_grid", lambda _: (after, {}, 0))
        monkeypatch.setattr(engine, "_assess", lambda *_: Assessment(Quality.COMPLETE))
        engine._passive_read(clear, engine_capture.signature(clear), engine.mono())
        if flow != "normal":
            assert run.loot == {} and not engine.quality.entries(key)
            assert not engine.reading_records.for_map(*key)
            notice, = engine._notices_state()["items"]
            assert (notice["phase"], notice["reason"]) == ("pending", "relog_return")
        log.visit(OTHER_MAP if flow == "abandoned" else MAP)
        poll(engine)

        reveals = [reply["items"] for reply in messages if reply["type"] == "loot_revelation"]
        if flow == "abandoned":
            assert (run.loot, run.missing_segments, run.tooltip_partial_segments) == ({}, 1, 0)
            assert not engine.quality.entries(key) and not reveals
        else:
            expected = {"chaos": 5, "exalted": 4}
            assert {item: stack.quantity for item, stack in run.loot.items()} == expected
            assert len(engine.reading_records.for_map(*key)) == 1
            assert (engine.capture_status["phase"], engine.capture_status["reason"]) == ("done", None)
            assert engine._notices_state()["items"] == []
            entry, = engine.quality.entries(key)
            assert entry.loot == run.loot and entry.base_kind is BaseKind.FRESH
            assert (run.missing_segments, run.tooltip_partial_segments) == (0, 0)
            reveal, = reveals
            assert {item["id"]: item["quantity"] for item in reveal} == {"exalted": 4}


@pytest.mark.parametrize("later", ["unchanged", "moved", "moved_then_read"])
def test_proven_tooltip_read_publishes_visible_loot_and_resolves_the_relog_notice(engine_log, later):
    log, _, open_engine = engine_log
    with open_engine() as engine:
        covered = frozenset({(0, 0)})
        before = SnapshotResult([coin(2, 0, "chaos", 10), coin(0, 0, "exalted", 3)])
        visible = SnapshotResult([coin(2, 0, "chaos", 15)])
        engine._snapshot(before, "passiva", {}, 0, frame(items=[(0, 0), (2, 0)]), Assessment(Quality.COMPLETE))
        log.visit(MAP)
        log.append(LOGIN)
        log.visit(HIDEOUT)
        poll(engine)
        run = engine.tracker.current
        key = (run.started_at.isoformat(), run.seed)
        engine._snapshot(visible, "volta", {}, 0, frame(items=[(2, 0)], overlay=covered),
                         Assessment(Quality.PARTIAL, unreadable=covered, tooltip=covered))
        assert not run.loot and not engine.reading_records.for_map(*key)
        if later != "unchanged":
            engine.tracker.inventory_moved()
        if later == "moved_then_read":
            engine._snapshot(visible, "passiva", {}, 0, frame(items=[(2, 0)]), Assessment(Quality.COMPLETE))
        assert engine._visible_capture(log.at)["reason"] == "relog_return"

        log.visit(MAP)
        poll(engine)

        assert run.loot["chaos"].quantity == 5
        assert (run.missing_segments, run.tooltip_partial_segments) == (1, 1)
        assert len(engine.reading_records.for_map(*key)) == 1
        phase = "base" if later == "moved_then_read" else "pending"
        assert (engine.capture_status["phase"], engine.capture_status["reason"]) == (phase, "tooltip_partial")
        assert not engine.capture_status["return_pending"]
        assert [notice["reason"] for notice in engine._notices_state()["items"]] == ["tooltip_partial"]


@pytest.mark.parametrize("next_map", [MAP, OTHER_MAP], ids=["proven", "abandoned"])
def test_held_evidence_only_links_the_original_read_and_its_new_cells_after_proof(engine_log, monkeypatch, next_map):
    log, _, open_engine = engine_log
    with open_engine() as engine:
        kept_unique = UnidentifiedUnique(1, 0, 1, 2, ("Synthetic Amulet",), 0.7)
        new_unique = UnidentifiedUnique(1, 3, 1, 2, ("Synthetic Ring",), 0.8)
        kept_unknown = UnknownCell(2, 0, 1, np.zeros((64, 64, 3), np.uint8), np.zeros((24, 24), np.float32))
        new_unknown = UnknownCell(2, 3, 1, np.full((64, 64, 3), 35, np.uint8), np.full((24, 24), 35, np.float32))
        grid = np.zeros((262, 630, 3), np.uint8)

        def read(quantity, uniques=(), unknowns=()):
            monkeypatch.setattr("truediv.engine_late.unknown_cells", lambda *_, **__: list(unknowns))
            engine._last_unidentified = uniques
            inventory = inv(quantity)
            if uniques:
                inventory[UNIDENTIFIED_UNIQUE_KEY] = Stack(len(uniques), 0.0)
            engine._snapshot(SnapshotResult(), "passiva", {}, 0, grid, Assessment(Quality.COMPLETE), inventory=inventory)

        read(10, (kept_unique,), (kept_unknown,))
        log.visit(MAP)
        log.append(LOGIN)
        log.visit(HIDEOUT)
        poll(engine)
        run = engine.tracker.current
        key = (run.started_at.isoformat(), run.seed)
        read(15, (kept_unique, new_unique), (kept_unknown, new_unknown))
        assert run.loot == {} and not engine.quality.cells(key) and not engine.picks.pending(key)
        for quantity in range(16, 27):  # Evict ordinary recent reads while the original two grids are still needed.
            read(quantity)
        log.visit(next_map)
        poll(engine)

        if next_map == MAP:
            entry, = engine.quality.entries(key)
            assert entry.loot["chaos"].quantity == 5
            assert [(c["row"], c["col"]) for c in engine.quality.cells(key)] == [(2, 3)]
            assert [p["candidates"] for p in engine.picks.pending(key)] == [["Synthetic Ring"]]
        else:
            assert run.loot == {} and run.missing_segments == 1
            assert not engine.quality.entries(key) and not engine.quality.cells(key) and not engine.picks.pending(key)
