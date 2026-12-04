"""Short stack saved in a read (`[10]` without price, `[]` without anything): the app opens, nothing is deleted, and
unreadable data is flagged. Previously, `IndexError` prevented engine startup (truediv/quotes.py, `stack_from_json`)."""

import json
import random
import sqlite3

import pytest

from history_world import World, freeze, random_stack
from test_bad_reads import REFUSED, key_of, played, stored
from test_engine_resilience import _engine
from test_run_check import valid
from test_run_damage import ask
from truediv.quotes import Stack, stack_from_json, stack_json


@pytest.fixture
def world(tmp_path, monkeypatch):
    freeze(monkeypatch)
    built = World(_engine(tmp_path))
    yield built
    built.engine.store.close()


def shorten(world: World, column: str, text: str) -> None:
    world.engine.store.db.execute(f"UPDATE inventory_reads SET {column} = ? WHERE run_seed = 7", (text,))
    world.engine.store.db.commit()
    world.engine.quality._changed()


def reopen(world: World, tmp_path) -> None:
    world.engine.store.close()
    world.engine = _engine(tmp_path)


@pytest.mark.parametrize("column", ["inventory_json", "loot_json"])
@pytest.mark.parametrize("pile", ["[10]", "[]", '{"0": 10}', "7"])
def test_the_app_opens_with_a_short_stack_and_nothing_is_lost(world, tmp_path, column, pile):
    run = played(world, end=False)
    text = f'{{"divine": {pile}}}'
    shorten(world, column, text)
    before = stored(world)
    reopen(world, tmp_path)
    assert [(found.seed, found.loot_divine) for found in world.engine.tracker.runs] == [(run.seed, run.loot_divine)]
    assert [row[:-1] for row in stored(world)] == [row[:-1] for row in before], "o loot gravado não muda; a marca pode"
    kept = world.engine.store.db.execute(f"SELECT {column} FROM inventory_reads WHERE run_seed = 7").fetchone()
    assert kept == (text,), "a leitura estragada fica como estava"
    ask(world, cmd="state")
    state = valid(next(m for m in world.engine.emitted if m["type"] == "state"))
    assert [row["seed"] for row in state["runs"]] == [7]


@pytest.mark.parametrize("pile", ["[]", '{"0": 10}', "7"])
def test_the_map_of_an_unreadable_stack_keeps_its_loot_and_the_log_says_it_was_not_checked(world, tmp_path, pile):
    run = played(world, end=False)
    shorten(world, "inventory_json", f'{{"divine": {pile}}}')
    reopen(world, tmp_path)
    assert world.engine.tracker.runs[0].loot == run.loot
    written = (tmp_path / "truediv.log").read_text(encoding="utf-8")
    assert "Mapa aberto" in written and "DataError" in written


@pytest.mark.parametrize("column", ["inventory_json", "loot_json", "manual_loot_json"])
def test_unreadable_stack_is_refused_with_the_expected_message(world, column):
    run = played(world)
    world.engine.store.db.execute("UPDATE inventory_reads SET manual_read_id = 1 WHERE run_seed = 7")
    shorten(world, column, '{"divine": []}')
    before = stored(world)
    with pytest.raises(sqlite3.DataError):
        world.engine.quality.entries(key_of(run))
    for message in ({"cmd": "run_check"}, {"cmd": "run_base_set", "entry": 1, "read_id": 2}, {"cmd": "run_base_reset", "entry": 1}):
        answer = ask(world, **message, started_at=run.started_at.isoformat(), seed=run.seed)
        assert [m["message"] for m in answer if m["type"] == "error"] == [REFUSED]
    assert stored(world) == before


def test_stack_without_its_price_comes_back_unpriced_and_never_zero(caplog):
    stack = stack_from_json([10])
    assert (stack.quantity, stack.unpriced, stack.value) == (10, 10, 0.0)
    assert [lot.unit for lot in stack.lots] == [None], "marcado sem cotação, não um preço 0"
    assert "sem cotação" in caplog.text


def test_what_the_app_writes_is_never_short_and_comes_back_equal(caplog):
    rng = random.Random(7)
    for stack in [random_stack(rng) for _ in range(500)] + [Stack(10, 0), Stack(10, 0.0), Stack(3, 2), Stack(-4, 1.5)]:
        saved = json.loads(json.dumps(stack_json(stack)))
        assert len(saved) >= 2 and stack_from_json(saved) == stack
    assert not caplog.records
