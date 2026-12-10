"""Stack labels describe one cell. Only the proven increase is map loot."""

from datetime import timedelta
import json
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import url2pathname

import cv2
import numpy as np
import pytest

from history_world import World
from test_engine_resilience import _engine
from test_hotfix_pending_cells import confirm, shown
from test_late_read import GH, GW
from test_quality import _key
from test_runs import HIDEOUT, T0, go
from test_unique_picks import ASTRA, HH, FakeUniques, piece
from truediv import retention
from truediv.contracts import UNIDENTIFIED_UNIQUE_KEY as UNID, DetectedItem, SnapshotResult
from truediv.quotes import stamped
from truediv.read_quality import Assessment, Quality
from truediv.return_view import Piece
from truediv.unknown_cells import unknown_cells


class ReviewWorld(World):
    def __init__(self, path, monkeypatch):
        self.path, self.patch = path, monkeypatch
        self.frame = np.random.default_rng(42).integers(0, 255, (GH, GW, 3), dtype=np.uint8)
        self.quote = 1.0
        self.open()

    def open(self):
        super().__init__(_engine(self.path))
        self.engine.tracker.league = lambda: ("Test League", True)
        self.engine.community.pricing.reprice = lambda items: {
            key: stamped(stack.quantity, self.quote, "manual") if key == "divine" else stack
            for key, stack in items.items()
        }

    def read(self, offset, stacks, source="passiva", assessment=None, *, inventory=None, spots=(), frame=None):
        instant = T0 + timedelta(seconds=offset)
        self.patch.setattr("truediv.engine_snapshot.datetime", type(
            "Clock", (), {"now": staticmethod(lambda: instant)}))
        items = [DetectedItem(row, col, "divine" if qty is not None else None, "Divine Orb", qty, 0.95,
                              1.0 if qty is not None else None, None, None,
                              pending_item_id="divine" if qty is None else None)
                 for row, col, qty in stacks]
        pieces = None if inventory is None else [*self.engine._pieces(SnapshotResult(items=items)), *spots]
        self.engine._snapshot(SnapshotResult(items=items), source, {}, 1.0,
                              self.frame if frame is None else frame, assessment or Assessment(Quality.COMPLETE),
                              inventory=inventory, pieces=pieces)

    def enter(self, offset, seed=7):
        go(self.engine.tracker, "MapPit", seed, offset, offset)

    def return_to_hideout(self, offset):
        go(self.engine.tracker, *HIDEOUT, offset, offset)

    def finish(self, offset=610, *, next_map=False):
        run = self.engine.tracker.runs[-1]
        if next_map:
            self.enter(offset, seed=run.seed + 1)
        else:
            self.engine.tracker.close_session(T0 + timedelta(seconds=offset))
        self.engine._persist()
        return run

    def play(self, before, after, *, next_map=False, **kwargs):
        self.read(-5, before, **kwargs)
        self.enter(0)
        self.return_to_hideout(600)
        self.read(600, after, "volta")
        return self.finish(next_map=next_map)

    def review(self, run):
        return self.send(cmd="run_check", **_key(run))

    def surfaces(self, run, loot, level="firm", *, firm=None):
        row, totals, receipt, csv = shown(self, run, self.engine.session_id)
        state = self.engine._state(T0 + timedelta(seconds=1800))
        live = next(saved for saved in state["runs"] if saved["seed"] == run.seed)
        assert row["loot_divine"] == totals["gross_divine"] == receipt["loot_divine"] == live["loot_divine"] == loot
        assert row["confidence"]["level"] == live["confidence"]["level"] == level
        assert receipt["confidence"]["level"] == level
        counted = int(level != "unknown")
        assert totals["coverage"]["counted"] == receipt["coverage"]["counted"] == state["session"]["coverage"]["counted"] == counted
        assert csv["Loot (div)"] == f"{loot:.3f}".replace(".", ",")
        assert csv["Conta no Div/h"] == ("sim" if counted else "não")
        seconds = run.map_seconds
        rate = loot * 3600 / seconds if counted else None
        assert totals["rate_map"] == receipt["rate_map"] == state["session"]["rate_map"] == rate
        if level == "firm" or firm is not None:
            expected = loot if firm is None else firm
            assert row["confidence"]["firm_divine"] == live["confidence"]["firm_divine"] == expected
            assert receipt["confidence"]["firm_divine"] == expected
        return row

    def saved_runs(self):
        return self.engine.store.db.execute("SELECT * FROM runs ORDER BY seed").fetchall()


