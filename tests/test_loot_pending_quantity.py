from datetime import timedelta

import numpy as np
import pytest

from test_late_read import GH, GW, open_engine
from test_quality import FakeEngine, T0, _key
from test_runs import HIDEOUT, at, go
from history_world import World
from test_engine_resilience import _engine
from truediv.contracts import DetectedItem, SnapshotResult
from truediv.quotes import Stack, stamped
from truediv.read_quality import Assessment, Quality
from truediv.run_level import LEVEL
from truediv.runs import RunTracker
from truediv.sessions import SessionStore
from truediv.store import RunStore


@pytest.mark.parametrize("before,after", [(None, 8), (8, None), (None, None)])
def test_pending_quantity_only_blocks_the_affected_item(tmp_path, monkeypatch, before, after):
    engine = open_engine(tmp_path)
    frame = np.full((GH, GW, 3), 20, np.uint8)
    clock = at(-5)
    monkeypatch.setattr("truediv.engine_capture._now", lambda: clock)

    def read(source, quantity, other):
        stack = DetectedItem(0, 0, "chaos" if quantity is not None else None, "Chaos Orb", quantity,
                             0.95, 0.5 if quantity is not None else None, None, None,
                             pending_item_id="chaos" if quantity is None else None)
        second = DetectedItem(1, 1, "exalted", "Exalted Orb", other, 0.96, 0.125, None, None)
        items = [stack, second]
        if source == "volta" and quantity is None:
            items.append(DetectedItem(1, 3, "chaos", "Chaos Orb", 12, 0.97, 0.5, None, None))
        engine._snapshot(SnapshotResult(items=items), source, {}, 1.0, frame, Assessment(Quality.COMPLETE))

    try:
        engine.tracker.league = lambda: ("Liga sintética", True)
        engine.community.pricing.reprice = lambda inventory: {
            key: stamped(s.quantity, s.value_divine_unit, "ninja") for key, s in inventory.items()
        }
        read("passiva", before, 2)
        go(engine.tracker, "MapPit", 7, 0, 2)
        go(engine.tracker, *HIDEOUT, 60, 62)
        clock += timedelta(seconds=68)
        read("volta", after, 5)
        run = engine.tracker.runs[-1]
        assert {key: stack.quantity for key, stack in run.loot.items()} == {"exalted": 3}
        assert run.loot_divine == 0.375
        check = engine._q_run_check({"started_at": run.started_at.isoformat(), "seed": run.seed})
        sides = {side for side, quantity in (("base", before), ("return", after)) if quantity is None}
        assert len(check["cells"]) == len(sides)
        assert {cell["stack_side"] for cell in check["cells"]} == sides
        for cell in check["cells"]:
            assert (cell["status"], cell["quantity"], cell["item_id"], cell["name"]) == ("pending", None, "chaos", "Chaos Orb")
            assert cell["unit"] is None and cell["image"].startswith("file:")
            assert cell.get("before_quantity") == before
        confidence = engine._with_quality(engine.payloads.run(run, 0, True))["confidence"]
        assert confidence["level"] == "unknown"
        assert {"code": "unknown_cells", "count": len(sides)} in confidence["reasons"]
    finally:
        engine.store.close()


def test_manual_base_with_pending_quantity_never_reintroduces_unconfirmed_loot(tmp_path):
    engine = FakeEngine(tmp_path)
    try:
        alternate = engine.quality.add_read(T0 - timedelta(minutes=2), "passiva", engine.session_id, {},
                                            quantities={"exalted": "Exalted Orb"})
        engine.read({"exalted": Stack(4, 0.125)}, at=T0 - timedelta(minutes=1))
        engine.go("MapPit", 7, T0)
        engine.go(HIDEOUT[0], 1, T0 + timedelta(minutes=1))
        engine.read({"exalted": Stack(8, 0.125)}, at=T0 + timedelta(minutes=1))
        run = engine.tracker.runs[-1]
        key = _key(run)
        assert run.loot_divine == 0.5

        assert engine.send("run_base_set", **key, entry=1, read_id=alternate)["type"] == "notice"
        assert run.loot == {}
        cell, = engine.send("run_check", **key)["cells"]
        assert cell["item_id"] == "exalted" and cell["status"] == "pending" and cell["image"] is None
        assert "before_quantity" not in cell
        assert engine.send("cell_label", id=cell["id"], item_id="exalted", quantity=2)["type"] == "notice"

        assert engine.send("run_base_reset", **key, entry=1)["type"] == "notice"
        assert run.loot["exalted"].quantity == 4
        assert engine.send("run_check", **key)["entries"][0]["loot_divine"] == 0.5
    finally:
        engine.store.close()


