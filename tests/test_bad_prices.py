"""A non-finite, boolean, or text price (QA: unique priced at `Infinity`) is marked unpriced and never becomes 0 or
enters the sum. The server and cache reject it on input. Saved reads, unique names, and labels reject it when read
from the database (truediv/quotes.py)."""

from datetime import UTC, datetime
import json
import math

import pytest

from history_world import World, freeze
from test_bad_picks import FOO, Uniques, errors, loot, named, row, set_base
from test_bad_reads import played
from test_engine_resilience import _engine
from test_run_check import valid
from test_run_damage import ask
from truediv.footprint import UniquePrices
from truediv.quotes import Lot, Stack, attach, describe, stack_from_json, usable_unit

BAD = ["Infinity", "-Infinity", "NaN", "1e400", "true", "false", '"5"', "null", "1" + "0" * 400]
IDS = ["inf", "-inf", "nan", "1e400", "true", "false", "texto", "null", "inteiro enorme"]
NOT_NUMBER = ["9e999", "-9e999", "'x'"]
bad_prices = pytest.mark.parametrize("bad", BAD, ids=IDS)


@pytest.fixture
def world(tmp_path, monkeypatch):
    freeze(monkeypatch)
    built = World(_engine(tmp_path))
    built.engine.unique_reader = Uniques()
    yield built
    built.engine.store.close()


def put(world: World, change: str, *values) -> None:
    db = world.engine.store.db
    assert db.execute(f"UPDATE {change}", values).rowcount > 0
    db.commit()
    world.engine.quality._changed()


