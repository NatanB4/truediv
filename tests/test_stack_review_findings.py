"""Stack review regressions for old rows and incomplete reading evidence."""

from datetime import timedelta

import pytest

from test_hotfix_pending_cells import confirm
from test_quality import _key
from test_runs import T0
from test_stack_cell_counts import review_world as review_world
from truediv import engine_late
from truediv.engine_late import LateRead
from truediv.quotes import Stack
from truediv.read_quality import Assessment, Quality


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


def test_reconstructed_return_survives_failure_to_extract_original_crops(review_world, monkeypatch):
    world = review_world
    occupied = frozenset({(0, 0), (0, 1)})
    monkeypatch.setattr("truediv.return_view.cell_art", lambda _: occupied)
    monkeypatch.setattr("truediv.return_view.flat_cells", lambda _: frozenset())
    monkeypatch.setattr("truediv.return_view.empty_cells", lambda *_: frozenset(
        (r, c) for r in range(5) for c in range(12) if (r, c) not in occupied))
    world.read(-5, [(0, 0, 2)])
    world.enter(0)
    world.return_to_hideout(600)
    world.read(600, [(0, 0, 3), (0, 1, None)], "volta", Assessment(Quality.PARTIAL))
    extract = engine_late.unknown_cells

    def extract_crops(frame, result, **kwargs):
        if frame is world.frame:
            raise ValueError("synthetic crop failure")
        return extract(frame, result, **kwargs)

    monkeypatch.setattr(engine_late, "unknown_cells", extract_crops)
    world.read(606, [(0, 0, 9), (0, 1, None)], frame=255 - world.frame)
    run = world.finish(615)
    key = _key(run)
    assert len(world.engine.reading_records.for_map(key["started_at"], key["seed"])) == 1
    entry, = world.review(run)["entries"]
    assert entry["base_read_id"] is not None
    cell, = world.review(run)["cells"]
    assert (cell["status"], cell["stack_side"], cell["image"]) == ("pending", "return", None)
    world.surfaces(run, 0, "unknown", firm=0)


@pytest.mark.parametrize("return_pending", [True, False], ids=["return-and-base-rows", "base-only-rows"])
def test_lost_delayed_base_leaves_the_return_reviewable(review_world, monkeypatch, return_pending):
    world = review_world
    engine = world.engine
    alternate = _older_base(world, quantity=2)
    engine.publish(force=True)
    with monkeypatch.context() as patch:
        patch.setattr(engine, "db_quiet", lambda: True)
        world.read(-5, [(0, 0, None)])
        base = engine.tracker._last_ref
        assert isinstance(base, LateRead) and base.id is None
        world.enter(0)
        world.return_to_hideout(600)
        world.read(600, [(0, 1, None if return_pending else 8)], "volta")

    insert = engine._insert_read

    def insert_read(read):
        if read is base:
            raise ValueError("synthetic lost delayed baseline")
        insert(read)

    monkeypatch.setattr(engine, "_insert_read", insert_read)
    run = world.finish()
    entry, = world.review(run)["entries"]
    assert entry["base_read_id"] is None
    cells = world.review(run)["cells"]
    assert [cell["stack_side"] for cell in cells] == (["return"] if return_pending else [])
    world.surfaces(run, 0, "unknown", firm=0)
    if return_pending:
        confirm(world, cells[0], 5)
        world.surfaces(run, 0, "unknown", firm=0)
    _choose_base(world, run, alternate)
    world.surfaces(run, 3 if return_pending else 6)
