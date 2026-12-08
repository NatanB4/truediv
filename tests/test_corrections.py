"""Manual correction (L6): the selected baseline stays within the session and every correction is atomic and idempotent.

- The baseline selector offers only reads from the map's session, starting from the previous read return.
- Labeling, undoing a label, and changing the baseline save the run and evidence in the same transaction. If
  the process dies partway through (or the write fails), no "profit edited with evidence still to update"
  remains, and applying it again does not add anything twice.
"""

from datetime import timedelta
import json
import sqlite3

import pytest

from truediv.quality_store import CellStatus
from truediv.runs import RunTracker, Stack
from tests.test_quality import FRAG, HIDEOUT, T0, FakeEngine, _frame, _key

EX = 0.002


def ex(quantity):
    return {"exalted": Stack(quantity, EX)}


def run_row(engine, key):
    row = engine.store.db.execute("SELECT loot_json, missing_segments FROM runs WHERE started_at = ? AND seed = ?",
                                  (key["started_at"], key["seed"])).fetchone()
    return json.loads(row[0]), row[1]


# Scope of possible baselines
def test_base_candidates_never_come_from_another_session(tmp_path):
    engine = FakeEngine(tmp_path)
    engine.session_id = 1
    other = engine.read(ex(10), at=T0 - timedelta(hours=1))  # read from the previous session
    engine.session_id, engine.tracker = 2, RunTracker()  # new session: start from scratch
    engine.go("MapIceCave", 7, T0)  # entered without reading the inventory in the new session
    engine.go(HIDEOUT, 1, T0 + timedelta(minutes=5))
    engine.read(ex(16), at=T0 + timedelta(minutes=5))
    run = engine.tracker.runs[-1]
    assert run.missing_segments == 1 and run.loot == {}
    entry = engine.send("run_check", **_key(run))["entries"][0]
    assert entry["candidates"] == [], "a grade de outra sessão não é base desta"
    engine.send("run_base_set", **_key(run), entry=1, read_id=other)
    assert engine.emitted[-1] == {
        "type": "error",
        "code": "engine.quality.choose_previous_read", "params": {},
        "message": "Escolha uma das leituras de antes deste mapa."
    }
    assert run.loot == {} and run.missing_segments == 1 and run_row(engine, _key(run)) == ({}, 1)


def test_base_candidates_stop_at_the_previous_return_read(tmp_path):
    engine = FakeEngine(tmp_path)
    before_first = engine.read(ex(10), at=T0 - timedelta(minutes=2))
    engine.go("MapIceCave", 7, T0)
    engine.go(HIDEOUT, 1, T0 + timedelta(minutes=5))
    first_return = engine.read(ex(13), at=T0 + timedelta(minutes=5))  # +3 in map 1
    stash = engine.read(ex(20), at=T0 + timedelta(minutes=6))  # took 7 from the stash
    engine.tracker.inventory_changed()  # changed the inventory again and passive capture did not read it: map 2 starts without a baseline
    engine.go("MapPit", 9, T0 + timedelta(minutes=7))
    engine.go(HIDEOUT, 1, T0 + timedelta(minutes=12))
    engine.read(ex(22), at=T0 + timedelta(minutes=12))
    second = engine.tracker.runs[-1]
    assert second.missing_segments == 1
    offered = [c["read_id"] for c in engine.send("run_check", **_key(second))["entries"][0]["candidates"]]
    assert offered == [stash, first_return], "a leitura de antes do mapa 1 poria o loot dele (e o do baú) no mapa 2"
    engine.send("run_base_set", **_key(second), entry=1, read_id=before_first)
    assert engine.emitted[-1]["type"] == "error" and second.loot == {}


def test_base_candidates_stop_at_the_previous_map_when_its_return_was_never_read(tmp_path):
    engine = FakeEngine(tmp_path)
    before_first = engine.read(ex(10), at=T0 - timedelta(minutes=2))
    engine.go("MapIceCave", 7, T0)  # map 1: 3 exalted stay in the inventory
    engine.go(HIDEOUT, 1, T0 + timedelta(minutes=5))  # its return is never read
    engine.go("MapPit", 9, T0 + timedelta(minutes=7))  # map 2 starts without a baseline
    engine.go(HIDEOUT, 1, T0 + timedelta(minutes=12))
    engine.read(ex(16), at=T0 + timedelta(minutes=12))
    first, second = engine.tracker.runs
    assert (first.missing_segments, second.missing_segments, second.loot) == (1, 1, {})
    entry = engine.send("run_check", **_key(second))["entries"][0]
    assert entry["candidates"] == [], "a leitura de antes do mapa 1 poria o loot dele no mapa 2"
    engine.send("run_base_set", **_key(second), entry=1, read_id=before_first)
    assert engine.emitted[-1] == {
        "type": "error",
        "code": "engine.quality.choose_previous_read", "params": {},
        "message": "Escolha uma das leituras de antes deste mapa."
    }
    assert second.loot == {} and run_row(engine, _key(second)) == ({}, 1)