@pytest.mark.parametrize("previous_pending", [False, True])
def test_pending_consumption_marks_live_and_saved_map(tmp_path, previous_pending):
    tracker = RunTracker(league=lambda: ("Liga sintética", True))
    pending = {"chaos": "Chaos Orb"}
    previous = {"exalted": Stack(3, 1.0)}
    base = {"exalted": Stack(1, 1.0)}
    (base if previous_pending else previous)["chaos"] = Stack(8, 0.5)
    tracker.snapshot(previous, at(-5), pending_quantities=pending if previous_pending else {})
    tracker.snapshot(base, at(-2), pending_quantities={} if previous_pending else pending)
    go(tracker, "MapPit", 7, 0, 2)
    go(tracker, *HIDEOUT, 60, 62)
    tracker.snapshot(base, at(63), ref=7, pending_quantities={} if previous_pending else pending)
    run = tracker.current
    assert run.consumed == {"exalted": Stack(2, 1.0)}
    assert tracker.levels.of(run, unread=False) == "unknown"

    tracker.close_session(at(90))
    store = RunStore(tmp_path / "consumption.db")
    try:
        store.save(run, 1)
        loaded, = SessionStore(store).runs(1)
        assert tracker.levels.of(loaded, unread=False) == "unknown"
        assert store.db.execute(f"SELECT {LEVEL} FROM runs").fetchone() == ("unknown",)
    finally:
        store.close()


@pytest.fixture
def consumption_map(tmp_path):
    engine = _engine(tmp_path)
    engine.tracker.league = lambda: ("Liga sintética", True)

    def play(*, two=False, other_unknown=False, previous_pending=False, both_sides=False, mixed=False):
        def read(inventory, offset, pending=None, unknown=False):
            instant = T0 + timedelta(seconds=offset)
            frame = np.random.default_rng(5).integers(0, 255, (100, 240, 3), dtype=np.uint8)
            result = SnapshotResult(items=[DetectedItem(1, 1, None, None, 1, 0.3, 0, 0, 0)] if unknown else [])
            ref = engine._record_read(frame, result, inventory, "passiva", instant, quantities=pending)
            engine.tracker.snapshot(inventory, instant, ref=ref, pending_quantities=pending)
            engine._after_read(ref)
            engine._persist()

        key = "ancient-crisis-fragment"
        before = {"exalted": stamped(8, 0.5, "ninja")}
        base = {"exalted": stamped(5, 0.5, "ninja")}
        pending = {"exalted": "Exalted Orb"}
        if two:
            before[key] = stamped(6, 1, "ninja")
            pending[key] = "Ancient Crisis Fragment"
        if (previous_pending or both_sides) and not mixed:
            before.pop("exalted")
        if (not previous_pending or both_sides) and not mixed:
            base.pop("exalted")
        read(before, -10, pending if previous_pending or both_sides else None)
        read(base, -5, pending if not previous_pending or both_sides else None)
        go(engine.tracker, "MapPit", 7, 0, 0)
        go(engine.tracker, *HIDEOUT, 180, 180)
        read({**base, "divine": stamped(3, 1, "ninja")}, 180, None if previous_pending else pending,
             unknown=other_unknown)
        go(engine.tracker, "MapPit", 8, 190, 190)
        engine._persist()
        return World(engine), engine.tracker.runs[0]

    try:
        yield play
    finally:
        engine.store.close()


def _consumption_view(world, run):
    history = world.history("all")
    row = next(row for row in history["runs"] if row["seed"] == run.seed)
    return row, history["totals"]


def _confirm_quantity(world, run, item_id, quantity, side=None):
    cells = world.send(cmd="run_check", **_key(run))["cells"]
    pending = [cell for cell in cells if cell.get("consumption_side") and cell.get("item_id") == item_id
               and (side is None or cell["consumption_side"] == side)]
    assert len(pending) == 1
    cell, = pending
    world.send(cmd="cell_label", id=cell["id"], item_id=item_id, quantity=quantity)
    return cell["id"]


def test_label_reports_a_missing_map_when_recalculating_consumption(consumption_map):
    world, run = consumption_map()
    trigger = """CREATE TEMP TRIGGER remove_run_after_label AFTER UPDATE ON unknown_cells
                 BEGIN DELETE FROM runs WHERE seed = 7; END"""
    world.engine.store.db.execute(trigger)
    review = world.send(cmd="run_check", **_key(run))
    cell, = [cell for cell in review["cells"] if cell.get("consumption_side")]
    world.engine.commands.put({"cmd": "cell_label", "id": cell["id"], "item_id": "exalted", "quantity": 2})
    world.engine._handle_commands()

    assert next(reply for reply in world.engine.emitted if reply["type"] == "error") == {
        "type": "error", "code": "engine.unique.run_missing", "params": {},
        "message": "Esse mapa não está mais no histórico.", "cmd": "cell_label",
    }
    assert _consumption_view(world, run)[0]["consumption_pending"]


