"""Incomplete explicit quotes are uncertain, including after a subsequent save."""

import json

import pytest

from history_world import World, csv_rows, freeze
from test_engine_resilience import _engine
from truediv.confidence import map_confidence
from truediv.quotes import attach, combined, describe, dump_quotes, removed, stack_from_json, stack_json, stamped


@pytest.mark.parametrize("quote", [None, [], [{"q": 2, "u": 1.0, "s": "none"}]])
def test_explicit_incomplete_saved_quote_never_counts_as_firm(quote, tmp_path, monkeypatch):
    pairs = {"divine": [2, 1.0], "legacy": [3, 1.0]}
    raw = json.dumps({"divine": quote})
    first = attach(pairs, raw)
    for stack in (first["divine"], attach(pairs, dump_quotes(first))["divine"],
                  stack_from_json([2, 1.0, quote]), stack_from_json(stack_json(first["divine"]))):
        assert stack.value == 2
        assert describe(stack, reliable=("none", 1.0))["firm_divine"] == 0
        confidence = map_confidence({"divine": stack})
        assert confidence["level"] == "approx"
        assert confidence["reasons"] == [{"code": "damaged_price", "count": 1}]
    assert describe(first["legacy"])["firm_divine"] == 3
    freeze(monkeypatch)
    engine = _engine(tmp_path)
    try:
        world = World(engine)
        session = world.session("Saved prices")
        world.add(session, 2)
        _, damaged = world.maps[0]
        saved = [{"q": 1, "u": 1.0, "s": "none"}] if quote else quote
        engine.store.db.execute("UPDATE runs SET quotes_json = ? WHERE seed = ?",
                                (json.dumps({"divine": saved}), damaged.seed))
        engine.store.db.commit()
        history = world.history(session)
        row = next(row for row in history["runs"] if row["seed"] == damaged.seed)
        assert row["loot_divine"] == 1 and row["confidence"]["level"] == "approx"
        assert history["totals"]["gross_divine"] == 2 and history["totals"]["rate_level"] == "approx"
        receipt = world.send(cmd="session_receipt", session=session)
        assert receipt["loot_divine"] == 2 and receipt["confidence"]["firm_divine"] == 1
        assert receipt["unpriced_items"] == 0
        exported = csv_rows(world.send(cmd="session_csv", session=session))[0]
        assert exported["Motivos"] == "preço salvo incompleto"
        assert exported["Itens sem cotação"] == "0" and exported["Loot (div)"] == "1,000"
    finally:
        engine.store.close()


def test_only_absent_saved_quote_uses_the_legacy_positive_price():
    assert describe(attach({"divine": [2, 1.0]}, "{}")["divine"])["firm_divine"] == 2
    assert describe(stack_from_json([2, 1.0]))["firm_divine"] == 2


def test_mismatched_positive_none_lot_keeps_its_saved_value_uncertain():
    raw = [{"q": 1, "u": 1.0, "s": "none"}]
    for stack in (attach({"divine": [2, 1.0]}, json.dumps({"divine": raw}))["divine"],
                  stack_from_json([2, 1.0, raw])):
        assert stack.value == 2 and not stack.lots
        assert describe(stack)["firm_divine"] == 0
        assert describe(stack)["reason"] == "damaged_price"


def test_explicit_empty_record_does_not_change_lot_selection():
    missing = stack_from_json([2, 1.0])
    incomplete = stack_from_json([2, 1.0, []])
    addition = stamped(3, 2.0, "ninja")
    baseline = combined(missing, addition)
    revised = combined(incomplete, addition)
    assert revised.lots == baseline.lots and revised.value == baseline.value
    assert removed(revised, incomplete) == removed(revised, missing)
    pairs = {"divine": [revised.quantity, revised.value_divine_unit]}
    assert attach(pairs, dump_quotes({"divine": revised}))["divine"] == revised
    assert describe(revised)["firm_divine"] == 0
