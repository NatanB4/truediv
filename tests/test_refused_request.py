"""A rejected request changes no state: capture protection, retention, the "continuing" warning, selected session and
strategy, and all files stay as they were."""

from datetime import timedelta

import pytest

from test_confirm_delete import CAPTURE_COMMANDS, REFUSED, _ask, _snapshot, _world, refused, with_confirm
from test_delete_shown import ask, confirm, shown
from test_support_data import NOW, capture
from truediv import command_input, retention

INVALID = {name: value for name, value in REFUSED.items() if name != "ausente"}
invalid = pytest.mark.parametrize("value", INVALID.values(), ids=INVALID.keys())
RESUMED = {"id": 1, "name": "x", "last_at": "2026-11-30T10:00:00+00:00"}


def _state(engine):
    return (*_snapshot(engine), engine.session_id, engine.session_resumed, engine.session_prompt, engine._capture_protected(),
            engine._retention_days(), id(engine.tracker), len(engine.tracker.runs))


@pytest.mark.parametrize("retained", ["0", "7"])
@pytest.mark.parametrize("images", [False, True])
@refused
def test_protection_stays_on_without_an_explicit_confirm(tmp_path, confirm, images, retained):
    """Even with no files to delete now, disabling protection lets retention delete later without prompting again."""
    engine, _, _ = _world(tmp_path, images, protect=True)
    engine.store.set_setting(retention.RETENTION_SETTING, retained)
    before = _state(engine)
    (preview,) = ask(engine, "capture_protect_set", **with_confirm({"on": False}, confirm))
    assert _state(engine) == before and len(engine.emitted) == 1
    assert preview["captures"] == (2 if images and retained == "7" else 0)
    assert ask(engine, "capture_protect_set", on=False, confirm=True, mark=preview["mark"]) == []
    assert engine._capture_protected() is False and engine.emitted[-1]["removed"] == preview["captures"]


@pytest.mark.parametrize("mark", [None, "", "0" * 32, True])
def test_protection_without_files_stays_on_without_the_mark_shown(tmp_path, mark):
    engine, _, _ = _world(tmp_path, images=False, protect=True)
    before = _state(engine)
    assert ask(engine, "capture_protect_set", on=False, confirm=True, mark=mark) and _state(engine) == before


@pytest.mark.parametrize("days", [0, 7])
def test_mark_of_an_empty_retention_does_not_turn_the_protection_off(tmp_path, days):
    """The retention preview (0 files) said nothing about protection. With identical saved retention, only the action distinguishes the markers."""
    engine, _, _ = _world(tmp_path, images=False, protect=True)
    engine.store.set_setting(retention.RETENTION_SETTING, str(days))
    (preview,) = ask(engine, "data_retention_set", days=days, confirm=False)
    before = _state(engine)
    (again,) = ask(engine, "capture_protect_set", on=False, confirm=True, mark=preview["mark"])
    assert again["action"] == "unprotect" and _state(engine) == before and engine._capture_protected() is True


@pytest.mark.parametrize("command, fields", CAPTURE_COMMANDS.items(), ids=CAPTURE_COMMANDS)
def test_capture_that_arrives_between_the_check_and_the_removal_stays(tmp_path, monkeypatch, command, fields):
    """Deletion uses the list validated by the marker. Listing the directory again could take a capture nobody showed."""
    engine, _, _ = _world(tmp_path, protect=command == "capture_protect_set")
    engine.store.set_setting(retention.RETENTION_SETTING, "7" if command == "capture_protect_set" else "0")
    (preview,) = ask(engine, command, **fields)
    real, late = retention.captures_mark, []

    def check(*args):
        late.append(capture(engine.out, NOW - timedelta(days=25), 5))
        return real(*args)

    monkeypatch.setattr(retention, "captures_mark", check)
    assert ask(engine, command, **fields, confirm=True, mark=preview["mark"]) == []
    assert list(engine.out.iterdir()) == late and engine.emitted[-1]["removed"] == preview["captures"] == 2


