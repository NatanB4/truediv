"""The parity gate rejects altered live arithmetic across the five surfaces."""

import json
from pathlib import Path

from tools.hotfix_live import automatic_figures, compare_surfaces, live_result, mixed_quote_case, pending_reset_case
from truediv.runs import Run


def test_manual_only_reviews_reset_to_the_412314d_automatic_session(tmp_path):
    fixture = Path(__file__).parent / "fixtures" / "hotfix_automatic_412314d.json"
    expected = json.loads(fixture.read_text(encoding="utf-8"))
    selection = tmp_path / "manual"
    selection.mkdir()
    before = live_result(selection, pending_reset_case(("manual",)), lambda history, _state: history["totals"])
    assert before["map loot"]["confidence"]["reasons"] == [{"code": "unknown_cells", "count": 2}]
    restored = live_result(tmp_path, pending_reset_case(), lambda history, _state: history["totals"])
    assert automatic_figures(restored) == expected


def test_mixed_quote_undo_matches_412314d(tmp_path):
    # 412314d: loot is 4 before Undo. The legacy fallback removes the latest
    # 0.8-Div lot instead of the 2-Div label; the remaining value is 3.2.
    result = live_result(tmp_path, mixed_quote_case(), lambda history, _state: history["totals"])
    assert result["map loot"]["tracker"] == 3.2


def test_live_gate_rejects_three_divines_changed_to_zero(tmp_path, monkeypatch):
    case = {"divine": [1, 1.0]}, {"divine": [4, 1.0]}, {}, "auto"
    first, second = tmp_path / "expected", tmp_path / "changed"
    first.mkdir()
    second.mkdir()

    def dashboard(history, _state):
        return history["totals"]

    expected = live_result(first, case, dashboard)
    assert expected["map loot"]["tracker"] == 3
    monkeypatch.setattr(Run, "add_loot", lambda _run, _loot: None)
    changed = live_result(second, case, dashboard)
    assert changed["map loot"]["tracker"] == 0
    assert set(compare_surfaces(expected, changed)) == set(expected)

    case = {"divine": [1, 1.0]}, {"divine": [4, 1.0]}, {"divine": [2, 1.0]}, "manual"
    manual, wrong_manual = tmp_path / "manual", tmp_path / "wrong-manual"
    manual.mkdir()
    wrong_manual.mkdir()
    monkeypatch.undo()
    expected = live_result(manual, case, dashboard)
    assert expected["map loot"]["tracker"] == 2
    monkeypatch.setattr("truediv.base_choice.swap_entry_loot", lambda *_parts: {})
    changed = live_result(wrong_manual, case, dashboard)
    assert changed["map loot"]["tracker"] == 0
    assert set(compare_surfaces(expected, changed)) == set(expected)
