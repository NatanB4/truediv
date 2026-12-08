"""Engine QA (28/11): wrong types from the bridge (M3 and B1). The locked database (A2) is in test_db_locked.py."""

from types import SimpleNamespace

import pytest

from truediv.label_format import MAX_QUANTITY


def _emitted(engine):
    sent = []
    engine.emit = sent.append
    return sent


# M3 and B1: wrong types from the bridge
def _commands(tmp_path, *messages):
    from test_engine_resilience import _engine

    engine = _engine(tmp_path)
    sent = _emitted(engine)
    engine.publish = lambda force=False: None  # state does not matter here
    for message in messages:
        engine.commands.put(message)
    assert engine._handle_commands() is False  # no error crashed the engine
    return engine, sent


def _replies(sent):
    return [(m["type"], m.get("message")) for m in sent if m["type"] in ("error", "notice")]


PROFILE = {"name": "QA", "components": [{"kind": "manual", "label": "Waystone", "price": 0.5, "unit": "div", "quantity": 1}]}


@pytest.mark.parametrize(("fields", "code"), [
    ({"price": ""}, "engine.cost.price_required"),
    ({"price": None}, "engine.cost.price_required"),
    ({"price": True}, "engine.cost.number_required"),
    ({"price": float("nan")}, "engine.command.number_out_of_range"),
    ({"price": float("inf")}, "engine.command.number_out_of_range"),
    ({"price": -1}, "engine.cost.number_negative"),
    ({"price": 100_000}, "engine.cost.price_limit"),
    ({"price": 100_001}, "engine.cost.price_limit"),
    ({"quantity": 0}, "engine.cost.quantity_minimum"),
    ({"quantity": 0.5}, "engine.cost.quantity_minimum"),
])
def test_invalid_entry_cost_cannot_be_saved(tmp_path, fields, code):
    profile = {**PROFILE, "components": [{**PROFILE["components"][0], **fields}]}
    engine, sent = _commands(tmp_path, {"cmd": "profile_save", "profile": profile})
    assert sent[-1]["type"] == "error"
    assert sent[-1]["code"] == code
    if code != "engine.command.number_out_of_range":
        assert sent[-1]["component_index"] == 0
    assert engine.store.profiles() == []


@pytest.mark.parametrize("unit", ["div", "ex"])
def test_explicit_zero_price_saves_and_freezes_a_known_zero_cost(tmp_path, unit):
    profile = {**PROFILE, "components": [{**PROFILE["components"][0], "price": 0, "unit": unit}]}
    engine, sent = _commands(tmp_path, {"cmd": "profile_save", "profile": profile},
                            {"cmd": "profile_activate", "id": 1})
    assert sent[-1]["code"] == "engine.cost.profile_active"
    [saved] = engine.costs.profiles()
    assert (saved["components"][0]["price"], saved["cost"], saved["cost_unpriced"]) == (0, 0, 0)
    cost = engine.costs.entry_cost()
    assert (cost.total, cost.lines[0].unpriced) == (0, False)


def test_profile_save_replies_identify_the_request_and_rejected_price_row(tmp_path):
    request_id = "79322c86-b721-4059-a988-1d3ff235c155"
    invalid = {**PROFILE, "components": [PROFILE["components"][0], {**PROFILE["components"][0], "price": ""}]}
    _, sent = _commands(tmp_path, {"cmd": "profile_save", "profile_request_id": request_id, "profile": invalid},
                        {"cmd": "profile_save", "profile_request_id": request_id, "profile": PROFILE})
    rejected, saved = [event for event in sent if event["type"] in ("error", "notice")]
    assert (rejected["profile_request_id"], rejected["component_index"], rejected["code"]) == (
        request_id, 1, "engine.cost.price_required")
    assert (saved["profile_request_id"], saved["code"]) == (request_id, "engine.cost.profile_saved")


def test_retry_after_lost_creation_confirmation_keeps_one_strategy_after_restart(tmp_path):
    creation_id = "79322c86-b721-4059-a988-1d3ff235c155"
    create = {"cmd": "profile_save", "profile_creation_id": creation_id, "profile": PROFILE}
    first, _lost = _commands(tmp_path, {**create, "profile_request_id": "d39744ce-a59a-49cc-8cca-d456374cab2f"})
    first.store.close()

    retry_id = "885288a4-e20e-4c81-9a19-0711701b3c08"
    restarted, replies = _commands(tmp_path, {**create, "profile_request_id": retry_id})
    assert [row["name"] for row in restarted.store.profiles()] == [PROFILE["name"]]
    assert replies[-1]["code"] == "engine.cost.profile_saved"
    assert replies[-1]["profile_request_id"] == retry_id