@pytest.fixture
def review_world(tmp_path, monkeypatch):
    world = ReviewWorld(tmp_path, monkeypatch)
    try:
        yield world
    finally:
        world.engine.store.close()


@pytest.mark.parametrize(("before", "after", "quantities", "gain"), [
    ([(0, 0, 2)], [(0, 1, None)], [2], 0),
    ([(0, 0, None)], [(0, 1, None)], [3, 3], 0),
    ([(0, 0, 7)], [(0, 0, None)], [7], 0),
    ([(0, 0, 7)], [(0, 0, None)], [10], 3),
    ([], [(0, 1, None), (0, 2, None)], [3, 2], 5),
    ([(0, 0, None)], [(0, 0, None), (0, 1, None)], [7, 10, 3], 0),
    ([(0, 0, 3), (0, 1, None)], [(0, 0, None)], [7, 4], 0),
    ([(0, 0, 3), (0, 1, None)], [(0, 0, None)], [9, 4], 2),
], ids=["move-legible", "move-pending", "unchanged", "increase", "multi-slot", "split", "merge", "merge-with-drop"])
def test_stack_cell_counts_use_both_sides(review_world, before, after, quantities, gain):
    world = review_world
    run = world.play(before, after)
    world.surfaces(run, 0, "unknown")
    world.quote = 2.0
    cells = world.review(run)["cells"]
    assert len(cells) == len(quantities)
    for cell, quantity in zip(cells, quantities, strict=True):
        confirm(world, cell, quantity)
    row = world.surfaces(run, gain * 2.0)
    assert [(item["id"], item["quantity"]) for item in row["loot"]] == ([("divine", gain)] if gain else [])


def test_one_label_and_undo_leave_the_run_unchanged(review_world):
    world = review_world
    run = world.play([], [(0, 1, None), (0, 2, None)])
    first, _second = world.review(run)["cells"]
    before = world.saved_runs()
    notice = confirm(world, first, 3)
    world.surfaces(run, 0, "unknown")
    assert world.saved_runs() == before
    world.send(**notice["undo"])
    world.surfaces(run, 0, "unknown")
    assert world.saved_runs() == before


def test_same_position_has_a_label_for_each_side(review_world):
    world = review_world
    run = world.play([(0, 0, None)], [(0, 0, None)])
    cells = world.review(run)["cells"]
    assert len(cells) == 2
    assert {cell["stack_side"] for cell in cells} == {"base", "return"}
    assert len({cell["image"] for cell in cells}) == 2
    for cell in cells:
        confirm(world, cell, 7)
    world.surfaces(run, 0)


def test_stack_reviews_cover_two_full_inventories_of_one_item(review_world):
    world = review_world
    unread = [(r, c, None) for r in range(5) for c in range(12)]
    run = world.play(unread, unread)
    cells = world.review(run)["cells"]
    assert len(cells) == len({c["id"] for c in cells}) == 120
    assert sum(c["stack_side"] == "base" for c in cells) == 60
    world.send(**confirm(world, cells[-1], 2)["undo"])
    assert world.review(run)["cells"][-1]["status"] == "pending"


@pytest.mark.parametrize(("legible_quote", "label_quote", "loot", "firm"), [(2, None, 4, 4), (None, 3, 3, 3)])
def test_an_unpriced_lot_never_uses_another_lots_quote(review_world, legible_quote, label_quote, loot, firm):
    world = review_world
    world.quote = legible_quote
    world.read(-5, [])
    world.enter(0)
    world.return_to_hideout(300)
    world.read(300, [(0, 0, 2)], "volta")
    world.enter(305)
    world.return_to_hideout(605)
    world.read(605, [(0, 0, None)], "volta")
    run = world.finish(615)
    world.quote = label_quote
    cell, = world.review(run)["cells"]
    confirm(world, cell, 3)
    row = world.surfaces(run, loot, "approx", firm=firm)
    item, = row["loot"]
    assert (item["quantity"], item["unpriced"]) == (3, 1 if label_quote is None else 2)


