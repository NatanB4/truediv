"""Stack review requires each count before crediting the entry's gain."""

from datetime import timedelta
import sqlite3

import numpy as np
import pytest

from history_world import World, csv_rows
from test_engine_resilience import _engine
from test_late_read import GH, GW
from test_quality import _key
from test_runs import HIDEOUT, T0, go
from truediv import pending_evidence
from truediv.contracts import DetectedItem, SnapshotResult
from truediv.quotes import stamped
from truediv.read_quality import Assessment, Quality
from truediv.quality_store import QualityStore
from truediv.store import RunStore


@pytest.fixture
def play(tmp_path, monkeypatch):
    engine = _engine(tmp_path)
    engine.tracker.league = lambda: ("Test League", True)
    engine.community.pricing.reprice = lambda items: {
        key: stamped(stack.quantity, 1.0, "manual") for key, stack in items.items()
    }
    frame = np.random.default_rng(42).integers(0, 255, (GH, GW, 3), dtype=np.uint8)

    def run(before, after, *, alternate=None, lose_base=False, reentry=None):
        def read(offset, stacks):
            monkeypatch.setattr("truediv.engine_snapshot.datetime", type(
                "Clock", (), {"now": staticmethod(lambda: T0 + timedelta(seconds=offset))}))
            items = [DetectedItem(0, col, "divine" if qty is not None else None, "Divine Orb", qty,
                                  0.95, 1.0 if qty is not None else None, None, None,
                                  pending_item_id="divine" if qty is None else None)
                     for col, qty in stacks]
            engine._snapshot(SnapshotResult(items=items), "passiva" if offset < 0 else "volta",
                             {}, 1.0, frame, Assessment(Quality.COMPLETE))

        if alternate is not None:
            read(-15, before)
            read(-10, alternate)
        read(-5, before)
        if lose_base:
            go(engine.tracker, "G_Endgame_Town", 1, -3, -3)
        go(engine.tracker, "MapPit", 7, 0, 0)
        go(engine.tracker, *HIDEOUT, 180, 180)
        read(180, [(4, 1), *after])
        if reentry is not None:
            go(engine.tracker, "G_Endgame_Town", 1, 185, 185)
            go(engine.tracker, "MapPit", 7, 190, 190)
            go(engine.tracker, *HIDEOUT, 360, 360)
            if reentry == "failed":
                engine._set_capture("failed", T0 + timedelta(seconds=360), reason="no_focus")
            else:
                read(360, [(4, 1), *reentry])
        next_map = 370 if reentry is not None else 190
        go(engine.tracker, "MapPit", 8, next_map, next_map)
        engine._persist()
        return World(engine), engine.tracker.runs[0]

    try:
        yield run
    finally:
        engine.store.close()


def confirm(world, cell, quantity):
    return world.send(cmd="cell_label", id=cell["id"], item_id="divine", quantity=quantity)


def shown(world, run, session):
    history = world.history(session)
    row = next(row for row in history["runs"] if row["seed"] == run.seed)
    receipt = world.send(cmd="session_receipt", session=session)
    csv = csv_rows(world.send(cmd="session_csv", session=session))
    return row, history["totals"], receipt, csv[0]


@pytest.mark.parametrize(("before", "after", "gain"), [
    ([(0, 3)], [(1, None), (2, None)], 3),
    ([(1, None), (2, None)], [(2, None)], None),
    ([(1, None)], [(2, None)], 2),
])
@pytest.mark.parametrize("historical", [False, True])
def test_second_pending_cell_keeps_the_map_out_of_rates(play, before, after, gain, historical):
    world, run = play(before, after)
    session = world.engine.session_id
    if historical:
        world.engine._continue(world.engine.sessions.create("Next session", T0 + timedelta(seconds=200)))
    def check():
        return world.send(cmd="run_check", **_key(run))["cells"]

    original, = [row for row in check() if not row.get("confidence_only")]
    confirm(world, original, 3)
    row, totals, receipt, csv = shown(world, run, session)
    assert row["confidence"]["level"] == "unknown"
    assert totals["coverage"]["counted"] == receipt["coverage"]["counted"] == 0
    assert csv["Conta no Div/h"] == "não" and csv["Loot (div)"] == "0,000"
    extras = [cell for cell in check() if cell["status"] == "pending"]
    assert len(extras) == (2 if gain is None else 1)
    extra = extras[0]
    assert extra["image"] != original["image"]
    confirm(world, extra, 2)
    row, totals, receipt, csv = shown(world, run, session)
    assert row["confidence"]["level"] == ("firm" if gain is not None else "unknown")
    assert row["loot_divine"] == totals["gross_divine"] == receipt["loot_divine"] == (gain or 0)
    assert totals["coverage"]["counted"] == receipt["coverage"]["counted"] == int(gain is not None)
    assert csv["Conta no Div/h"] == ("sim" if gain is not None else "não") and csv["Loot (div)"] == f"{gain or 0},000"
    world.send(cmd="cell_restore", id=extra["id"])
    restored, totals, receipt, _csv = shown(world, run, session)
    assert restored["confidence"]["level"] == "unknown" and restored["loot_divine"] == 0
    assert totals["coverage"]["counted"] == receipt["coverage"]["counted"] == 0