@pytest.mark.parametrize("previous_pending", [False, True])
def test_label_clears_consumption_pending_and_restores_div_per_hour(consumption_map, previous_pending):
    world, run = consumption_map(previous_pending=previous_pending)
    # The loot label is a delta. Only the inventory quantity can establish consumption.
    for cell in world.send(cmd="run_check", **_key(run))["cells"]:
        if cell.get("item_id") == "exalted" and not cell.get("consumption_side"):
            world.send(cmd="cell_dismiss", id=cell["id"], confirm=True)
    row, totals = _consumption_view(world, run)
    assert row["consumption_pending"] and totals["coverage"]["counted"] == 0

    _confirm_quantity(world, run, "exalted", 8 if previous_pending else 5)
    row, totals = _consumption_view(world, run)
    assert not row["consumption_pending"]
    assert [(item["id"], item["quantity"]) for item in row["consumed"]] == [("exalted", 3)]
    assert row["loot_divine"] == 3
    assert row["confidence"]["level"] == ("firm" if previous_pending else "approx")
    assert totals["coverage"]["counted"] == 1 and totals["rate_map"] == pytest.approx(60)


def test_undo_restores_consumption_pending_in_history(consumption_map):
    world, run = consumption_map(previous_pending=True)
    world.engine.tracker.forget_record(run)  # edit a map that only exists in the database
    cell = _confirm_quantity(world, run, "exalted", 8)
    assert not _consumption_view(world, run)[0]["consumption_pending"]
    world.send(cmd="cell_restore", id=cell)
    row, totals = _consumption_view(world, run)
    assert row["consumption_pending"] and row["consumed"] == []
    assert totals["coverage"]["counted"] == 0


def test_historical_undo_keeps_consumption_from_another_entry(consumption_map):
    world, run = consumption_map(previous_pending=True)
    run.consumed = {"exalted": stamped(2, 2.0, "ninja")}  # already confirmed consumption from a different entry
    world.engine.store.save(run)
    world.engine.tracker.forget_record(run)
    cell = _confirm_quantity(world, run, "exalted", 8)
    assert _consumption_view(world, run)[0]["consumed"][0]["quantity"] == 5
    world.send(cmd="cell_restore", id=cell)
    item, = _consumption_view(world, run)[0]["consumed"]
    assert (item["quantity"], item["total"]) == (2, 4.0)
    world.send(cmd="run_cost", **_key(run), source="suggestion")
    assert _consumption_view(world, run)[0]["cost_divine"] == 4.0


def test_one_of_two_quantity_labels_keeps_consumption_pending(consumption_map):
    world, run = consumption_map(two=True)
    _confirm_quantity(world, run, "exalted", 5)
    row, totals = _consumption_view(world, run)
    assert row["consumption_pending"] and row["confidence"]["level"] == "unknown"
    assert totals["coverage"]["counted"] == 0
    _confirm_quantity(world, run, "ancient-crisis-fragment", 2)
    row, _ = _consumption_view(world, run)
    assert not row["consumption_pending"]
    assert {item["id"]: item["quantity"] for item in row["consumed"]} == {
        "exalted": 3, "ancient-crisis-fragment": 4,
    }


def test_other_unknown_reason_survives_consumption_confirmation(consumption_map):
    world, run = consumption_map(previous_pending=True, other_unknown=True)
    _confirm_quantity(world, run, "exalted", 8)
    row, totals = _consumption_view(world, run)
    assert not row["consumption_pending"] and row["confidence"]["level"] == "unknown"
    assert row["confidence"]["reasons"] == [{"code": "unknown_cells", "count": 1}]
    assert totals["coverage"]["counted"] == 0


def test_same_item_pending_in_both_reads_requires_both_quantities(consumption_map):
    world, run = consumption_map(both_sides=True)
    _confirm_quantity(world, run, "exalted", 5, "entry")
    row, _ = _consumption_view(world, run)
    assert row["consumption_pending"] and row["consumed"] == []
    _confirm_quantity(world, run, "exalted", 8, "previous")
    row, _ = _consumption_view(world, run)
    assert not row["consumption_pending"]
    assert [(item["id"], item["quantity"]) for item in row["consumed"]] == [("exalted", 3)]


def test_failed_consumption_write_rolls_back_the_label_and_live_map(consumption_map):
    world, run = consumption_map(previous_pending=True)
    cells = world.send(cmd="run_check", **_key(run))["cells"]
    cell, = [cell for cell in cells if cell.get("consumption_side")]
    world.engine.store.db.execute("""CREATE TRIGGER fail_consumption BEFORE UPDATE OF consumed_json ON runs
                                    BEGIN SELECT RAISE(ABORT, 'falha sintética'); END""")
    world.engine.commands.put({"cmd": "cell_label", "id": cell["id"], "item_id": "exalted", "quantity": 8})
    world.engine._handle_commands()
    assert any(reply["type"] == "error" for reply in world.engine.emitted)
    assert run.consumption_pending and not run.consumed
    assert world.send(cmd="run_check", **_key(run))["cells"][0]["status"] == "pending"
    world.engine.store.db.execute("DROP TRIGGER fail_consumption")
    _confirm_quantity(world, run, "exalted", 8)
    assert not _consumption_view(world, run)[0]["consumption_pending"]