def test_edited_creation_retry_does_not_overwrite_or_insert(tmp_path):
    create = {"cmd": "profile_save", "profile_creation_id": "79322c86-b721-4059-a988-1d3ff235c155", "profile": PROFILE}
    engine, replies = _commands(tmp_path, create, {**create, "profile": {**PROFILE, "name": "Edited retry"}})
    assert [row["name"] for row in engine.store.profiles()] == [PROFILE["name"]]
    assert replies[-1]["type"] == "error"


def test_creation_retry_confirms_saved_strategy_after_exchange_rate_changes(tmp_path):
    engine, replies = _commands(tmp_path)
    rate = SimpleNamespace(exalted_per_divine=1000.0)
    engine.costs.catalog = SimpleNamespace(snapshot=lambda: rate)
    profile = {**PROFILE, "components": [{**PROFILE["components"][0], "price": 60_000_000, "unit": "ex"}]}
    create = {"cmd": "profile_save", "profile_creation_id": "79322c86-b721-4059-a988-1d3ff235c155", "profile": profile}

    def send(request):
        engine.commands.put(request)
        assert engine._handle_commands() is False
        return replies.pop()

    assert send(create)["code"] == "engine.cost.profile_saved"
    rate.exalted_per_divine = 500.0  # The same price is now 120,000 div, above the new-save ceiling.
    retry_id = "885288a4-e20e-4c81-9a19-0711701b3c08"
    confirmation = send({**create, "profile_request_id": retry_id})
    assert (confirmation["code"], confirmation["profile_request_id"]) == ("engine.cost.profile_saved", retry_id)
    assert send({**create, "profile_creation_id": "d39744ce-a59a-49cc-8cca-d456374cab2f"})["code"] == "engine.cost.price_limit"
    assert [row["name"] for row in engine.store.profiles()] == [PROFILE["name"]]


def test_session_rename_strips_controls_and_rejects_a_name_without_visible_text(tmp_path):
    engine, sent = _commands(tmp_path, {"cmd": "session_rename", "id": 1, "name": " a\0\u0085b "},
                             {"cmd": "session_rename", "id": 1, "name": " \0 "})
    assert engine.sessions.get(1)["name"] == "ab"
    assert sent[-1]["code"] == "engine.session.name_invalid"


@pytest.mark.parametrize("bad", [True, 1.5, 0, -1, "1", [1]])
def test_profile_ids_must_be_real_positive_integers(tmp_path, bad):
    engine, sent = _commands(tmp_path, {"cmd": "profile_save", "profile": PROFILE},
                             {"cmd": "profile_activate", "id": 1})
    sent.clear()
    for message in ({"cmd": "profile_delete", "id": bad, "confirm": True}, {"cmd": "profile_activate", "id": bad},
                    {"cmd": "profile_save", "id": bad, "profile": PROFILE}):
        engine.commands.put(message)
    engine._handle_commands()
    assert _replies(sent) == [("error", "Estratégia inválida.")] * 3
    assert [p["id"] for p in engine.store.profiles()] == [1] and engine.costs.active_id() == 1  # nothing changed
    engine.store.close()


def test_profile_that_does_not_exist_is_not_found_instead_of_saved_or_removed(tmp_path):
    engine, sent = _commands(tmp_path, {"cmd": "profile_save", "profile": PROFILE})
    sent.clear()
    for message in ({"cmd": "profile_save", "id": 999, "profile": PROFILE}, {"cmd": "profile_delete", "id": 999, "confirm": True},
                    {"cmd": "profile_activate", "id": 999}):
        engine.commands.put(message)
    engine._handle_commands()
    assert _replies(sent) == [("error", "Estratégia não encontrada.")] * 3
    engine.commands.put({"cmd": "profile_delete", "id": 1, "confirm": True})
    engine._handle_commands()
    assert _replies(sent)[-1] == ("notice", "Estratégia removida.") and engine.store.profiles() == []
    engine.store.close()


def test_run_cost_and_tablet_counts_refuse_booleans_and_fractions(tmp_path):
    engine, sent = _commands(tmp_path, {"cmd": "profile_save", "profile": PROFILE})
    sent.clear()
    for message in ({"cmd": "run_cost", "started_at": "x", "seed": True, "source": "none"},
                    {"cmd": "run_cost", "started_at": "x", "seed": 7, "source": "profile", "profile_id": True},
                    {"cmd": "tablet_restore", "id": 1, "key": "x", "spent": 1.5}):
        engine.commands.put(message)
    engine._handle_commands()
    assert [kind for kind, _ in _replies(sent)] == ["error"] * 3
    engine.store.close()