def test_turning_the_protection_on_needs_no_confirm(tmp_path):
    engine, _, _ = _world(tmp_path)
    files = _snapshot(engine)[1]
    engine.store.set_setting(retention.RETENTION_SETTING, "7")
    assert ask(engine, "capture_protect_set", on=True) == [] and engine._capture_protected() is True
    assert _snapshot(engine)[1] == files


@pytest.mark.parametrize("protect", [False, True])
@pytest.mark.parametrize("command, fields", [("data_retention_set", {"days": 7}), ("captures_clear", {})])
@invalid
def test_invalid_confirm_is_refused_even_with_nothing_to_delete(tmp_path, value, command, fields, protect):
    engine, _, _ = _world(tmp_path, images=False, protect=protect)
    before = _state(engine)
    assert len(ask(engine, command, **fields, confirm=value)) == 1 and _state(engine) == before


@pytest.mark.parametrize("protect", [False, True])
@pytest.mark.parametrize("days", [0, 7, 14, 30])
def test_retention_with_nothing_to_delete_is_saved_without_asking(tmp_path, protect, days):
    engine, _, _ = _world(tmp_path, images=False, protect=protect)
    _ask(engine, {"cmd": "data_retention_set", "days": days})
    assert engine.emitted[-1]["type"] == "data_usage" and engine._retention_days() == days
    assert engine.store.setting(retention.RETENTION_SETTING) == str(days)


@pytest.mark.parametrize("days, error, code", [
    *[(days, "Escolha uma retenção da lista.", "engine.data.retention_invalid") for days in (7.0, 0.0, 7.5, True, False, -1, 1, 31, "7", None)],
    *[(days, command_input.OUT_OF_RANGE, "engine.command.number_out_of_range") for days in (float("nan"), float("inf"), float("-inf"), 10**100)],
])
def test_retention_refuses_days_outside_the_integer_choices(tmp_path, days, error, code):
    engine, _, _ = _world(tmp_path)
    before = _state(engine)
    _ask(engine, {"cmd": "data_retention_set", "days": days})
    assert engine.emitted == [{"type": "error", "cmd": "data_retention_set", "code": code, "params": {}, "message": error}]
    assert _state(engine) == before


REFUSALS = [{"cmd": "session_delete", "id": 1}, {"cmd": "session_delete", "id": 1, "confirm": True},
            {"cmd": "session_delete", "id": 1, "confirm": "true", "mark": "x"}, {"cmd": "session_delete", "id": 999},
            {"cmd": "session_rename", "id": 1, "name": " "}, {"cmd": "session_rename", "id": True, "name": "novo"},
            {"cmd": "session_activate", "id": 999}, {"cmd": "session_activate", "id": True},
            {"cmd": "session_new", "name": "x" * 500}, {"cmd": "session_open_mode", "value": "nunca"},
            {"cmd": "session_open_recent", "value": True}, {"cmd": "session_open_choice", "choice": "outra"},
            {"cmd": "session_open_choice", "choice": "new"}]  # no open prompt: already answered


@pytest.mark.parametrize("message", REFUSALS, ids=lambda m: f"{m['cmd']}-{len(m)}-{m.get('id')}-{m.get('choice')}")
def test_refused_session_command_changes_nothing_and_keeps_the_resumed_notice(tmp_path, message):
    engine, _, _ = _world(tmp_path)
    engine.session_resumed, engine.session_prompt = RESUMED, None
    before = _state(engine)
    engine.send(**message)
    assert _state(engine) == before and not any(m["type"] == "notice" for m in engine.emitted)


def test_applied_session_command_clears_the_resumed_notice_before_the_state_goes_out(tmp_path):
    engine, (first, _), _ = _world(tmp_path)
    seen = []
    engine.publish = lambda force=False: seen.append(engine.session_resumed)
    engine.session_resumed = RESUMED
    engine.send(cmd="session_rename", id=first, name="novo")
    assert engine.session_resumed is None and seen == [None]
    engine.session_resumed = RESUMED
    assert confirm(engine, first, shown(engine, first)) == [] and engine.session_resumed is None
    engine.session_resumed = RESUMED
    engine.send(cmd="sessions")
    assert engine.session_resumed == RESUMED, "só consultar a lista não é mexer nas sessões"
