"""Stack review regressions for old rows and incomplete reading evidence."""

from datetime import timedelta

import pytest

from test_hotfix_pending_cells import confirm
from test_quality import _key
from test_runs import T0
from test_stack_cell_counts import review_world as review_world
from truediv.quotes import Stack


def _older_base(world, *, quantity=None, pending=False):
    return world.engine.quality.add_read(T0 - timedelta(seconds=15), "passiva", world.engine.session_id,
                                        {"divine": Stack(quantity, 1.0)} if quantity else {},
                                        quantities={"divine": "Divine Orb"} if pending else {})


def _choose_base(world, run, read_id):
    return world.send(cmd="run_base_set", **_key(run), entry=1, read_id=read_id)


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


def test_rebasing_an_old_unmarked_label_recalculates_its_gain(review_world):
    world = review_world
    pending = _older_base(world, pending=True)
    legible = _older_base(world, quantity=5)
    run = world.play([(0, 0, 4)], [(0, 0, 8)])
    _remove_saved_counts(world)
    _choose_base(world, run, pending)
    cell, = world.review(run)["cells"]
    confirm(world, cell, 4)
    db = world.engine.store.db
    db.execute("DELETE FROM settings WHERE key IN (?, ?)", (f"review_manual:{cell['id']}", f"review_stack:{cell['id']}"))
    db.commit()
    world.engine.quality._changed()
    world.surfaces(run, 4)

    _choose_base(world, run, legible)
    assert world.review(run)["cells"] == []
    world.surfaces(run, 3)
    world.send(cmd="run_base_reset", **_key(run), entry=1)
    world.surfaces(run, 4)


def _assert_unproven(world, run):
    row = world.surfaces(run, 0, "unknown", firm=0)
    assert row["confidence"]["reasons"] == [{"code": "stack_unverified", "count": 1}]


def test_complete_labels_cannot_prove_a_gain_if_a_return_cell_is_missing(review_world):
    world = review_world
    run = world.play([(0, 0, 2)], [(0, 1, None), (0, 2, None)])
    cell, _ = world.review(run)["cells"]
    db = world.engine.store.db
    db.execute("DELETE FROM settings WHERE key = ?", (f"review_cells:{cell['id']}",))
    db.commit()
    confirm(world, cell, 5)
    _assert_unproven(world, run)


def test_old_pending_base_without_review_slots_cannot_prove_a_gain(review_world):
    world = review_world
    old = _older_base(world, pending=True)
    run = world.play([(0, 0, 2)], [(0, 1, None)])
    _choose_base(world, run, old)
    cell, = world.review(run)["cells"]
    assert cell["stack_side"] == "return"
    confirm(world, cell, 5)
    _assert_unproven(world, run)


def test_saved_count_group_cannot_use_a_different_active_base(review_world):
    world = review_world
    alternate = _older_base(world, quantity=4)
    run = world.play([(0, 0, 2)], [(0, 1, None)])
    cell, = world.review(run)["cells"]
    db = world.engine.store.db
    db.execute("UPDATE inventory_reads SET manual_read_id = ? WHERE run_seed = ?", (alternate, run.seed))
    db.commit()
    confirm(world, cell, 5)
    _assert_unproven(world, run)
