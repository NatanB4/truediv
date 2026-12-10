"""Engine JSON contract and pt-BR reference frozen before phase C."""

import ast
import json
from pathlib import Path
import re
import sqlite3
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
LEGACY = json.loads((ROOT / "tests/fixtures/engine_messages_legacy.json").read_text(encoding="utf-8"))
CODE = re.compile(r"engine\.[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*")
ENTRY = ROOT / "tools/packaging/engine_entry.py"


def _sources():
    for path in sorted((ROOT / "truediv").rglob("*.py")) + [ENTRY]:
        if path.parent != ROOT / "truediv/messages":
            yield path.relative_to(ROOT), ast.parse(path.read_text(encoding="utf-8"))


def _uncoded_message_lines(tree):
    offenders = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            offenders.extend(key.lineno for key in node.keys
                             if isinstance(key, ast.Constant) and key.value == "message")
        if isinstance(node, ast.DictComp) and isinstance(node.key, ast.Constant) and node.key.value == "message":
            offenders.append(node.key.lineno)
        if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store):
            if isinstance(node.slice, ast.Constant) and node.slice.value == "message":
                offenders.append(node.lineno)
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Name) and node.func.id == "dict":
            offenders.extend(kw.lineno for kw in node.keywords if kw.arg == "message")
        if isinstance(node.func, ast.Attribute):
            if node.func.attr == "update":
                offenders.extend(kw.lineno for kw in node.keywords if kw.arg == "message")
            if node.func.attr == "setdefault" and node.args:
                key = node.args[0]
                if isinstance(key, ast.Constant) and key.value == "message":
                    offenders.append(key.lineno)
    return sorted(offenders)


@pytest.mark.parametrize("source", ['event.update(message="texto")', 'event.setdefault("message", "texto")'])
def test_ast_guard_catches_message_mutators(source):
    assert _uncoded_message_lines(ast.parse(source)) == [1]


def test_engine_payloads_get_message_fields_from_the_catalog():
    offenders = [f"{path}:{line}" for path, tree in _sources() for line in _uncoded_message_lines(tree)]
    assert not offenders


def test_engine_codes_and_literal_calls_match_catalog():
    from truediv.messages import MESSAGES, parameters

    used = set()
    for path, tree in _sources():
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and CODE.fullmatch(node.value):
                used.add(node.value)
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
                continue
            if node.func.id not in {"say", "message_text"} or not isinstance(node.args[0], ast.Constant):
                continue
            code = node.args[0].value
            assert code in MESSAGES, f"{path}:{node.lineno}"
            assert {kw.arg for kw in node.keywords} == set(parameters(code)), f"{path}:{node.lineno}"
    assert used == set(MESSAGES) == set(LEGACY) | {
        "engine.capture.key_paused",
        "engine.data.previews_unavailable",
        "engine.quality.cell_quantity_confirmed",
        "engine.quality.loot_added",
        "engine.price.awaiting_snapshot",
        "engine.price.confirmation_failed",
        "engine.recovery.data_folder",
        "engine.recovery.healthy",
        "engine.recovery.migration_backup_invalid",
        "engine.recovery.missing_with_copy",
        "engine.recovery.missing_without_copy",
    }


@pytest.mark.parametrize("code", sorted(LEGACY))
def test_portuguese_text_matches_the_previous_engine(code):
    from truediv.messages import say

    case = LEGACY[code]
    expected = case.get("revision", {}).get("message", case.get("sanitized", case["message"]))
    params = case.get("protocol_params", case["params"])
    payload = say(code, **params)
    assert payload == {"code": code, "params": params, "message": expected}, case["sources"]
    assert json.loads(json.dumps(payload, allow_nan=False)) == payload


def test_legacy_fixture_explains_documented_exceptions():
    assert {code for code, case in LEGACY.items() if "sanitized" in case} == {
        "engine.backup.restore_failed",
        "engine.quality.invalid_data",
        "engine.stats.pause_failed",
        "engine.unique.invalid_data",
    }
    for case in LEGACY.values():
        if "revision" in case:
            assert case["revision"]["reason"] and case["revision"]["message"] != case["message"]
        if "sanitized" in case:
            assert case["sanitized_reason"]


def test_motor_templates_are_split_into_small_modules():
    from truediv import messages

    catalog = Path(messages.__file__).parent
    assert Path(messages.__file__).name == "__init__.py"
    assert len(list(catalog.glob("*.py"))) > 2
    assert all(len(path.read_text(encoding="utf-8").splitlines()) < 400 for path in catalog.glob("*.py"))


def test_vote_response_declares_its_coded_message():
    from typing import get_type_hints

    from truediv.community import vote_message
    from truediv.messages import MessageText

    assert get_type_hints(vote_message)["return"] == tuple[bool, MessageText]