def test_naming_a_unique_preserves_stack_credit_and_excludes_the_held_piece(review_world):
    world = review_world
    world.engine.unique_reader = FakeUniques()
    world.read(-5, [(0, 0, 7)], inventory={"divine": stamped(7, 1, "manual"), ASTRA: stamped(1, 2.5, "manual")},
               spots=[Piece(frozenset({(1, 0), (2, 0)}), ASTRA, 1)])
    world.enter(0)
    world.return_to_hideout(600)
    world.engine._last_unidentified = (piece(1, 0, "Astramentis"), piece(1, 2, "Headhunter"))
    world.read(600, [(0, 0, None)], "volta", inventory={UNID: stamped(2, None, "none")},
               spots=[Piece(frozenset({(1, c), (2, c)}), UNID, 1) for c in (0, 2)])
    run = world.finish()
    cell, = world.review(run)["cells"]
    confirm(world, cell, 10)
    row = world.surfaces(run, 3, "approx", firm=3)
    pending, = row["unidentified"]
    world.send(cmd="unique_identify", **_key(run), id=pending["id"], item_id=HH)
    row = world.surfaces(run, 43)
    assert {item["id"]: item["quantity"] for item in row["loot"]} == {"divine": 3, HH: 1}


def test_shared_return_read_is_evidence_for_each_entry_independently(review_world):
    world = review_world
    first = world.play([(0, 0, 2)], [(0, 1, None)], next_map=True)
    world.return_to_hideout(1210)
    world.read(1210, [(0, 1, 6)], "volta")
    second = world.finish(1220)
    db = world.engine.store.db
    assert db.execute("SELECT id FROM inventory_reads WHERE run_seed = ?", (first.seed,)).fetchone() == db.execute(
        "SELECT base_read_id FROM inventory_reads WHERE run_seed = ?", (second.seed,)).fetchone()
    before = world.saved_runs()
    cell, = world.review(first)["cells"]
    confirm(world, cell, 5)
    after = world.saved_runs()
    assert after[0] != before[0] and after[1:] == before[1:]
    rows = {row["seed"]: row for row in world.history(world.engine.session_id)["runs"]}
    assert rows[first.seed]["loot_divine"] == 3
    assert rows[second.seed]["loot_divine"] == 0 and rows[second.seed]["unknown_pending"] == 1


@pytest.mark.parametrize("lost", [False, True], ids=["automatic", "lost-base"])
def test_reset_withdraws_manual_credit_and_invalidates_undo(review_world, lost):
    world = review_world
    world.read(-20, [(0, 0, 4)])
    world.read(-15, [(0, 0, None)])
    world.read(-5, [(0, 0, 4)])
    if lost:
        go(world.engine.tracker, "G_Endgame_Town", 1, -3, -3)
    world.enter(0)
    world.return_to_hideout(600)
    world.read(600, [(0, 0, 8)], "volta")
    run = world.finish()
    choice = next(c for c in world.review(run)["entries"][0]["candidates"] if c["value_divine"] == 0)
    world.send(cmd="run_base_set", **_key(run), entry=1, read_id=choice["read_id"])
    cell, = world.review(run)["cells"]
    label = confirm(world, cell, 2)
    world.send(cmd="run_base_reset", **_key(run), entry=1)
    world.surfaces(run, 0 if lost else 4, "unknown" if lost else "firm")
    assert world.review(run)["cells"] == []
    before = world.saved_runs()
    world.engine.emitted.clear()
    world.engine.commands.put(label["undo"])
    world.engine._handle_commands()
    assert any(m.get("code") == "engine.quality.cell_missing" for m in world.engine.emitted)
    assert world.saved_runs() == before
    assert [n["reason"] for n in world.engine._notices_state()["items"]] == (["no_base"] if lost else [])


