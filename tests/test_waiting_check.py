"""O "Conferir o lucro" do mapa que espera a volta, com o motor de verdade: o jogador corrige a entrada lida (base à mão ou
célula rotulada) e entra de novo no mesmo mapa. O nível dele fica firme e o estado, "aguardando": a tela não pode dizer
"Lucro firme" (overlay/src/dashboard/runCheck.js, tools/run_check_cases.mjs)."""

from datetime import timedelta

import pytest

from history_world import HIDEOUT, LEAGUES, NOW, World, freeze
from test_engine_resilience import _engine
from test_quality import _frame, _result
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.runs import Stack

BAG = {"divine": Stack(2, 1.0)}


@pytest.fixture
def world(tmp_path, monkeypatch):
    freeze(monkeypatch)
    built = World(_engine(tmp_path))
    built.activate(built.session("A"))
    built.engine.tracker.league = lambda: LEAGUES[0]
    yield built
    built.engine.store.close()


def go(world, area, seed, minutes_ago):
    at = NOW - timedelta(minutes=minutes_ago)
    for event in (AreaGenerated(at, area, seed), AreaLoaded(at, area, seed)):
        world.engine.tracker.feed(event)


def read(world, inventory, minutes_ago, cells=()):
    """Uma leitura pelo caminho do motor: a grade gravada, o tracker e a conferência da volta."""
    engine, at = world.engine, NOW - timedelta(minutes=minutes_ago)
    frame = _frame({cell: 1 + index for index, cell in enumerate(cells)})
    read_id = engine._record_read(frame, _result(list(cells)), inventory, "volta", at)
    engine.tracker.snapshot(inventory, at, ref=read_id)
    engine._after_read(read_id)
    engine._persist()
    return read_id


def key(world):
    run = world.engine.tracker.runs[-1]
    return {"started_at": run.started_at.isoformat(), "seed": run.seed}


def seen(world):
    """(estado, nível, base à mão) do mapa por todo caminho que chega à tela: `history` (a lista e o aberto) e `state`."""
    started, seed = key(world)["started_at"], key(world)["seed"]
    history = world.history("all")
    world.engine.publish(force=True)
    state = world.engine.emitted[-1]
    rows = [*history["runs"], history["totals"]["open"], state["current"], *state["runs"]]
    mine = [row for row in rows if row and (row["started_at"], row["seed"]) == (started, seed)]
    assert len(mine) >= 3
    (found,) = {(row["state"], row["confidence"]["level"], row["confidence"]["manual_base"]) for row in mine}
    return found


def test_map_with_the_base_chosen_by_hand_is_firm_while_it_waits_for_the_next_return(world):
    world.engine.quality.add_read(NOW - timedelta(minutes=50), "passiva", world.engine.session_id, BAG)
    go(world, "MapCrypt", 77, 40)  # o tracker entrou sem base; a leitura da sessão está gravada
    go(world, HIDEOUT, 1, 30)
    read(world, {"divine": Stack(5, 1.0)}, 29)
    assert seen(world) == ("partial", "unknown", False)
    entry = world.send(cmd="run_check", **key(world))["entries"][0]
    world.send(cmd="run_base_set", entry=1, read_id=entry["candidates"][0]["read_id"], **key(world))
    assert seen(world) == ("confirmed", "firm", True)
    go(world, "MapCrypt", 77, 20)  # o mesmo mapa de novo
    assert seen(world) == ("waiting", "firm", True)
    assert [e["manual"] for e in world.send(cmd="run_check", **key(world))["entries"]] == [True]
    go(world, HIDEOUT, 1, 10)  # voltou, e a volta ainda não foi lida
    assert seen(world) == ("waiting", "firm", True)
    read(world, {"divine": Stack(6, 1.0)}, 9)
    assert seen(world)[0] == "confirmed"


def test_map_with_a_labeled_cell_is_firm_while_it_waits_for_the_next_return(world):
    read(world, BAG, 41)
    go(world, "MapCrypt", 77, 40)
    go(world, HIDEOUT, 1, 30)
    read(world, {"divine": Stack(5, 1.0)}, 29, [(1, 3)])
    assert seen(world) == ("confirmed", "unknown", False)
    (cell,) = world.send(cmd="run_check", **key(world))["cells"]
    world.send(cmd="cell_label", id=cell["id"], item_id="divine", quantity=1)
    assert seen(world) == ("confirmed", "firm", False)
    go(world, "MapCrypt", 77, 20)
    assert seen(world) == ("waiting", "firm", False)
    assert [c["status"] for c in world.send(cmd="run_check", **key(world))["cells"]] == ["labeled"]