def test_base_candidates_fail_closed_when_the_previous_map_ended_with_an_unread_reentry(tmp_path):
    """The last entry in the previous map went unread and was not its first. Its start is unknown, so no
    reads from before the new map are offered."""
    engine = FakeEngine(tmp_path)
    engine.read(ex(10), at=T0 - timedelta(minutes=2))
    engine.go("MapIceCave", 7, T0)
    engine.go(HIDEOUT, 1, T0 + timedelta(minutes=5))
    first_return = engine.read(ex(13), at=T0 + timedelta(minutes=5))  # entry 1 of map 1 was read
    between = engine.read(ex(13), at=T0 + timedelta(minutes=6))  # another read before re-entering
    engine.go("MapIceCave", 7, T0 + timedelta(minutes=7))  # entry 2 of map 1
    engine.go(HIDEOUT, 1, T0 + timedelta(minutes=10))  # its return is never read
    engine.go("MapPit", 9, T0 + timedelta(minutes=12))
    engine.go(HIDEOUT, 1, T0 + timedelta(minutes=17))
    engine.read(ex(20), at=T0 + timedelta(minutes=17))
    second = engine.tracker.runs[-1]
    assert engine.send("run_check", **_key(second))["entries"][0]["candidates"] == []
    for read_id in (between, first_return):  # both are from before entry 2 of map 1
        engine.send("run_base_set", **_key(second), entry=1, read_id=read_id)
        assert engine.emitted[-1]["type"] == "error" and second.loot == {}


def test_reentry_whose_previous_entry_was_never_read_still_offers_reads_of_the_same_map(tmp_path):
    """Re-entry into the same map: a read after the map started counts loot from both entries in that map
    (without crossing into another), so it is still offered. The read from before the map is excluded."""
    engine = FakeEngine(tmp_path)
    engine.read(ex(10), at=T0 - timedelta(minutes=2))
    engine.go("MapIceCave", 7, T0)
    engine.go(HIDEOUT, 1, T0 + timedelta(minutes=5))
    engine.go("MapIceCave", 7, T0 + timedelta(minutes=7))  # return 1 went unread; entry 2 has no baseline
    engine.go(HIDEOUT, 1, T0 + timedelta(minutes=10))
    engine.read(ex(15), at=T0 + timedelta(minutes=10))
    run = engine.tracker.runs[-1]
    assert (run.entries, run.missing_segments) == (2, 2)
    assert engine.send("run_check", **_key(run))["entries"][0]["candidates"] == []


def test_read_without_a_session_offers_no_base(tmp_path):
    engine = FakeEngine(tmp_path)
    engine.session_id = None  # read and map with no session: no scope, so no baseline is offered
    earlier = engine.read(ex(10), at=T0 - timedelta(hours=1))
    engine.tracker.inventory_changed()
    engine.go("MapIceCave", 7, T0)
    engine.go(HIDEOUT, 1, T0 + timedelta(minutes=5))
    engine.read(ex(16), at=T0 + timedelta(minutes=5))
    run = engine.tracker.runs[-1]
    assert run.missing_segments == 1
    assert engine.send("run_check", **_key(run))["entries"][0]["candidates"] == []
    engine.send("run_base_set", **_key(run), entry=1, read_id=earlier)
    assert engine.emitted[-1]["type"] == "error" and run.loot == {}
    assert engine.quality.last_read_at(None, T0 - timedelta(days=1)) is None