def finite(value) -> bool:
    if isinstance(value, dict):
        return all(finite(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return all(finite(item) for item in value)
    return not isinstance(value, float) or math.isfinite(value)


def answers(world: World, **message) -> list[dict]:
    found = ask(world, **message)
    assert finite(found), "nada não finito vai para a tela"
    return found


def check(world: World, run) -> dict:
    found = answers(world, cmd="run_check", started_at=run.started_at.isoformat(), seed=run.seed)
    assert errors(found) == []
    return next(m for m in found if m["type"] == "run_check")


def reset(world: World, run) -> list[str]:
    return errors(answers(world, cmd="run_base_reset", entry=1, started_at=run.started_at.isoformat(), seed=run.seed))


def shown(world: World) -> dict:
    ask(world, cmd="state")
    state = valid([m for m in world.engine.emitted if m["type"] == "state"][-1])
    return next(r for r in state["runs"] if r["seed"] == 7)


@bad_prices
def test_unit_of_a_saved_stack_is_unpriced_and_marked(bad, caplog):
    stack = stack_from_json(json.loads(f"[10, {bad}]"))
    assert (stack.quantity, stack.value, stack.unpriced) == (10, 0.0, 10)
    assert [lot.unit for lot in stack.lots] == [None] and "sem cotação" in caplog.text
    assert usable_unit(json.loads(bad)) is None


@bad_prices
def test_quantity_that_is_not_a_number_is_refused(bad):
    with pytest.raises(ValueError):
        stack_from_json(json.loads(f"[{bad}, 1.0]"))


def check_corrupt_lot(field, raw):
    restored = attach({"divine": (10, 2.0)}, raw)["divine"]
    if field in ("low", "high"):
        item = describe(restored)
        assert (item["recorded"], item["total"], item["reason"]) == (True, 20.0, "range_unknown")
        assert item["low"] is None and item["high"] is None
        assert finite(item)
    else:
        assert restored == Stack(10, 2.0)


@pytest.mark.parametrize("field", ["unit", "rate", "low", "high", "ninja"])
@pytest.mark.parametrize("bad", [b for b in BAD if b != "null"], ids=[i for i in IDS if i != "null"])
def test_bad_number_in_a_lot_never_breaks_the_reading(field, bad):
    good = Lot(10, 2.0, "ninja", None, 3.0, 1.0, 4.0, "x", 5.0).to_json()
    [key] = [k for k, v in good.items() if v == {"unit": 2.0, "rate": 3.0, "low": 1.0, "high": 4.0, "ninja": 5.0}[field]]
    assert attach({"divine": (10, 2.0)}, json.dumps({"divine": [good]}))["divine"].lots, "controle"
    raw = json.dumps({"divine": [good | {key: json.loads(bad)}]})
    check_corrupt_lot(field, raw)


@bad_prices
@pytest.mark.parametrize("live", [True, False], ids=["no tracker", "no banco"])
def test_going_back_to_the_automatic_base_never_writes_a_bad_price_in_the_map(world, bad, live):
    run = played(world)
    if not live:
        ask(world, cmd="session_new")
    put(world, "inventory_reads SET loot_json = ? WHERE run_seed = 7", f'{{"divine": [10, {bad}]}}')
    assert check(world, run)["entries"][0]["loot_divine"] == 0.0
    assert set_base(world, run) == [] and reset(world, run) == []
    text, total, quotes, _ = row(world)
    assert json.loads(text) == {"divine": [10, 0.0]} and total == 0.0
    assert '"none"' in str(quotes), "sem cotação, marcado"
    if live:
        seen = shown(world)
        assert seen["loot"][0]["unpriced"] == 10 and seen["confidence"]["level"] != "firm"
        assert "unpriced" in [reason["code"] for reason in seen["confidence"]["reasons"]]


@bad_prices
@pytest.mark.parametrize("column", ["inventory_json", "manual_loot_json"])
def test_conference_of_a_reading_with_a_bad_price_opens_and_stays_finite(world, bad, column):
    run = played(world)
    put(world, f"inventory_reads SET manual_read_id = 1, {column} = ? WHERE run_seed = 7", f'{{"divine": [10, {bad}]}}')
    check(world, run)
    answers(world, cmd="run_base_set", entry=1, read_id=2, started_at=run.started_at.isoformat(), seed=run.seed)
    text, total, *_ = row(world)
    assert finite(json.loads(text)) and math.isfinite(total)


@pytest.mark.parametrize("bad", NOT_NUMBER)
def test_value_of_a_base_that_is_not_a_number_is_summed_again(world, bad):
    run = played(world)
    put(world, f"inventory_reads SET value_divine = {bad} WHERE run_started_at IS NULL")
    assert sorted(c["value_divine"] for c in check(world, run)["entries"][0]["candidates"]) == [1.0, 2.0]


@bad_prices
def test_unique_named_with_a_bad_price_comes_back_unpriced(world, bad):
    run = named(world)
    put(world, "unique_picks SET stack_json = ? WHERE status = 'named'", f"[1, {bad}]")
    assert set_base(world, run) == [] and reset(world, run) == []
    text, total, *_ = row(world)
    assert loot(world) == {"divine": 10, FOO: 1} and json.loads(text)[FOO] == [1, 0.0] and total == 10.0
    seen = shown(world)
    assert next(item for item in seen["loot"] if item["id"] == FOO)["unpriced"] == 1
    assert seen["confidence"]["level"] != "firm"


@pytest.mark.parametrize("bad", [*NOT_NUMBER, "NULL"])
def test_labeled_cell_with_a_bad_price_is_shown_unpriced(world, bad):
    run = played(world)
    put(world, f"unknown_cells SET item_id = 'divine', label_quantity = 2, label_unit = {bad}, status = 'labeled'")
    [cell] = check(world, run)["cells"]
    assert cell["label"]["quantity"] == 2 and cell["label"]["total"] == 0.0
    assert world.engine.quality.cell(1)["label_unit"] == 0.0
    assert errors(answers(world, cmd="cell_restore", id=1)) == []


def test_good_prices_stay_as_they_are(world, caplog):
    run = named(world)
    assert set_base(world, run) == [] and reset(world, run) == []
    assert row(world)[1] == 15.0 and [usable_unit(v) for v in (0, 0.0, 2, 0.37, 1e6)] == [0, 0.0, 2, 0.37, 1e6]
    assert "ilegível" not in caplog.text


@bad_prices
def test_server_price_of_a_unique_that_is_not_a_number_is_no_price(bad):
    def prices(value: str) -> dict:
        quote = {"item_id": "unique:1", "value_divine": json.loads(value), "fetched_at": "2026-11-30T00:00:00+00:00"}
        return UniquePrices({"quotes": {"a": quote}}, {"unique:1": "Foo"}, now=datetime(2026, 12, 1, tzinfo=UTC)).by_name

    assert prices("5.0") == {"Foo": 5.0}, "controle"
    assert prices(bad) == {}


def test_negative_price_is_unpriced_in_every_place_it_is_read(world):
    stack = stack_from_json([10, -5.0])
    assert (stack.value, stack.unpriced, usable_unit(-5.0), usable_unit(-0.01)) == (0.0, 10, None, None)
    run = played(world)
    put(world, "unknown_cells SET item_id = 'divine', label_quantity = 2, label_unit = -5.0, status = 'labeled'")
    put(world, "inventory_reads SET loot_json = '{\"divine\": [10, -5.0]}' WHERE run_seed = 7")
    assert check(world, run)["cells"][0]["label"]["total"] == 0.0
    assert set_base(world, run) == [] and reset(world, run) == []
    assert json.loads(row(world)[0]) == {"divine": [10, 0.0]}


@pytest.mark.parametrize("bad", ["-1.0", "-0.01"])
def test_value_of_a_base_that_is_negative_is_summed_again(world, bad):
    run = played(world)
    put(world, f"inventory_reads SET value_divine = {bad} WHERE run_started_at IS NULL")
    assert sorted(c["value_divine"] for c in check(world, run)["entries"][0]["candidates"]) == [1.0, 2.0]


def test_value_of_a_base_that_reads_is_the_stored_one(world):
    run = played(world)
    put(world, "inventory_reads SET value_divine = 7.5 WHERE run_started_at IS NULL")
    assert {c["value_divine"] for c in check(world, run)["entries"][0]["candidates"]} == {7.5}


@pytest.mark.parametrize("field", ["unit", "rate", "low", "high", "ninja"])
def test_negative_number_in_a_lot_never_breaks_the_reading(field):
    good = Lot(10, 2.0, "ninja", None, 3.0, 1.0, 4.0, "x", 5.0).to_json()
    [key] = [k for k, v in good.items() if v == {"unit": 2.0, "rate": 3.0, "low": 1.0, "high": 4.0, "ninja": 5.0}[field]]
    check_corrupt_lot(field, json.dumps({"divine": [good | {key: -1.0}]}))