def test_inventory_key_with_the_wrong_types_changes_nothing(tmp_path):
    engine, sent = _commands(tmp_path, {"cmd": "inventory_key_set", "key": "I", "confirmed": True})
    assert engine.store.setting("inventory_key") == "I"
    sent.clear()
    for message in ({"cmd": "inventory_key_set", "key": {"k": 1}, "confirmed": "yes"},
                    {"cmd": "inventory_key_set", "key": "I", "confirmed": "yes"}):
        engine.commands.put(message)
    engine._handle_commands()
    assert _replies(sent) == [("error", "Tecla inválida; nada foi alterado.")] * 2
    assert engine.store.setting("inventory_key") == "I"  # previously key sending was disabled
    engine.store.close()


def test_base_choice_refuses_true_and_lists_as_entry_or_read(tmp_path):
    from truediv.command_input import strict_id

    assert [strict_id(v) for v in (True, 1.5, 0, -3, 2**63, [1], 7)] == [None, None, None, None, None, None, 7]
    engine, sent = _commands(tmp_path, *[{"cmd": "run_base_set", "started_at": "2026-11-28T08:28:58-03:00", "seed": 7,
                                          "entry": entry, "read_id": read_id}
                                         for entry, read_id in ((True, 1), (1, True), (1, []), (1, {}), (1, [1, 2]))])
    assert [kind for kind, _ in _replies(sent)] == ["error"] * 5
    assert all("Não foi possível concluir" not in (text or "") for _, text in _replies(sent))
    engine.store.close()


def test_error_says_which_command_it_answers(tmp_path):
    engine, sent = _commands(tmp_path, {"cmd": "profile_delete", "id": True}, {"cmd": "history", "range": []},
                             {"cmd": "session_rename", "id": 1, "name": ""}, {"cmd": "profile_delete", "id": 2**70})
    assert [m["cmd"] for m in sent if m["type"] == "error"] == ["profile_delete", "history", "session_rename", "profile_delete"]
    assert all(m.keys() == {"type", "message", "cmd", "code", "params"} for m in sent if m["type"] == "error")
    sent.clear()

    def broken(*args):
        raise RuntimeError("defeito no comando")

    engine._history = broken
    engine.commands.put({"cmd": "history"})
    engine._handle_commands()
    assert [(m["cmd"]) for m in sent if m["type"] == "error"] == ["history"]  # the unexpected failure too
    sent.clear()
    engine.emit({"type": "error", "message": "aviso fora de comando"})
    assert sent == [{"type": "error", "message": "aviso fora de comando"}]  # outside the command, emit works as usual
    engine.store.close()


def test_command_that_breaks_in_the_middle_of_a_write_leaves_no_transaction_open(tmp_path):
    import sqlite3

    engine, sent = _commands(tmp_path)

    def broken(*args):
        engine.store.db.execute("INSERT INTO settings VALUES ('meia', 'gravacao')")
        raise sqlite3.OperationalError("disk I/O error")

    engine.costs.handle = broken
    engine.commands.put({"cmd": "profile_save", "profile": PROFILE})
    engine._handle_commands()
    assert not engine.store.db.in_transaction and engine.store.setting("meia") is None
    assert [m["cmd"] for m in sent] == ["profile_save"]
    engine.store.close()


def test_database_warning_in_the_middle_of_a_command_is_not_its_answer(tmp_path):
    from truediv.engine_guard import DB_BUSY

    engine, sent = _commands(tmp_path)
    engine._history = lambda *args: engine._engine_guard.tell(DB_BUSY)
    engine.commands.put({"cmd": "history"})
    engine._handle_commands()
    assert sent == [{"type": "error", "code": "engine.error.db_busy", "params": {}, "message": DB_BUSY}]
    engine.store.close()


HUGE = [2**64, -(2**70), float("inf"), float("-inf"), float("nan")]


@pytest.mark.parametrize("value", HUGE)
def test_numbers_out_of_range_are_a_clean_validation_error_in_every_command(tmp_path, value):
    from truediv.command_input import OUT_OF_RANGE
    from truediv.engine_guard import COMMAND_FAILED

    commands = [{"cmd": "history", "range": "today", "session": value}, {"cmd": "stats", "session": value},
                {"cmd": "session_rename", "id": value, "name": "x"}, {"cmd": "session_activate", "id": value},
                {"cmd": "loot_exclude", "started_at": "x", "seed": value, "item_id": "chaos"},
                {"cmd": "profile_delete", "id": value}, {"cmd": "profile_activate", "id": value},
                {"cmd": "cell_label", "id": value, "item_id": "chaos", "quantity": 1},
                {"cmd": "run_base_reset", "started_at": "x", "seed": value, "entry": 1},
                {"cmd": "capture_health", "session": value}, {"cmd": "notice_dismiss", "id": value},
                {"cmd": "session_receipt", "session": value}, {"cmd": "map_drops", "range": "all", "session": value},
                {"cmd": "unique_unidentify", "id": value}, {"cmd": "session_delete", "id": value, "confirm": False},
                {"cmd": "tablet_restore", "id": 1, "key": "x", "spent": value},
                {"cmd": "profile_save", "id": value, "profile": PROFILE}]
    engine, sent = _commands(tmp_path, *commands)
    replies = _replies(sent)
    assert replies == [("error", OUT_OF_RANGE)] * len(commands) and COMMAND_FAILED not in str(replies)
    engine.store.close()


