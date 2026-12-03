"""Células livres do inventário (F7): base do aviso de inventário quase cheio do Breu."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from truediv.contracts import SnapshotResult
from truediv.inventory_space import covered, free_cells
from truediv.payloads import free_cells_state
from truediv.runs import RunTracker
from tests.test_engine_reset import FakeEngine


def piece(row, col, width=1, height=1):
    return SimpleNamespace(row=row, col=col, width=width, height=height)


def test_small_items_and_a_2x3_item_leave_the_right_free_cells():
    grid = [piece(0, 0), piece(0, 1), piece(4, 11), piece(1, 3, width=2, height=3)]
    assert covered(grid) == 3 + 6
    assert free_cells(SnapshotResult(occupied_cells=covered(grid))) == 51


def test_overlap_and_pieces_past_the_edge_count_once():
    assert covered([piece(0, 0, 2, 2), piece(1, 1, 2, 2), piece(4, 11, 3, 3)]) == 7 + 1


def test_coin_reader_without_segmentation_uses_its_empty_cells():
    assert free_cells(SnapshotResult(empty_cells=17)) == 17


def test_state_fields_start_empty_and_reset_with_a_new_session(tmp_path):
    tracker = RunTracker()
    assert free_cells_state(tracker) == (None, None)
    at = datetime(2026, 11, 26, 9, 0, tzinfo=timezone(timedelta(hours=-3)))
    tracker.free_cells, tracker.free_cells_at = 4, at
    assert free_cells_state(tracker) == (4, "2026-11-26T12:00:00+00:00")
    engine = FakeEngine(tmp_path, tracker)
    engine.send(cmd="session_new")
    assert free_cells_state(engine.tracker) == (None, None)
