"""Keep automatic return evidence through a manual baseline and its reversal."""

from datetime import timedelta

import numpy as np
import pytest

from history_world import World, csv_rows
from test_engine_resilience import _engine
from test_late_read import GH, GW
from test_quality import _key
from test_runs import HIDEOUT, T0, go
from truediv.contracts import DetectedItem, SnapshotResult
from truediv.quotes import stamped
from truediv.read_quality import Assessment, Quality


@pytest.fixture
def covered_return(tmp_path, monkeypatch):
    engine = _engine(tmp_path)
    engine.tracker.league = lambda: ("Test League", True)
    units = {"divine": 1.0, "chaos": 0.1, "exalted": 1.0}
    engine.community.pricing.reprice = lambda items: {
        key: stamped(stack.quantity, units[key], "manual") for key, stack in items.items()
    }
    frame = np.random.default_rng(42).integers(0, 255, (GH, GW, 3), dtype=np.uint8)
    occupied = frozenset({(0, 0), (0, 1), (0, 2)})
    covered = frozenset({(0, 3)})
    monkeypatch.setattr("truediv.return_view.cell_art", lambda _: occupied)
    monkeypatch.setattr("truediv.return_view.flat_cells", lambda _: frozenset())
    monkeypatch.setattr("truediv.return_view.empty_cells", lambda *_: frozenset(
        (r, c) for r in range(5) for c in range(12) if (r, c) not in occupied))

    def read(offset, stacks, source="passiva", assessment=Assessment(Quality.COMPLETE)):
        monkeypatch.setattr("truediv.engine_snapshot.datetime", type(
            "Clock", (), {"now": staticmethod(lambda: T0 + timedelta(seconds=offset))}))
        items = [DetectedItem(0, col, key if qty is not None else None, name, qty, 0.95,
                              units[key] if qty is not None else None, None, None,
                              pending_item_id=key if qty is None else None)
                 for col, (key, name, qty) in enumerate(stacks)]
        engine._snapshot(SnapshotResult(items=items), source, {}, 1.0, frame, assessment)

    try:
        read(-10, [])
        read(-5, [])
        go(engine.tracker, "MapPit", 7, 0, 0)
        go(engine.tracker, *HIDEOUT, 180, 180)
        loot = [("divine", "Divine Orb", 2), ("chaos", "Chaos Orb", 2)]
        read(180, [*loot, ("exalted", "Exalted Orb", None)], "volta",
             Assessment(Quality.PARTIAL, unreadable=covered, tooltip=covered))
        assert engine.tracker.pending
        read(186, [*loot, ("exalted", "Exalted Orb", 2)])
        assert not engine.tracker.pending
        go(engine.tracker, "MapPit", 8, 190, 190)
        engine._persist()
        yield World(engine), engine.tracker.runs[0]
    finally:
        engine.store.close()


@pytest.mark.parametrize("action", ["reset", "undo"])
@pytest.mark.parametrize("dismissed", [False, True])
def test_automatic_quantity_review_survives_manual_baseline(covered_return, action, dismissed):
    world, run = covered_return
    engine, key = world.engine, _key(run)

    def check():
        return world.send(cmd="run_check", **key)

    def figures():
        history = world.history(engine.session_id)
        row = next(row for row in history["runs"] if row["seed"] == run.seed)
        receipt = world.send(cmd="session_receipt", session=engine.session_id)
        csv = csv_rows(world.send(cmd="session_csv", session=engine.session_id))[0]
        assert row["loot_divine"] == history["totals"]["gross_divine"] == receipt["loot_divine"]
        return (row["loot_divine"], row["confidence"]["level"], row["unknown_pending"],
                receipt["coverage"]["counted"], receipt["rate_map"], csv["Conta no Div/h"])

    original = check()
    cell, = original["cells"]
    saved = engine.quality.cell(cell["id"])
    assert saved["suggested_id"] == "exalted" and not saved["image"]
    entry, = engine.quality.entries((key["started_at"], key["seed"]))
    assert not engine.quality.pending_quantities(entry.base_read_id)
    assert not engine.quality.pending_quantities(entry.read_id)
    if dismissed:
        world.send(cmd="cell_dismiss", id=cell["id"], confirm=True)
    # Observed on 412314d, before and after either route back to automatic.
    expected = (2.2, "approx", 0, 1, 44, "sim") if dismissed else (2.2, "unknown", 1, 0, None, "não")
    assert figures() == expected
    previous, = [candidate for candidate in original["entries"][0]["candidates"]
                 if candidate["read_id"] != entry.base_read_id]
    notice = world.send(cmd="run_base_set", **key, entry=1, read_id=previous["read_id"])
    assert check()["entries"][0]["manual"]
    if action == "undo":
        world.send(**notice["undo"])
    else:
        world.send(cmd="run_base_reset", **key, entry=1)
    assert figures() == expected
    restored = check()
    assert not restored["entries"][0]["manual"]
    surviving, = restored["cells"]
    assert surviving["id"] == cell["id"]
    assert surviving["status"] == ("dismissed" if dismissed else "pending")
    if dismissed:
        world.send(cmd="cell_restore", id=cell["id"])
    world.send(cmd="cell_label", id=cell["id"], item_id="exalted", quantity=1)
    assert figures() == (3.2, "firm", 0, 1, 64, "sim")