@pytest.mark.parametrize(("component", "code", "params"), [
    ({"price": False}, "number_required", {"field": "price"}),
    ({"quantity": -1}, "number_negative", {"field": "quantity"}),
    ({"kind": "tablet", "uses": 1500}, "number_limit", {"field": "uses", "limit": 1000, "unit": ""}),
    ({"price": 100_001}, "price_limit", {"limit": 100_000, "unit": "div"}),
    ({"price": 200_001, "unit": "ex"}, "price_limit", {"limit": 100_000, "unit": "div"}),
])
def test_profile_validation_sends_raw_fields_and_limits(component, code, params):
    from truediv.costs import InvalidProfile, validate_profile

    catalog = SimpleNamespace(snapshot=lambda: SimpleNamespace(exalted_per_divine=2))
    with pytest.raises(InvalidProfile) as raised:
        validate_profile({"name": "Teste", "components": [{"kind": "manual", "label": "Teste", "price": 1, **component}]}, catalog)
    assert raised.value.args[0].fields["code"] == f"engine.cost.{code}"
    assert raised.value.args[0].fields["params"] == params


def test_vote_price_limit_is_numeric_and_portuguese_text_still_groups_it():
    from truediv.community import VoteError, build_vote

    with pytest.raises(VoteError) as raised:
        build_vote("install-id", "Liga de teste", "chaos", 100_001, "sold")
    assert raised.value.args[0].fields == {
        "code": "engine.community.price_invalid", "params": {"limit": 100_000},
        "message": "Informe um preço em div maior que zero e até 100.000.",
    }


@pytest.mark.parametrize("deferred", [False, True])
def test_partial_price_refresh_sends_feed_ids_and_keeps_portuguese_text(deferred):
    from truediv.price_client import FAILED, UPDATED
    from truediv.price_cycle import outcome

    reply = outcome({"ninja": UPDATED, "community": FAILED}, deferred, has_quotes=True)
    assert reply["params"] == {"feeds": "community"}
    assert reply["message"].endswith("Falhou: comunitário.")


def test_exported_catalog_is_current():
    from tools.export_engine_messages import output, render

    assert output.read_text(encoding="utf-8") == render()


@pytest.mark.parametrize("params", [{}, {"maps": 1, "extra": 2}, {"maps": Path("test")},
                                   {"maps": float("inf")}, {"maps": {"technical": "detail"}}])
def test_catalog_rejects_invalid_parameters(params):
    from truediv.messages import say

    with pytest.raises((TypeError, ValueError)):
        say("engine.error.quit_unsaved", **params)


def test_restore_failure_keeps_technical_details_in_the_log(monkeypatch, tmp_path):
    from truediv import db_backup
    from truediv.engine_backups import BackupMixin

    technical = "detalhe técnico de teste"
    chosen = SimpleNamespace(path=tmp_path / "copy.db")
    monkeypatch.setattr(db_backup, "list_backups", lambda folder: [chosen])
    monkeypatch.setattr("truediv.engine_backups._check_backup", lambda path, log: (1, None))

    def fail(*args, **kwargs):
        raise db_backup.BackupError(technical)

    monkeypatch.setattr(db_backup, "restore", fail)
    engine = BackupMixin()
    engine.store = SimpleNamespace(path=tmp_path / "truediv.db", close=lambda: None)
    engine._everything_saved = lambda: True
    replies = []
    logs = []
    engine.emit = replies.append
    engine.log = lambda text, *, show: logs.append((text, show))

    assert engine._backup_restore({"name": chosen.path.name, "confirm": True})
    assert replies == [{
        "type": "error",
        "code": "engine.backup.restore_failed",
        "params": {},
        "message": "Restauração não feita. O banco atual ficou como estava.",
    }]
    assert any(technical in text and not show for text, show in logs)


def test_startup_wait_sends_the_same_coded_text_to_status_and_log():
    from queue import Queue

    from truediv.engine_start import open_when_possible

    replies = []
    commands = Queue()

    def locked():
        raise sqlite3.OperationalError("database is locked")

    def emit(event):
        replies.append(event)
        commands.put({"cmd": "quit"})

    assert open_when_possible(locked, emit, commands) is None
    legacy = LEGACY["engine.startup.wait_busy"]["message"]
    fields = {"code": "engine.startup.wait_busy", "params": {}, "message": legacy}
    assert replies == [{"type": "db_wait", "kind": "busy", **fields}, {"type": "log", **fields}]


@pytest.mark.parametrize("area, code", [
    ("quality", "engine.quality.invalid_data"),
    ("unique", "engine.unique.invalid_data"),
    ("pause", "engine.stats.pause_failed"),
])
def test_unexpected_value_errors_keep_technical_details_in_the_log(area, code):
    from truediv.engine_commands import CommandsMixin
    from truediv.engine_quality import QualityMixin
    from truediv.engine_uniques import UniquesMixin

    technical = LEGACY[code]["message"]
    replies = []
    logs = []

    def fail(*args):
        raise ValueError(technical)

    receiver = SimpleNamespace(
        _q_cell_label=fail, _u_identify=fail, stats=SimpleNamespace(set_pause_hideout=fail),
        _undo=lambda: None, emit=replies.append, log=lambda text, *, show: logs.append((text, show)),
    )
    if area == "quality":
        QualityMixin._quality_command(receiver, "cell_label", {})
    elif area == "unique":
        UniquesMixin._unique_command(receiver, "unique_identify", {})
    else:
        CommandsMixin._pause_hideout(receiver, True)

    assert replies == [{"type": "error", "code": code, "params": {}, "message": LEGACY[code]["sanitized"]}]
    assert any(technical in text and not show for text, show in logs)
