"""Liga escolhida ou trocada com a volta de um mapa ainda por ler (F2).

Primeira escolha (nenhuma → A): o mapa foi feito sem liga e a volta é do mesmo personagem. Ela é lida depois
da escolha: as quantidades ficam, sem cotação (o mapa não tinha liga e as cotações em uso já são as de A), e
o lucro fica "?" pela falta de preço, fora da Div/h, nunca 0. O mapa fecha logo depois da leitura.

Troca (A → B): trocar de liga é trocar de personagem, e a bolsa lida depois pode ser a de outro. Nada muda
em relação a antes: a entrada fica marcada, sem loot, e a leitura vira só a base da liga nova.
"""

from datetime import timedelta
import json
import sqlite3

import numpy as np
import pytest

from test_db_locked import Lock, errors, watched

from test_late_read import GH, GW, _engine_at_the_return
from test_league import ALDUR, CHAOS, HIDEOUT, RITES, T0, LeagueEngine, serve, unconfirmed
from truediv.contracts import SnapshotResult
from truediv.engine_guard import COMMAND_BUSY
from truediv.engine_screen import DB_RETRY_SECONDS
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.read_quality import Assessment, Quality
from truediv.runs import Stack


@pytest.fixture
def server(monkeypatch):
    return serve(monkeypatch)


def out_of_the_map(engine, seed=2):
    """Entra no mapa e volta ao Hideout, sem a volta lida ainda (a captura não chegou)."""
    engine.enter(seed)
    engine.clock += timedelta(minutes=5)
    engine.tracker.feed(AreaGenerated(engine.clock, HIDEOUT, 1))
    engine.tracker.feed(AreaLoaded(engine.clock, HIDEOUT, 1))
    assert engine.tracker.pending


def new_prices(engine):
    """O download da liga nova entra antes da volta: o preço dela está à mão e não pode valer para o mapa."""
    engine.download()
    assert engine.catalog.get("chaos").value_divine == CHAOS[engine.league.choice.id]


def assert_kept_without_price(run, quantity):
    assert run.missing_segments == 0  # a entrada foi lida
    assert run.loot["chaos"].quantity == quantity
    assert [lot.unit for lot in run.loot["chaos"].lots] == [None]  # sem cotação, não 0 nem a da liga escolhida
    assert run.loot["chaos"].unpriced == quantity


# Os dois casos
def test_first_choice_with_the_return_still_unread_keeps_the_loot_without_price(tmp_path, server):
    engine = LeagueEngine(tmp_path)
    assert engine.league.choice.id is None
    engine.read(chaos=10)
    out_of_the_map(engine, 1)
    engine.send(cmd="league_set", league=ALDUR)
    new_prices(engine)
    loot = engine.read(chaos=14)
    engine._persist()
    run = engine.tracker.runs[0]
    assert loot["chaos"].quantity == 4 and loot["chaos"].lots[0].unit is None and run.league is None
    assert_kept_without_price(run, 4)
    assert run.ended_at == engine.clock and engine.tracker.current is None  # lida a volta, o mapa sem liga fecha
    assert engine.rows("league, missing_segments") == [(None, 0)]
    stored = json.loads(engine.rows("quotes_json")[0][0])["chaos"]
    assert [lot.get("u") for lot in stored] == [None]

    # A tela e a Div/h: "?" pela falta de preço, nunca um lucro 0 firme, e o mapa fica fora da taxa.
    shown = engine._with_quality(engine.payloads.run(run, 0.0, False))
    assert shown["confidence"]["level"] == "unknown"
    assert "mostly_unpriced" in [reason["code"] for reason in shown["confidence"]["reasons"]]
    stats = engine.tracker.session_stats(engine.clock)
    assert stats["coverage"]["counted"] == 0 and stats["coverage"]["left_out"] == 1
    assert stats["rate_map"] is None and stats["rate_real"] is None

    # A próxima entrada já é da liga escolhida, com a base que a volta deixou e o preço de Aldur.
    engine.enter(2)
    assert engine.leave(chaos=16)["chaos"].lots[0].unit == CHAOS[ALDUR]
    assert engine.tracker.runs[1].league == ALDUR


def test_change_with_the_return_still_unread_marks_the_entry_as_before(tmp_path, server):
    """A → B: a bolsa lida depois da troca pode ser a de outro personagem. A entrada fica marcada, sem loot (o
    comportamento de antes, escolhido pelo dono), e a leitura vira a base da liga nova, sem cotação de Aldur."""
    engine = LeagueEngine(tmp_path)
    engine.send(cmd="league_set", league=ALDUR)
    engine.download()
    engine.play(1, {"chaos": 10}, {"chaos": 20})
    engine.read(chaos=20)
    out_of_the_map(engine)
    engine._return_image = "imagem da volta parcial"
    engine.send(cmd="league_set", league=RITES)
    assert engine._return_image is None and engine.tracker.current is None and not engine.tracker.pending
    new_prices(engine)
    assert engine.read(chaos=25) is None
    engine._persist()
    second = engine.tracker.runs[1]
    assert second.league == ALDUR and second.missing_segments == 1 and second.loot == {}
    assert engine.tracker.last_inventory["chaos"].lots[0].unit == CHAOS[RITES]
    assert engine.rows("league, missing_segments") == [(ALDUR, 0), (ALDUR, 1)]