# Atomic write: what another connection sees during correction is what would remain after a crash.
def _watch(engine, tmp_path):
    """On each UPDATE to the run, cell, or read, record the saved state seen by another connection."""
    seen = []

    def probe():
        other = sqlite3.connect(tmp_path / "truediv.db")
        try:
            loot = json.loads(other.execute("SELECT loot_json FROM runs").fetchone()[0])
            cell = other.execute("SELECT status FROM unknown_cells").fetchone()
            manual = other.execute("SELECT manual_read_id FROM inventory_reads WHERE run_started_at IS NOT NULL").fetchone()
            seen.append((loot, cell[0] if cell else None, manual[0] if manual else None))
        finally:
            other.close()
        return 0

    db = engine.store.db
    db.create_function("probe", 0, probe)
    for table in ("runs", "unknown_cells", "inventory_reads"):
        db.execute(f"CREATE TEMP TRIGGER watch_{table} AFTER UPDATE ON {table} BEGIN SELECT probe(); END")
    return seen


def _fail_writes(engine, table):
    engine.store.db.execute(
        f"CREATE TEMP TRIGGER fail_{table} BEFORE UPDATE ON {table} BEGIN SELECT RAISE(ABORT, 'disco cheio'); END")


def _allow_writes(engine, table):
    engine.store.db.execute(f"DROP TRIGGER fail_{table}")


def _map_with_unknown_cell(engine):
    """A map with an item unread on return. Return (run, cell ID)."""
    engine.read({}, _frame({}), [])
    engine.go("MapIceCave", 7, T0 + timedelta(minutes=1))
    engine.go(HIDEOUT, 1, T0 + timedelta(minutes=5))
    engine.read({}, _frame({(1, 3): 9}), [(1, 3)], at=T0 + timedelta(minutes=5))
    run = engine.tracker.runs[-1]
    return run, engine.send("run_check", **_key(run))["cells"][0]["id"]


@pytest.mark.parametrize("in_tracker", [True, False], ids=["mapa da sessão", "mapa só no banco"])
def test_label_and_its_evidence_are_never_half_written(tmp_path, in_tracker):
    engine = FakeEngine(tmp_path)
    run, cell = _map_with_unknown_cell(engine)
    key = _key(run)
    if not in_tracker:
        engine.tracker = RunTracker()
    seen = _watch(engine, tmp_path)
    engine.send("cell_label", id=cell, item_id=FRAG, quantity=2)
    engine.send("cell_restore", id=cell)
    assert seen, "as gravações passaram pelo gatilho"
    for loot, status, _ in seen:
        assert (FRAG in loot) == (status == CellStatus.LABELED), f"estado pela metade no banco: {loot} com célula {status}"
    assert run_row(engine, key) == ({}, 0) and engine.quality.cell(cell)["status"] == CellStatus.PENDING


@pytest.mark.parametrize("table", ["unknown_cells", "runs"])
@pytest.mark.parametrize("in_tracker", [True, False], ids=["mapa da sessão", "mapa só no banco"])
def test_label_interrupted_by_a_write_error_changes_nothing_and_applies_once_later(tmp_path, table, in_tracker):
    engine = FakeEngine(tmp_path)
    run, cell = _map_with_unknown_cell(engine)
    key = _key(run)
    if not in_tracker:
        engine.tracker = RunTracker()
    _fail_writes(engine, table)
    engine.send("cell_label", id=cell, item_id=FRAG, quantity=2)
    assert engine.emitted[-1] == {
        "type": "error",
        "code": "engine.quality.save_failed", "params": {},
        "message": "Não foi possível salvar a conferência. Tente de novo."
    }
    assert run_row(engine, key) == ({}, 0) and engine.quality.cell(cell)["status"] == CellStatus.PENDING
    assert run.loot == {}, "a run na memória também não mudou"
    _allow_writes(engine, table)
    engine.send("cell_label", id=cell, item_id=FRAG, quantity=2)  # the player tries again
    assert run_row(engine, key) == ({FRAG: [2, 0.8]}, 0), "o item entra uma vez só"
    assert engine.quality.cell(cell)["status"] == CellStatus.LABELED
    if in_tracker:
        assert run.loot == {FRAG: Stack(2, 0.8)}


def test_undo_of_a_label_interrupted_by_a_write_error_keeps_both_and_undoes_once(tmp_path):
    engine = FakeEngine(tmp_path)
    run, cell = _map_with_unknown_cell(engine)
    engine.send("cell_label", id=cell, item_id=FRAG, quantity=2)
    _fail_writes(engine, "unknown_cells")
    engine.send("cell_restore", id=cell)
    assert engine.emitted[-1]["type"] == "error"
    assert run.loot == {FRAG: Stack(2, 0.8)} and engine.quality.cell(cell)["status"] == CellStatus.LABELED
    _allow_writes(engine, "unknown_cells")
    engine.send("cell_restore", id=cell)
    engine.send("cell_restore", id=cell)  # repeating undo removes nothing extra
    assert run.loot == {} and run_row(engine, _key(run)) == ({}, 0)


