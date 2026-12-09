"""Stack review regressions for old rows and incomplete reading evidence."""

from datetime import timedelta

import pytest

from test_hotfix_pending_cells import confirm
from test_quality import _key
from test_runs import T0
from test_stack_cell_counts import review_world as review_world


def _remove_saved_counts(world):
    db = world.engine.store.db
    db.execute("DELETE FROM settings WHERE key GLOB 'review_return:*' OR key GLOB 'review_stack:*'")
    db.commit()


@pytest.mark.parametrize("legacy", [True, False], ids=["legacy-delta", "complete-unproven-group"])
def test_stack_unverified_matches_database_in_memory(review_world, legacy):
    world = review_world
    run = world.play([(0, 0, 2)], [(0, 1, None)])
    if legacy:
        _remove_saved_counts(world)
    else:
        db = world.engine.store.db
        db.execute("DELETE FROM settings WHERE key GLOB 'review_return:*'")
        db.commit()
    cell, = world.review(run)["cells"]
    confirm(world, cell, 5)
    engine = world.engine
    now = T0 + timedelta(seconds=1800)
    database = engine._last_state = engine._state(now)
    memory = engine._memory_state(now)
    row, = database["runs"]
    assert row["loot_divine"] == (5 if legacy else 0)
    for confidence in (row["confidence"], database["confidence"]):
        assert confidence["level"] == "unknown"
        assert confidence["firm_divine"] == 0
        assert {reason["code"] for reason in confidence["reasons"]} == {"stack_unverified"}
    assert memory["runs"] == database["runs"]
    assert memory["current"] == database["current"]
    assert memory["confidence"] == database["confidence"]


@pytest.mark.parametrize("count", [True, False], ids=["return-count", "legacy-delta"])
def test_stack_side_tells_the_overlay_how_the_label_is_credited(review_world, count):
    world = review_world
    run = world.play([(0, 0, 7)], [(0, 1, None)])
    if not count:
        _remove_saved_counts(world)
    cell, = world.review(run)["cells"]
    assert cell["before_quantity"] == 7
    assert cell.get("stack_side") == ("return" if count else None)
    confirm(world, cell, 10 if count else 3)
    world.surfaces(run, 3, "firm" if count else "unknown", firm=3 if count else 0)