def test_confirming_the_same_league_with_the_return_still_unread_keeps_the_loot_priced(tmp_path, server):
    """Controle: confirmar a liga em uso não troca nada, e a volta lida depois sai com a cotação dela."""
    engine = unconfirmed(tmp_path)
    engine.download()
    engine.read(chaos=10)
    out_of_the_map(engine, 1)
    engine.send(cmd="league_set", league=ALDUR)
    engine.read(chaos=14)
    engine._persist()
    [run] = engine.tracker.runs
    assert run.missing_segments == 0 and run.loot["chaos"].quantity == 4
    assert [lot.unit for lot in run.loot["chaos"].lots] == [CHAOS[ALDUR]]
    assert run.ended_at is None  # confirmar não fecha nada
    assert engine.rows("league, league_confirmed, missing_segments") == [(ALDUR, 1, 0)]


def test_reentering_the_map_after_the_first_choice_does_not_add_to_the_map_without_league(tmp_path, server):
    """Sem a volta lida, a entrada seguinte no mesmo mapa fecha a pendente marcada, como sem a escolha."""
    engine = LeagueEngine(tmp_path)
    engine.read(chaos=10)
    out_of_the_map(engine, 1)
    engine.send(cmd="league_set", league=ALDUR)
    engine.enter(1)  # voltou ao mapa sem a volta ter sido lida
    run = engine.tracker.runs[0]
    assert run.missing_segments == 1 and run.loot == {}


# Motor de verdade: volta que chega depois, banco travado, sessão nova
def real_engine(tmp_path):
    engine = watched(_engine_at_the_return(tmp_path))  # base de 10 chaos, MapPit, de volta ao Hideout
    assert engine.league.choice.id is None and engine.tracker.pending
    engine.league.set_available([{"id": ALDUR, "name": ALDUR, "fetched_at": None}], T0)
    return engine


def choose(engine, league=ALDUR):
    engine.sent.clear()
    engine.commands.put({"cmd": "league_set", "league": league})
    engine._handle_commands()


def read_the_return(engine, chaos=14):
    engine._snapshot(SnapshotResult(), "volta", {}, 1.0, np.full((GH, GW, 3), 20, np.uint8),
                     Assessment(Quality.COMPLETE), inventory={"chaos": Stack(chaos, 0.1)})


def saved(engine):
    """(sessão, liga, loot, cotações, entradas marcadas, fechado?) de cada mapa gravado."""
    db = sqlite3.connect(engine.store.path)
    try:
        rows = db.execute("SELECT session_id, league, loot_json, quotes_json, missing_segments, ended_at IS NOT NULL "
                          "FROM runs ORDER BY started_at").fetchall()
    finally:
        db.close()
    return [(session, league, {k: v[0] for k, v in json.loads(loot).items()},
             [lot.get("u") for lots in json.loads(quotes or "{}").values() for lot in lots], missing, bool(closed))
            for session, league, loot, quotes, missing, closed in rows]


def test_return_that_arrives_after_the_first_choice_is_read_with_its_partial_image_kept(tmp_path):
    engine = real_engine(tmp_path)
    engine.tracker.return_failed(T0, "inventory_closed")  # a captura falhou: a volta espera uma leitura completa
    engine._return_image = image = object()  # a imagem da volta parcial é a prova dela e vai junto
    choose(engine)
    assert engine.league.choice.id == ALDUR and engine._return_image is image and engine.tracker.pending
    engine._return_image = None
    read_the_return(engine)
    assert saved(engine) == [(engine.session_id, None, {"chaos": 4}, [None], 0, True)]
    assert any(message.get("type") == "loot_revelation" for message in engine.sent)
    engine.store.close()


def test_first_choice_with_the_database_locked_changes_nothing_and_the_return_is_read_later(tmp_path):
    engine = real_engine(tmp_path)
    lock = Lock(tmp_path)
    tracker = engine.tracker
    choose(engine)
    assert errors(engine) == [COMMAND_BUSY]  # recusada antes de mexer: nada muda, nem na memória
    assert engine.league.choice.id is None and engine.tracker is tracker and tracker.pending
    lock.release()
    engine.now += DB_RETRY_SECONDS + 1
    choose(engine)
    assert errors(engine) == [] and engine.league.choice.id == ALDUR and engine.tracker.pending
    assert engine.store.setting("league") == ALDUR  # a escolha está no banco, não só na memória
    lock = Lock(tmp_path)  # a volta chega com o banco travado de novo: espera na memória, e o banco não diz menos
    read_the_return(engine)
    assert engine.tracker.runs[0].loot["chaos"].quantity == 4
    assert engine._unsaved  # o mapa espera o banco na memória, com o que foi lido
    lock.release()
    engine.now += DB_RETRY_SECONDS + 1
    engine._retry_writes()
    assert saved(engine) == [(engine.session_id, None, {"chaos": 4}, [None], 0, True)]
    engine.store.close()


def test_new_session_before_the_return_closes_the_map_marked_and_nothing_enters_the_new_one(tmp_path):
    engine = real_engine(tmp_path)
    old = engine.session_id
    choose(engine)
    engine.commands.put({"cmd": "session_new"})
    engine._handle_commands()
    assert engine.session_id != old and not engine.tracker.pending
    read_the_return(engine)
    assert engine.tracker.runs == [] and engine.tracker.last_inventory["chaos"].quantity == 14  # só a base
    assert saved(engine) == [(old, None, {}, [], 1, True)]
    engine.store.close()