def _map_without_base(engine):
    """Map with no baseline and a read saved earlier in the same session. Return (run, read ID)."""
    earlier = engine.quality.add_read(T0 - timedelta(hours=1), "passiva", engine.session_id, ex(10))
    engine.go("MapIceCave", 7, T0)
    engine.go(HIDEOUT, 1, T0 + timedelta(minutes=5))
    engine.read(ex(16), at=T0 + timedelta(minutes=5))
    return engine.tracker.runs[-1], earlier


def test_candidate_without_a_quote_has_an_unknown_inventory_value(tmp_path):
    engine = FakeEngine(tmp_path)
    unpriced = engine.quality.add_read(T0 - timedelta(hours=2), "passiva", engine.session_id,
                                       {"exalted": Stack(2, 0.0)})
    empty = engine.quality.add_read(T0 - timedelta(hours=3), "passiva", engine.session_id, {})
    run, priced = _map_without_base(engine)
    [entry] = engine.send("run_check", **_key(run))["entries"]
    assert {row["read_id"]: row["value_divine"] for row in entry["candidates"]} == {
        unpriced: None, empty: 0.0, priced: 10 * EX,
    }


def test_baseline_reset_identifies_the_exact_undo_to_clear(tmp_path):
    engine = FakeEngine(tmp_path)
    run, earlier = _map_without_base(engine)
    key = _key(run)
    chosen = engine.send("run_base_set", **key, entry=1, read_id=earlier)
    reset = engine.send("run_base_reset", **key, entry=1)
    assert reset.get("base_reset") == {field: chosen["undo"][field] for field in ("started_at", "seed", "entry")}


@pytest.mark.parametrize("in_tracker", [True, False], ids=["mapa da sessão", "mapa só no banco"])
def test_base_choice_and_its_evidence_are_never_half_written(tmp_path, in_tracker):
    engine = FakeEngine(tmp_path)
    run, earlier = _map_without_base(engine)
    key = _key(run)
    if not in_tracker:
        engine.tracker = RunTracker()
    seen = _watch(engine, tmp_path)
    engine.send("run_base_set", **key, entry=1, read_id=earlier)
    assert run_row(engine, key) == ({"exalted": [6, EX]}, 0)
    engine.send("run_base_reset", **key, entry=1)
    assert seen
    for loot, _, manual in seen:
        assert bool(loot) == (manual is not None), f"estado pela metade no banco: loot {loot} com base manual {manual}"
    assert run_row(engine, key) == ({}, 1)


@pytest.mark.parametrize("table", ["inventory_reads", "runs"])
def test_base_choice_interrupted_by_a_write_error_changes_nothing_and_applies_once_later(tmp_path, table):
    engine = FakeEngine(tmp_path)
    run, earlier = _map_without_base(engine)
    key = _key(run)
    _fail_writes(engine, table)
    engine.send("run_base_set", **key, entry=1, read_id=earlier)
    assert engine.emitted[-1]["type"] == "error"
    assert run.loot == {} and run.missing_segments == 1 and run_row(engine, key) == ({}, 1)
    assert engine.quality.entries((key["started_at"], key["seed"]))[0].manual_read_id is None
    _allow_writes(engine, table)
    engine.send("run_base_set", **key, entry=1, read_id=earlier)
    engine.send("run_base_set", **key, entry=1, read_id=earlier)  # choosing the same baseline again does not add anything again
    assert run.loot == ex(6) and run.missing_segments == 0 and run_row(engine, key) == ({"exalted": [6, EX]}, 0)


def test_correction_already_applied_in_the_database_is_refused_without_touching_the_run(tmp_path):
    """Guard in the database itself: the evidence changes only from the expected state."""
    from truediv.quality_store import StaleCorrection

    engine = FakeEngine(tmp_path)
    run, cell = _map_with_unknown_cell(engine)
    writes = []
    engine.quality.label_cell(cell, T0, FRAG, 2, 0.8, lambda: writes.append("run"))
    with pytest.raises(StaleCorrection):
        engine.quality.label_cell(cell, T0, FRAG, 2, 0.8, lambda: writes.append("run"))
    assert writes == ["run"] and not engine.store.db.in_transaction


