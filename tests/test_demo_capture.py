"""O demo passa por todas as fases do estado da captura (base, lendo, resultado, falha, pendente)."""

from truediv.demo_capture import capture_at

KEYS = {"phase", "at", "items", "gained", "uncertain", "base_at", "reason", "return_pending"}


def test_demo_cycle_shows_every_phase_with_the_engine_fields():
    seen = [capture_at(second) for second in range(0, 120)]
    assert {c["phase"] for c in seen} == {"base", "reading", "done", "failed", "pending"}
    assert all(set(c) == KEYS for c in seen)
    assert {c["reason"] for c in seen if c["phase"] == "failed"} == {"no_focus", "grid_timeout", "left_hideout"}
    assert {c["reason"] for c in seen if c["phase"] == "pending"} == {None, "blank_cells", "unread_items", "no_base", "mouse_over_items"}
    assert {c["gained"] for c in seen if c["phase"] == "done"} == {0, 4}
    assert any(c["phase"] == "pending" and c["return_pending"] is False for c in seen), "base suja sem volta pendente"


def test_failure_is_followed_by_a_clean_base_read():
    phases = [capture_at(second)["phase"] for second in range(0, 120)]
    reasons = [capture_at(second)["reason"] for second in range(0, 120)]
    last_fail = max(i for i, r in enumerate(reasons) if r == "left_hideout")
    assert phases[last_fail + 1] == "base"


def test_base_with_previous_return_lost_and_clean_pending_flags():
    seen = [capture_at(second) for second in range(0, 120)]
    assert {c["reason"] for c in seen if c["phase"] == "base"} == {None, "no_base", "return_mismatch"}
    assert all(c["return_pending"] is False for c in seen if c["phase"] == "pending" and c["reason"] == "no_base")
