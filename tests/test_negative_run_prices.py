"""A conferência retém a pilha com preço inválido. O histórico não pode somar esse preço."""

import pytest

from history_world import World, freeze
from test_bad_reads import played
from test_engine_prices import build as synthetic_engine  # noqa: F401 - fixture do pytest
from test_engine_prices import clock as clock
from test_run_check import valid
from test_run_damage import ask


@pytest.mark.parametrize("bad,stored_total", [("-1", 1.0), ("null", 2.0), ("Infinity", 2.0)])
def test_invalid_saved_price_does_not_enter_history(synthetic_engine, monkeypatch, bad, stored_total):  # noqa: F811
    freeze(monkeypatch)
    make, _ = synthetic_engine
    world = World(make())
    run = played(world)
    session = world.engine.session_id
    ask(world, cmd="session_new")
    assert world.engine.session_id != session
    raw_loot = f'{{"divine": [1, 2], "chaos": [1, {bad}]}}'
    db = world.engine.store.db
    db.execute("UPDATE inventory_reads SET loot_json = ? WHERE run_seed = ?", (raw_loot, run.seed))
    db.execute("UPDATE runs SET loot_json = ?, quotes_json = NULL, loot_divine = ? WHERE seed = ?",
               (raw_loot, stored_total, run.seed))
    db.commit()
    assert world.send(cmd="run_check", started_at=run.started_at.isoformat(), seed=run.seed)["entries"][0]["loot_divine"] == 2
    [entry] = world.engine.quality.entries((run.started_at.isoformat(), run.seed))
    unpriced = entry.current_loot["chaos"]
    assert (unpriced.quantity, unpriced.unpriced, unpriced.lots[0].unit) == (1, 1, None)

    history = valid(world.history(session))
    shown = [item["loot_divine"] for item in history["runs"] if item["seed"] == run.seed]
    assert shown == []
    assert history["totals"]["unreadable"] == 1 and history["totals"]["confidence"]["level"] == "unknown"
    assert db.execute("SELECT loot_json, loot_divine FROM runs WHERE seed = ?", (run.seed,)).fetchone() == (
        raw_loot, stored_total)