def test_cell_label_reports_a_stale_correction_from_the_database(tmp_path):
    engine = FakeEngine(tmp_path)
    run, cell = _map_with_unknown_cell(engine)
    engine.store.db.execute(
        "CREATE TEMP TRIGGER skip_label BEFORE UPDATE ON unknown_cells BEGIN SELECT RAISE(IGNORE); END")

    reply = engine.send("cell_label", id=cell, item_id=FRAG, quantity=2)

    assert reply == {
        "type": "error", "code": "engine.quality.correction_stale", "params": {},
        "message": "Essa correção já foi aplicada. Abra o mapa de novo para ver o estado atual.",
    }
    assert run.loot == {}


def test_cell_label_reports_when_its_map_is_gone_at_write_time(tmp_path, monkeypatch):
    engine = FakeEngine(tmp_path)
    run, cell = _map_with_unknown_cell(engine)
    engine.tracker = RunTracker()
    monkeypatch.setattr(engine.quality, "update_run", lambda *args, **kwargs: False)

    reply = engine.send("cell_label", id=cell, item_id=FRAG, quantity=2)

    assert reply == {
        "type": "error", "code": "engine.unique.run_missing", "params": {},
        "message": "Esse mapa não está mais no histórico.",
    }
    assert run_row(engine, _key(run)) == ({}, 0)
    assert engine.quality.cell(cell)["status"] == CellStatus.PENDING


# Real crash: the process dies mid-write, and another process reopens the database.
_KILLED = """
import os, sys
from datetime import timedelta
from pathlib import Path
from truediv.runs import Stack
from tests.test_quality import FRAG, HIDEOUT, T0, FakeEngine, _frame, _key

engine, correction, table = FakeEngine(Path(sys.argv[1])), sys.argv[2], sys.argv[3]
if correction == "label":
    engine.read({}, _frame({}), [])
else:
    earlier = engine.quality.add_read(T0 - timedelta(hours=1), "passiva", engine.session_id, {"exalted": Stack(10, 0.002)})
engine.go("MapIceCave", 7, T0 + timedelta(minutes=1))
engine.go(HIDEOUT, 1, T0 + timedelta(minutes=5))
engine.read({"exalted": Stack(16, 0.002)} if correction == "base" else {}, _frame({(1, 3): 9}), [(1, 3)], at=T0 + timedelta(minutes=5))
key = _key(engine.tracker.runs[-1])
cells = engine.send("run_check", **key)["cells"]
db = engine.store.db
db.create_function("die", 0, lambda: os._exit(9))  # o processo some no instante desta gravação
db.execute(f"CREATE TEMP TRIGGER die AFTER UPDATE ON {table} BEGIN SELECT die(); END")
if correction == "label":
    engine.send("cell_label", id=cells[0]["id"], item_id=FRAG, quantity=2)
else:
    engine.send("run_base_set", **key, entry=1, read_id=earlier)
os._exit(0)
"""


@pytest.mark.parametrize("correction, table", [("label", "unknown_cells"), ("label", "runs"),
                                               ("base", "inventory_reads"), ("base", "runs")])
def test_process_killed_at_either_write_of_a_correction_leaves_nothing_half_written(tmp_path, correction, table):
    import subprocess
    import sys
    from pathlib import Path

    import truediv

    root = Path(truediv.__file__).resolve().parents[1]  # the source tree under test
    killed = subprocess.run([sys.executable, "-c", _KILLED, str(tmp_path), correction, table], cwd=root, timeout=120)
    assert killed.returncode == 9, "o processo morreu na gravação escolhida"
    db = sqlite3.connect(tmp_path / "truediv.db")  # another process reopens the database after the crash
    loot, missing = db.execute("SELECT loot_json, missing_segments FROM runs").fetchone()
    status = db.execute("SELECT status FROM unknown_cells").fetchone()
    manual = db.execute("SELECT manual_read_id FROM inventory_reads WHERE run_started_at IS NOT NULL").fetchone()[0]
    db.close()
    # No partial changes: the correction did not take effect and can be applied again, once.
    assert json.loads(loot) == {} and manual is None and missing == (1 if correction == "base" else 0)
    assert status is None or status[0] == "pending"
