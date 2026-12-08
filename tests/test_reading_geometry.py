"""Quantity confidence follows the captured grid through the engine and saved totals."""

from contextlib import closing
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from truediv.contracts import SnapshotResult
from truediv.engine import Engine
from truediv.layout import grid_rect_for
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.quotes import stamped
from truediv.read_quality import Assessment, Quality
from truediv.run_level import LEVEL
from truediv.store import RunStore


@pytest.mark.parametrize(("before", "after", "level", "manual"), [
    ((1920, 1080), (1920, 1080), "firm", False),
    ((2560, 1440), (2560, 1440), "firm", False),
    ((3840, 2160), (3840, 2160), "firm", False),
    ((1920, 1086), (1920, 1080), "firm", False),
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