@pytest.mark.parametrize("command", ["history", "map_drops"])
def test_period_that_is_not_a_name_is_a_validation_error(tmp_path, command):
    engine, sent = _commands(tmp_path, *[{"cmd": command, "range": bad} for bad in ([], {}, [1, 2], {"a": 1})])
    assert _replies(sent) == [("error", "Período inválido.")] * 4
    engine.store.close()


def _logged(tmp_path):
    return "".join(path.read_text(encoding="utf-8") for path in tmp_path.glob("truediv.log"))


@pytest.mark.parametrize("extra", [{"k": 2**70}, {}], ids=["out_of_range", "unknown"])
def test_name_of_the_command_is_cut_in_the_answer_and_in_the_log(tmp_path, extra):
    engine, sent = _commands(tmp_path)
    engine._dispatch = lambda *args: 1 / 0
    engine.commands.put({"cmd": "x" * 5000, **extra})
    engine._handle_commands()
    answer, = [m for m in sent if m["type"] == "error"]
    assert answer["cmd"] == "x" * 40 and "x" * 41 not in _logged(tmp_path)
    engine.store.close()


def test_what_the_order_brings_never_goes_to_the_log(tmp_path):
    """Even the keys are excluded. The record only says the request was rejected."""
    engine, _ = _commands(tmp_path, {"cmd": "history", "chave-do-pedido": {"outra-chave": [2**70]}, "valor": "texto-do-pedido"})
    text = _logged(tmp_path)
    assert "Comando history recusado: número fora da faixa." in text
    assert not any(part in text for part in ("chave-do-pedido", "outra-chave", "texto-do-pedido", str(2**70)))
    engine.store.close()


@pytest.mark.parametrize("bad", [0, 2**70], ids=["fine", "out_of_range"])
def test_checking_a_big_order_does_not_multiply_its_memory(bad):
    """Previously, each element's path was built as text: a 64 KB request became 245 MiB."""
    import tracemalloc

    from truediv.command_input import out_of_range

    message = {"cmd": "x", "k" * 16_000: [0] * 16_000, "fim": [[bad]]}
    tracemalloc.start()
    try:
        assert out_of_range(message) is (bad != 0)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 1024 * 1024


@pytest.mark.parametrize("error", [MemoryError("sem memória"), RecursionError("fundo demais")])
def test_check_of_the_numbers_that_fails_does_not_bring_the_engine_down(tmp_path, monkeypatch, error):
    from truediv import command_input

    real = command_input.out_of_range
    engine, sent = _commands(tmp_path)

    def broken(message):
        if message.get("range") == "grande":
            raise error
        return real(message)

    monkeypatch.setattr(command_input, "out_of_range", broken)
    engine.commands.put({"cmd": "history", "range": "grande"})
    engine.commands.put({"cmd": "history", "range": []})
    assert engine._handle_commands() is False
    assert [m["cmd"] for m in sent if m["type"] == "error"] == ["history", "history"]  # the next request was handled
    engine.store.close()


def test_numbers_are_checked_before_the_command_writes(tmp_path):
    engine, sent = _commands(tmp_path, {"cmd": "profile_save", "profile": PROFILE, "x": float("inf")})
    assert engine.store.profiles() == [] and [m["type"] for m in sent] == ["error"]
    engine.store.close()

@pytest.mark.parametrize("quantity", [100_001, 2**64, float("inf"), float("nan"), True, 1.5])
def test_cell_label_command_returns_the_quantity_range_and_correlates_the_reply(tmp_path, quantity):
    request_id = "7a2a8451-8fc2-4698-914b-15760bfc96e0"
    engine, sent = _commands(tmp_path, {"cmd": "cell_label", "id": 1, "item_id": "exalted",
                                      "quantity": quantity, "cell_request_id": request_id})
    engine.store.close()
    reply, = [message for message in sent if message["type"] == "error"]
    assert reply == {
        "type": "error",
        "cmd": "cell_label",
        "code": "engine.quality.quantity_invalid", "params": {"maximum": MAX_QUANTITY},
        "message": f"A quantidade precisa ser um número inteiro decimal entre 1 e {MAX_QUANTITY}.",
        "cell_request_id": request_id,
    }