def test_single_pending_cell_credits_the_gain_from_the_cell_count(play):
    world, run = play([(0, 3)], [(0, None)])
    cell, = world.send(cmd="run_check", **_key(run))["cells"]
    confirm(world, cell, 3)
    row, totals, receipt, _csv = shown(world, run, world.engine.session_id)
    assert row["confidence"]["level"] == "firm"
    assert row["loot_divine"] == totals["gross_divine"] == receipt["loot_divine"] == 1


@pytest.mark.parametrize(("language", "reason"), [
    ("pt-BR", "sem leitura válida antes do mapa ou na volta"),
    ("en", "no valid inventory capture before the map or on return"),
    ("ja", "マップ入場前または帰還時の有効なインベントリ読み取りなし"),
])
def test_reset_with_a_lost_base_reopens_its_notice_even_with_counted_loot(play, language, reason):
    world, run = play([(0, 3)], [(1, 5)], alternate=[(1, None), (2, None)], lose_base=True)
    engine, key = world.engine, _key(run)
    session = engine.session_id

    def check():
        return world.send(cmd="run_check", **key)

    def lost_notices():
        return [item for item in engine._notices_state()["items"] if item["reason"] == "no_base"]

    def exported():
        return csv_rows(world.send(cmd="session_csv", session=session, language=language))[0]

    assert run.loot_divine == 0 and run.missing_segments == 1
    notice, = lost_notices()
    assert notice["phase"] == "base" and notice["action"] == "base" and notice["run"]["seed"] == run.seed
    original = exported()
    assert original["Loot (div)"] == "0,000"
    alternate = next(candidate for candidate in check()["entries"][0]["candidates"] if candidate["value_divine"] == 0)
    world.send(cmd="run_base_set", **key, entry=1, read_id=alternate["read_id"])
    assert lost_notices() == []
    for cell, quantity in zip(check()["cells"], (3, 2), strict=True):
        confirm(world, cell, quantity)
    world.send(cmd="run_base_reset", **key, entry=1)

    assert run.loot_divine == 0 and run.missing_segments == 1
    row, totals, receipt, _ = shown(world, run, session)
    assert row["loot_divine"] == totals["gross_divine"] == receipt["profit_divine"] == 0
    assert lost_notices() == [notice]
    restored = exported()
    assert original["Motivos"] == restored["Motivos"] == reason
    assert restored["Loot (div)"] == restored["Lucro (div)"] == "0,000"
    assert restored["Conta no Div/h"] == "não"


@pytest.mark.parametrize(("reentry", "phase", "reason"), [
    ([(1, 7)], "base", "no_base"),
    ("failed", "failed", "no_focus"),
])
def test_missing_second_entry_notice_survives_loot_from_the_first(play, reentry, phase, reason):
    world, run = play([(0, 3)], [(1, 4)], reentry=reentry)
    assert run.entries == 2 and run.loot_divine == 2 and run.missing_segments == 1
    notice, = world.engine._notices_state()["items"]
    assert (notice["phase"], notice["reason"], notice["action"], notice["run"]["seed"]) == (phase, reason, "base", run.seed)


def test_manual_base_keeps_each_pending_stack_without_the_recent_grid(play):
    world, run = play([(0, 3)], [(1, 5)], alternate=[(1, None), (2, None)])
    engine = world.engine
    session = engine.session_id
    key = _key(run)
    check = world.send(cmd="run_check", **key)
    alternate = next(candidate for candidate in check["entries"][0]["candidates"] if candidate["value_divine"] == 0)
    # Drop the recent-grid cache so the selected passive baseline must use its saved evidence.
    engine.recent_unknowns._reads.clear()
    world.send(cmd="run_base_set", **key, entry=1, read_id=alternate["read_id"])
    original, = [row for row in world.send(cmd="run_check", **key)["cells"] if not row.get("confidence_only")]
    confirm(world, original, 3)
    row, totals, _, _ = shown(world, run, session)
    assert row["unknown_pending"] == 1
    assert totals["coverage"]["left_out"] == 1
    reopened = RunStore(engine.store.path)
    try:
        assert reopened.db.execute("PRAGMA user_version").fetchone() == (19,)
        assert reopened.db.execute("SELECT COUNT(*) FROM unknown_cells").fetchone() == (1,)
        assert QualityStore(reopened.db).counts()[(key["started_at"], key["seed"])]["pending"] == 1
    finally:
        reopened.close()
    extra, = [row for row in world.send(cmd="run_check", **key)["cells"] if row.get("confidence_only")]
    confirm(world, extra, 2)
    row, totals, receipt, _ = shown(world, run, session)
    assert row["unknown_pending"] == 0 and row["loot_divine"] == receipt["loot_divine"] == 1
    assert totals["coverage"]["counted"] == 1
    world.send(cmd="run_base_reset", **key, entry=1)
    assert shown(world, run, session)[0]["loot_divine"] == 3


