"""Quantity confidence follows the captured grid through the engine and saved totals."""

from contextlib import closing
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from truediv.contracts import SnapshotResult
from truediv.engine import Engine
from truediv.layout import grid_rect_for
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.map_drops import map_drops
from truediv.quotes import stamped
from truediv.read_quality import Assessment, Quality
from truediv.run_level import LEVEL
from truediv.store import RunStore


@pytest.mark.parametrize(("before", "after", "level", "manual"), [
    ((1920, 1080), (1920, 1080), "firm", False),
    ((2560, 1440), (2560, 1440), "firm", False),
    ((3840, 2160), (3840, 2160), "firm", False),
    ((1920, 1086), (1920, 1080), "approx", False),
    ((1920, 1017), (1920, 1017), "approx", False),
    ((1920, 1017), (1920, 1080), "approx", False),
    ((1920, 1080), (1920, 1017), "approx", False),
    ((1920, 1080), (1920, 1080), "approx", True),
])
def test_captured_geometry_marks_live_and_saved_profit(tmp_path, before, after, level, manual):
    log = tmp_path / "Client.txt"
    log.touch()
    path = tmp_path / "runs.sqlite3"
    engine = Engine(log, tmp_path / "cache", tmp_path / "captures", path, lambda _: None, offline=True)
    t0 = datetime.now(timezone.utc)

    def read(window, quantity, source):
        rect = grid_rect_for(*window)
        frame = np.zeros((rect.height, rect.width, 3), np.uint8)
        inventory = {"divine": stamped(quantity, 1.0, "unit")}
        engine._snapshot(SnapshotResult(), source, {}, 0.0, frame, Assessment(Quality.COMPLETE),
                         inventory=inventory, pieces=[])

    def go(area, seed, seconds):
        at = t0 + timedelta(seconds=seconds)
        engine.tracker.feed(AreaGenerated(at, area, seed))
        engine.tracker.feed(AreaLoaded(at, area, seed))

    with closing(engine.store):
        engine.tracker.league = lambda: ("Synthetic", True)
        go("HideoutSummit", 1, 0)
        if manual:
            read(before, 2, "passiva")  # Use a validated first read as the consumption reference.
            read((1920, 1017), 3, "passiva")
        read(before, 2, "passiva")
        go("MapPit", 7, 10)
        go("HideoutSummit", 1, 20)
        read(after, 5, "volta")
        run = engine.tracker.current
        assert run.loot["divine"].quantity == 3
        if manual:
            assert engine._confidence(engine.payloads.run(run, 0, True))["level"] == "firm"
            read_id, = engine.store.db.execute("SELECT id FROM inventory_reads WHERE estimated_counts = 1").fetchone()
            engine._q_run_base_set({"started_at": run.started_at.isoformat(), "seed": 7, "entry": 1, "read_id": read_id})
            assert run.loot["divine"].quantity == 2
        confidence = engine._confidence(engine.payloads.run(run, 0, True))
        assert confidence["level"] == level
        if level == "approx":
            assert confidence["firm_divine"] == 0 and confidence["reasons"] == [{"code": "estimated_counts", "count": 1}]
        assert engine.tracker.levels.of(run, unread=False) == level
        go("MapPit", 8, 30)
        engine._persist()

    with closing(RunStore(path)) as reopened:
        assert reopened.db.execute(f"SELECT {LEVEL} FROM runs WHERE seed = 7").fetchone() == (level,)


@pytest.mark.parametrize("previous_map", [False, True], ids=["first-grid", "prior-return"])
@pytest.mark.parametrize("reference_height", [1080, 1017], ids=["firm", "estimated"])
def test_consumption_reference_geometry_marks_live_and_saved_profit(tmp_path, previous_map, reference_height):
    log = tmp_path / "Client.txt"
    log.touch()
    path = tmp_path / "runs.sqlite3"
    engine = Engine(log, tmp_path / "cache", tmp_path / "captures", path, lambda _: None, offline=True)
    t0 = datetime.now(timezone.utc)

    def read(quantity, height=1080, source="passiva"):
        rect = grid_rect_for(1920, height)
        frame = np.zeros((rect.height, rect.width, 3), np.uint8)
        engine._snapshot(SnapshotResult(), source, {}, 0, frame, Assessment(Quality.COMPLETE),
                         inventory={"divine": stamped(quantity, 1.0, "unit")}, pieces=[])

    def go(area, seed, seconds):
        at = t0 + timedelta(seconds=seconds)
        engine.tracker.feed(AreaGenerated(at, area, seed))
        engine.tracker.feed(AreaLoaded(at, area, seed))

    estimated = reference_height != 1080
    level = "approx" if estimated else "firm"
    with closing(engine.store):
        engine.tracker.league = lambda: ("Synthetic", True)
        go("HideoutSummit", 1, 0)
        if previous_map:
            read(1)
            go("MapIceCave", 6, 3)
            go("HideoutSummit", 1, 6)
            read(5, reference_height, "volta")
        else:
            read(5, reference_height)
        read(2)
        go("MapPit", 7, 10)
        go("HideoutSummit", 1, 20)
        read(3, source="volta")

        run = engine.tracker.current
        assert run.consumed["divine"].quantity == 3 and run.loot["divine"].quantity == 1
        assert run.estimated_counts is estimated
        assert engine._confidence(engine.payloads.run(run, 0, True))["level"] == level
        go("MapPit", 8, 30)
        engine._persist()

    with closing(RunStore(path)) as reopened:
        assert reopened.db.execute(f"SELECT estimated_counts, {LEVEL} FROM runs WHERE seed = 7").fetchone() == (estimated, level)
        pit = next(summary for summary in map_drops(reopened, lambda inventory: [], None, None) if summary["area"] == "MapPit")
        assert pit["estimated_runs"] == int(estimated)


@pytest.mark.parametrize(("passive_estimated", "return_estimated", "consumed"), [
    (False, True, True), (True, False, True), (False, True, False),
])
def test_reconciled_return_only_marks_the_next_run_when_used_for_consumption(passive_estimated, return_estimated, consumed):
    from test_runs import HIDEOUT, at, go, inv
    from truediv.runs import RunTracker

    tracker = RunTracker()
    go(tracker, *HIDEOUT, 0, 2)
    tracker.snapshot(inv(divine=1), at(3))
    go(tracker, "MapPit", 7, 5, 7)
    go(tracker, *HIDEOUT, 15, 17)
    tracker.snapshot(inv(divine=5), at(18), return_view=inv(divine=5), estimated_counts=passive_estimated,
                     return_estimated_counts=return_estimated)
    tracker.snapshot(inv(divine=2 if consumed else 5), at(19))
    go(tracker, "MapPit", 8, 20, 22)
    assert tracker.current.consumed == (inv(divine=3) if consumed else {})
    assert tracker.current.estimated_counts is consumed