def test_partial_return_freezes_reconstructed_subtotal_and_positions(review_world, monkeypatch):
    world = review_world
    occupied = frozenset({(0, 0), (0, 1), (0, 2)})
    covered = frozenset({(0, 1)})
    monkeypatch.setattr("truediv.return_view.cell_art", lambda _: occupied)
    monkeypatch.setattr("truediv.return_view.flat_cells", lambda _: frozenset())
    monkeypatch.setattr("truediv.return_view.empty_cells", lambda *_: frozenset(
        (r, c) for r in range(5) for c in range(12) if (r, c) not in occupied))
    world.read(-5, [(0, 0, 2)])
    world.enter(0)
    world.return_to_hideout(600)
    world.read(600, [(0, 0, 3), (0, 1, None), (0, 2, None)], "volta",
               Assessment(Quality.PARTIAL, unreadable=covered, tooltip=covered))
    world.read(606, [(0, 0, 5), (0, 1, None), (0, 2, None), (0, 4, None)], frame=255 - world.frame)
    run = world.finish(615)
    db = world.engine.store.db
    saved_id, = db.execute("SELECT id FROM inventory_reads WHERE run_seed = ?", (run.seed,)).fetchone()
    slot_json, = db.execute("SELECT value FROM settings WHERE key = ?", (f"review_slots:{saved_id}",)).fetchone()
    assert json.loads(slot_json)["divine"] == [[0, 1], [0, 2], [0, 4]]
    evidence = db.execute("SELECT value FROM settings WHERE key = ?", (f"review_return:{saved_id}",)).fetchone()
    assert evidence is not None and json.loads(evidence[0])["divine"] == [3, [[0, 1], [0, 2]]]
    recovered, original = world.review(run)["cells"]
    item = DetectedItem(0, 2, None, "Divine Orb", None, 0.95, None, None, None, pending_item_id="divine")
    expected, = unknown_cells(world.frame, SnapshotResult(items=[item]))
    crop = Path(url2pathname(urlparse(original["image"]).path))
    assert np.array_equal(cv2.imdecode(np.frombuffer(crop.read_bytes(), dtype=np.uint8), cv2.IMREAD_COLOR), expected.crop)
    confirm(world, recovered, 2)
    confirm(world, original, 3)
    world.surfaces(run, 6)


def test_restore_uses_the_original_priced_lot_after_reprice(review_world):
    world = review_world
    world.read(-5, [])
    world.enter(0)
    world.return_to_hideout(300)
    world.quote = 4.0
    world.read(300, [(0, 0, 2)], "volta")
    world.enter(305)
    world.return_to_hideout(605)
    world.read(605, [(0, 0, None)], "volta")
    run = world.finish(610)
    before = world.saved_runs()
    cell, = world.review(run)["cells"]
    world.quote = 2.0
    undo = confirm(world, cell, 5)["undo"]
    world.surfaces(run, 14)
    world.quote = 11.0
    world.send(**undo)
    assert world.saved_runs() == before
    world.surfaces(run, 8, "unknown", firm=8)


def test_reentry_after_resolving_a_carried_stack_writes_the_reading_record(review_world):
    world = review_world
    world.read(-5, [(0, 0, 2)])
    world.enter(0)
    world.return_to_hideout(300)
    world.read(300, [(0, 1, None)], "volta")
    run = world.engine.tracker.current
    key = _key(run)
    cell, = world.review(run)["cells"]
    confirm(world, cell, 2)
    world.enter(305)
    world.return_to_hideout(605)
    world.read(605, [(0, 1, None)], "volta")
    run = world.finish(615)
    assert run.entries == 2
    assert len(world.engine.reading_records.for_map(key["started_at"], key["seed"])) == 2
    for cell in world.review(run)["cells"]:
        if cell["status"] == "pending":
            confirm(world, cell, 2)
    world.surfaces(run, 0)


def test_restart_preserves_the_partial_review(review_world):
    world = review_world
    run = world.play([(0, 0, 2)], [(0, 1, None), (0, 2, None)])
    one, other = world.review(run)["cells"]
    confirm(world, one, 3)
    session = world.engine.session_id
    world.engine.store.close()
    world.open()
    world.activate(session)
    world.surfaces(run, 0, "unknown")
    confirm(world, other, 2)
    world.surfaces(run, 3)