def test_history_seal_reports_pending_consumption(consumption_map):
    world, run = consumption_map(previous_pending=True)
    row, totals = _consumption_view(world, run)
    assert row["confidence"]["level"] == "unknown"
    assert {"code": "consumption_pending", "count": 1} in row["confidence"]["reasons"]
    assert totals["coverage"]["counted"] == 0


@pytest.mark.parametrize(("previous_pending", "entered"), [(True, 7), (False, 1)])
def test_label_adds_the_pending_stack_to_the_already_read_total(consumption_map, previous_pending, entered):
    world, run = consumption_map(previous_pending=previous_pending, mixed=True)
    cell, = [c for c in world.send(cmd="run_check", **_key(run))["cells"] if c.get("consumption_side")]
    world.send(cmd="cell_label", id=cell["id"], item_id="exalted", quantity=4 if previous_pending else 2)
    row, _ = _consumption_view(world, run)
    assert [(item["id"], item["quantity"]) for item in row["consumed"]] == [("exalted", entered)]
    assert cell["consumption_read_quantity"] == (8 if previous_pending else 5)


def test_two_pending_stacks_of_the_same_item_need_two_labels(tmp_path, monkeypatch):
    engine = _engine(tmp_path)
    engine.tracker.league = lambda: ("Liga sintética", True)
    frame = np.random.default_rng(7).integers(0, 255, (GH, GW, 3), dtype=np.uint8)

    def read(offset, *items):
        monkeypatch.setattr("truediv.engine_capture._now", lambda: T0 + timedelta(seconds=offset))
        engine._snapshot(SnapshotResult(items=list(items)), "passiva", {}, 1.0, frame, Assessment(Quality.COMPLETE))

    def exalted(col, quantity=None):
        return DetectedItem(0, col, "exalted" if quantity is not None else None, "Exalted Orb", quantity,
                            0.95, 0.5 if quantity is not None else None, None, None,
                            pending_item_id="exalted" if quantity is None else None)

    try:
        read(-10, exalted(1, 8), exalted(2), exalted(3))
        read(-5, exalted(1, 5))
        go(engine.tracker, "MapPit", 7, 0, 0)
        go(engine.tracker, *HIDEOUT, 180, 180)
        read(180, exalted(1, 5))
        go(engine.tracker, "MapPit", 8, 190, 190)
        engine._persist()
        world, run = World(engine), engine.tracker.runs[0]
        cells = [cell for cell in world.send(cmd="run_check", **_key(run))["cells"] if cell.get("consumption_side")]
        assert len(cells) == 2
        assert cells[0]["image"] and cells[1]["image"] and cells[0]["image"] != cells[1]["image"]
        world.send(cmd="cell_label", id=cells[0]["id"], item_id="exalted", quantity=4)
        row, totals = _consumption_view(world, run)
        assert row["consumption_pending"] and row["consumed"] == [] and totals["coverage"]["counted"] == 0
        pending, = [cell for cell in world.send(cmd="run_check", **_key(run))["cells"] if cell["status"] == "pending"]
        assert (pending["consumption_read_quantity"], pending["consumption_labeled_quantity"]) == (8, 4)
        world.send(cmd="cell_label", id=cells[1]["id"], item_id="exalted", quantity=3)
        row, _ = _consumption_view(world, run)
        assert not row["consumption_pending"]
        assert [(item["id"], item["quantity"]) for item in row["consumed"]] == [("exalted", 10)]
        world.send(cmd="cell_restore", id=cells[0]["id"])
        row, _ = _consumption_view(world, run)
        assert row["consumption_pending"] and row["consumed"] == []
    finally:
        engine.store.close()


@pytest.mark.parametrize("historical", [False, True])
def test_suggested_cost_recalculates_after_labels_and_undo(consumption_map, historical):
    world, run = consumption_map(two=True)
    if historical:
        world.engine.tracker.forget_record(run)
    world.send(cmd="run_cost", **_key(run), source="suggestion")
    _confirm_quantity(world, run, "exalted", 5)
    frag = _confirm_quantity(world, run, "ancient-crisis-fragment", 2)
    row, _ = _consumption_view(world, run)
    assert row["cost_divine"] == 5.5 and not row["consumption_pending"]
    world.send(cmd="cell_restore", id=frag)
    row, _ = _consumption_view(world, run)
    assert row["cost_divine"] == 1.5 and row["consumption_pending"]