def test_reset_retires_only_manual_cells_on_an_automatic_review(play):
    world, run = play([(0, 3)], [(0, None), (2, None)], alternate=[(0, None), (1, None), (2, None)])
    key = _key(run)
    check = world.send(cmd="run_check", **key)
    automatic = {cell["id"] for cell in check["cells"]}
    assert len(automatic) == 2
    alternate = next(candidate for candidate in check["entries"][0]["candidates"] if candidate["value_divine"] == 0)
    world.send(cmd="run_base_set", **key, entry=1, read_id=alternate["read_id"])
    manual = {cell["id"] for cell in world.send(cmd="run_check", **key)["cells"] if cell["id"] not in automatic}
    assert len(manual) == 3
    world.send(cmd="run_base_reset", **key, entry=1)
    assert {cell["id"] for cell in world.send(cmd="run_check", **key)["cells"]} == automatic
    assert all(world.engine.quality.cell(cell_id) is None for cell_id in manual)
    world.send(cmd="run_base_set", **key, entry=1, read_id=alternate["read_id"])
    assert all(world.engine.quality.cell(cell_id)["status"] == "pending" for cell_id in manual)


def test_reset_keeps_legacy_reviews_without_an_explicit_origin(play):
    world, run = play([(0, 3)], [(1, 5)], alternate=[(1, None), (2, None)])
    engine, key = world.engine, _key(run)
    check = world.send(cmd="run_check", **key)
    alternate = next(candidate for candidate in check["entries"][0]["candidates"] if candidate["value_divine"] == 0)
    world.send(cmd="run_base_set", **key, entry=1, read_id=alternate["read_id"])
    cells = world.send(cmd="run_check", **key)["cells"]
    parent, = [cell["id"] for cell in cells if cell["id"] > 0]
    db = engine.store.db
    # Older evidence omitted the parent marker, the extra's origin field and the stack-side record.
    assert db.execute("DELETE FROM settings WHERE key = ?", (f"{pending_evidence.MANUAL}{parent}",)).rowcount == 1
    db.execute("DELETE FROM settings WHERE key = ?", (f"{pending_evidence.STACK}{parent}",))
    db.execute("UPDATE settings SET value = json_remove(value, '$[0][5]') WHERE key = ?",
               (f"{pending_evidence.CELLS}{parent}",))
    db.commit()
    world.send(cmd="run_base_reset", **key, entry=1)
    assert {cell["id"]: cell["status"] for cell in world.send(cmd="run_check", **key)["cells"]} == {
        cell["id"]: "pending" for cell in cells
    }
    row, totals, _, _ = shown(world, run, engine.session_id)
    assert row["unknown_pending"] == 2 and totals["coverage"]["counted"] == 0


def test_failed_reset_keeps_the_manual_reviews_and_loot(play):
    world, run = play([(0, 3)], [(1, 5)], alternate=[(1, None), (2, None)])
    engine, key = world.engine, _key(run)
    check = world.send(cmd="run_check", **key)
    alternate = next(candidate for candidate in check["entries"][0]["candidates"] if candidate["value_divine"] == 0)
    world.send(cmd="run_base_set", **key, entry=1, read_id=alternate["read_id"])
    previous = world.send(cmd="run_check", **key)
    assert len(previous["cells"]) == 2
    engine.store.db.execute("""CREATE TEMP TRIGGER fail_reset BEFORE UPDATE OF loot_json ON runs
        BEGIN SELECT RAISE(ABORT, 'reset rolled back'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="reset rolled back"):
        engine._q_run_base_reset({**key, "entry": 1})
    restored = world.send(cmd="run_check", **key)
    assert restored["cells"] == previous["cells"]
    assert restored["entries"][0]["manual"] and run.loot_divine == 0
