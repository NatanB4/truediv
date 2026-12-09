import pytest

from client_log_fixture import HIDEOUT, MAP, OTHER_MAP
from test_relog_returns import LOGIN, engine_log as log_fixture, poll
from test_return_view import coin, frame
from truediv import stack_review
from truediv.contracts import CatalogItem, DetectedItem, SnapshotResult
from truediv.read_quality import Assessment, Quality

engine_log = log_fixture


@pytest.mark.parametrize("flow", ["normal", "proven", "abandoned"])
def test_relog_return_preserves_stack_review_only_after_proof(engine_log, monkeypatch, flow):
    log, _, open_engine = engine_log
    with open_engine() as engine:
        divine = CatalogItem("divine", "Divine Orb", "Currency", log.path.parent / "divine.png", 1.0, 0.0)
        monkeypatch.setattr(engine.catalog, "get", {"divine": divine}.get)

        def read(*items):
            grid = frame(items=[(item.row, item.col) for item in items])
            engine._snapshot(SnapshotResult(list(items)), "passiva", {}, 0, grid, Assessment(Quality.COMPLETE))

        def pending(col):
            return DetectedItem(0, col, None, "Divine Orb", None, 0.95, None, None, None, pending_item_id="divine")

        read(pending(0), coin(1, 0, "chaos", 10))
        log.visit(MAP)
        if flow != "normal":
            log.append(LOGIN)
        log.visit(HIDEOUT)
        poll(engine)
        run = engine.tracker.current
        key = (run.started_at.isoformat(), run.seed)
        read(pending(1), coin(0, 2, "divine", 2), coin(1, 0, "chaos", 15))

        if flow != "normal":
            assert run.loot == {} and run.missing_segments == 0
            assert not engine.quality.entries(key) and not engine.quality.cells(key)
            log.visit(OTHER_MAP if flow == "abandoned" else MAP)
            poll(engine)

        if flow == "abandoned":
            assert (run.loot, run.missing_segments) == ({}, 1)
            assert not engine.quality.entries(key) and not engine.quality.cells(key)
            return

        entry, = engine.quality.entries(key)
        assert entry.loot == run.loot and {item: stack.quantity for item, stack in run.loot.items()} == {"chaos": 5}
        assert run.missing_segments == 0
        returned = stack_review.read_return(engine.store.db, entry.read_id)
        assert returned == {"divine": (2, ((0, 1),)), "chaos": (15, ())}
        cells = engine.quality.cells(key)
        assert {(cell["stack_side"], cell["row"], cell["col"]) for cell in cells} == {
            ("base", 0, 0), ("return", 0, 1),
        }
        assert len(cells) == 2
        for cell in cells:
            engine._q_cell_label({"id": cell["id"], "item_id": "divine",
                                  "quantity": 3 if cell["stack_side"] == "base" else 5})
        assert {item: stack.quantity for item, stack in run.loot.items()} == {"chaos": 5, "divine": 4}