def test_supplemental_labels_do_not_make_an_estimated_grid_firm(review_world):
    world = review_world
    run = world.play([(0, 0, 2)], [(0, 1, None), (0, 2, None)], frame=world.frame[:GH - 20, :])
    for cell in world.review(run)["cells"]:
        confirm(world, cell, 4)
    row = world.surfaces(run, 6, "approx", firm=0)
    assert {reason["code"] for reason in row["confidence"]["reasons"]} == {"estimated_counts"}


def test_manual_base_keeps_the_estimate_from_a_reconstructed_return(review_world, monkeypatch):
    world = review_world
    occupied = frozenset({(0, 0), (0, 1)})
    monkeypatch.setattr("truediv.return_view.cell_art", lambda _: occupied)
    monkeypatch.setattr("truediv.return_view.flat_cells", lambda _: frozenset())
    monkeypatch.setattr("truediv.return_view.empty_cells", lambda *_: frozenset(
        (r, c) for r in range(5) for c in range(12) if (r, c) not in occupied))
    world.read(-5, [(0, 0, 2)])
    go(world.engine.tracker, "G_Endgame_Town", 1, -3, -3)
    world.enter(0)
    world.return_to_hideout(600)
    world.read(600, [(0, 0, 3), (0, 1, None)], "volta", Assessment(Quality.PARTIAL), frame=world.frame[:GH - 20])
    world.read(606, [(0, 0, 9), (0, 1, None)])
    run = world.finish(610)
    assert run.missing_segments == 1
    candidate, = world.review(run)["entries"][0]["candidates"]
    world.send(cmd="run_base_set", **_key(run), entry=1, read_id=candidate["read_id"])
    cell, = world.review(run)["cells"]
    confirm(world, cell, 2)
    row = world.surfaces(run, 3, "approx", firm=0)
    assert {reason["code"] for reason in row["confidence"]["reasons"]} == {"estimated_counts"}


def test_a_count_on_one_base_read_does_not_label_another_base(review_world):
    world = review_world
    alternate = world.engine.quality.add_read(T0 - timedelta(seconds=15), "passiva", world.engine.session_id, {},
                                               quantities={"divine": "Divine Orb"}, slots={"divine": [(0, 0)]})
    run = world.play([(0, 0, None)], [(0, 0, None)])
    back, base = world.review(run)["cells"]
    assert (back["stack_side"], base["stack_side"]) == ("return", "base")
    confirm(world, base, 7)
    confirm(world, back, 9)
    world.surfaces(run, 2)
    world.send(cmd="run_base_set", **_key(run), entry=1, read_id=alternate)
    world.surfaces(run, 0, "unknown")
    new_base, = [cell for cell in world.review(run)["cells"] if cell["stack_side"] == "base"]
    assert new_base["id"] != base["id"] and new_base["status"] == "pending"
    confirm(world, new_base, 10)
    world.surfaces(run, 0)
    world.send(cmd="run_base_reset", **_key(run), entry=1)
    assert world.review(run)["cells"][1]["id"] == base["id"]
    world.surfaces(run, 2)


def test_session_deletion_marks_and_removes_both_stack_evidence_records(review_world):
    world = review_world
    world.play([], [(0, 1, None), (0, 2, None)])
    engine = world.engine
    db, session = engine.store.db, engine.session_id
    before = retention.session_targets(db, session, engine.crops, engine.out)
    assert before.counts["review_returns"] == before.counts["review_stacks"] == 1
    assert before.counts["crops"] == 2
    db.execute("UPDATE settings SET value = json_set(value, '$.divine[0]', 1) WHERE key GLOB 'review_return:*'")
    db.commit()
    after = retention.session_targets(db, session, engine.crops, engine.out)
    assert after.mark != before.mark
    assert retention.forget_session(db, session, engine.crops, engine.out, mark=after.mark) is not None
    assert db.execute("SELECT key FROM settings WHERE key GLOB 'review_return:*' OR key GLOB 'review_stack:*'").fetchall() == []
