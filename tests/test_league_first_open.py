"""Liga inicial (frente 2 de 30/11): PC novo não sugere liga nenhuma, confirmar exige a lista do servidor e o
motor diz por que a lista falta, em vez de inventar. O motor de teste é o de test_league.py."""

from datetime import timedelta
import json
from urllib.error import HTTPError, URLError

import pytest
import test_league
from test_league import ALDUR, NOW, RITES, T0, LeagueEngine, seed_legacy_cache, serve, write_catalog
from test_quote_expiry import row, write
from truediv import feed_http, quote_age
from truediv.costs import CostLine, RunCost
from truediv.league import (BY_PLAYER, LIST_CACHED, LIST_EMPTY, LIST_OK, LIST_UNAVAILABLE, LIST_WAITING, LeagueDesk,
                            LeagueError)
from truediv.price_client import LeagueIndexClient
from truediv.price_feed import PoeNinja
from truediv.quotes import Lot, Stack
from truediv.runs import Run
from truediv.store import RunStore

ENDED = "Dawn of the Hunt"  # a liga do catálogo embutido, que já acabou


@pytest.fixture
def server(monkeypatch):
    return serve(monkeypatch)


def offline(monkeypatch):
    def refuse(request, timeout):
        raise URLError("sem rede")

    monkeypatch.setattr(feed_http, "urlopen", refuse)


def legacy(tmp_path, league=ALDUR, **options):
    """Motor de quem já usava o app (modo automático antigo): liga em uso sem confirmação."""
    seed_legacy_cache(write_catalog(tmp_path / "cache"), league)
    return LeagueEngine(tmp_path, **options)


@pytest.mark.parametrize("bundled", [ALDUR, ENDED])
def test_new_pc_does_not_suggest_the_league_of_the_bundled_catalog(tmp_path, server, monkeypatch, bundled):
    """Nem a que ainda existe nem a que acabou: a liga do catálogo é a de quem o gerou."""
    original = write_catalog
    monkeypatch.setattr(test_league, "write_catalog", lambda cache: original(cache, bundled))
    engine = LeagueEngine(tmp_path)
    state = engine._league_state()
    assert (state["id"], state["name"], state["confirmed"], state["can_confirm"]) == (None, None, False, False)
    assert [row["id"] for row in state["available"]] == [RITES, ALDUR] and state["list"] == LIST_OK
    assert engine.league.tag() == (None, False) and engine.store.setting("league") is None
    assert engine.feed.league is None and not any("prices.json" in url for url in server.asked)
    assert engine.prices.status()["quotes"]["state"] == "no_league" and engine.prices.status()["ninja_at"] is None
    assert all(engine.catalog.quote(key).value is None for key in ("chaos", "junk"))  # nem o preço do catálogo dela
    assert state["unconfirmed_maps"] == 0 and LeagueEngine(tmp_path).league.choice.id is None  # reabrir não muda

    [notice] = engine.send(cmd="league_set", league=RITES)  # o jogador escolhe: aí vale
    assert notice["type"] == "notice" and engine.league.tag() == (RITES, True)
    engine.prices.tick(in_map=False)
    assert engine.catalog.get("chaos").value_divine == test_league.CHAOS[RITES]
    assert LeagueEngine(tmp_path).league.choice.chosen_by == BY_PLAYER


def test_maps_of_a_new_pc_before_choosing_have_no_league_and_no_price(tmp_path, server):
    engine = LeagueEngine(tmp_path)
    engine.play(1, {"chaos": 1}, {"chaos": 5})
    assert engine.rows("league, league_confirmed, loot_divine") == [(None, 0, 0.0)]
    assert engine.tracker.runs[0].loot["chaos"].unpriced == 4
    engine.tracker.runs[0].ended_at = T0
    assert engine._league_state()["unconfirmed_maps"] == 0  # não há liga a confirmar nesses mapas
    engine.send(cmd="league_set", league=ALDUR)
    engine.prices.tick(in_map=False)
    engine.play(2, {"chaos": 5}, {"chaos": 6})
    assert engine.rows("league, league_confirmed") == [(None, 0), (ALDUR, 1)]
    assert engine.tracker.runs[0].loot["chaos"].unpriced == 4  # escolher depois não reavalia o que já foi gravado


# ---- Mapa sem liga escolhida nunca é firme
@pytest.fixture
def unchosen(tmp_path, server, monkeypatch):
    """Motor de PC novo, com catálogo em dia, no relógio do próprio motor de teste."""
    monkeypatch.setattr(test_league, "write_catalog", lambda cache: write(
        cache, [row("divine", 1.0), row("chaos", 0.13)], ALDUR, T0) and cache)
    engine = LeagueEngine(tmp_path)
    monkeypatch.setattr(quote_age, "now", lambda: engine.clock)
    return engine


def seal(engine, run):
    found = engine._with_quality(engine.payloads.run(run, 0.0, run is engine.tracker.current))["confidence"]
    return found["level"], [reason["code"] for reason in found["reasons"]]


OPEN = ("approx", ["league_unconfirmed"])


def test_no_map_made_without_a_league_is_firm(unchosen, monkeypatch):
    """Loot vazio, só custo digitado, tudo marcado "não foi drop", só Divines e a volta parcial resolvida pela
    passiva (pilha sem procedência): nada do loot decide, o mapa foi feito sem liga."""
    engine = unchosen
    engine.play(1, {"divine": 3}, {"divine": 3})
    cost = RunCost("profile", [CostLine("Taxa", 1.0, 0.5, None, "manual")], "Farm", 1)
    engine.tracker.pricing = lambda: cost
    engine.play(2, {"divine": 3}, {"divine": 3})
    engine.play(3, {"divine": 3}, {"divine": 5})
    engine.play(4, {"divine": 5}, {"divine": 8})
    engine.send(cmd="loot_exclude", started_at=engine.tracker.runs[3].started_at.isoformat(), seed=4, item_id="divine")
    engine.play(5, {"divine": 8}, {"divine": 9})
    engine.tracker.runs[4].loot = {"divine": Stack(1, 1.0)}
    runs = engine.tracker.runs
    assert [round(run.loot_divine, 3) for run in runs] == [0.0, 0.0, 2.0, 0.0, 1.0] and runs[1].cost_divine == 0.5
    assert [seal(engine, run) for run in runs] == [OPEN] * 5
    assert engine._runs_confidence(runs)["maps"] == {"firm": 0, "approx": 5, "unknown": 0}
    engine._persist()
    [history] = engine.send(cmd="history", range="all", session="all")
    assert {run["confidence"]["level"] for run in history["runs"]} == {"approx"}
    # Escolher a liga depois não firma o que foi feito sem ela, nem depois de reabrir.
    engine.send(cmd="league_set", league=ALDUR)
    engine.prices.tick(in_map=False)
    engine.play(6, {"divine": 9}, {"divine": 10})
    assert [seal(engine, run)[0] for run in engine.tracker.runs] == ["approx"] * 5 + ["firm"]
    [history] = engine.send(cmd="history", range="all", session="all")
    assert [run["confidence"]["level"] for run in history["runs"]] == ["firm"] + ["approx"] * 5
    assert LeagueDesk(engine.store).unchosen(None, engine.tracker.runs[0].started_at.isoformat())


def test_map_from_before_the_league_was_recorded_keeps_its_seal(unchosen, tmp_path):
    """Sem liga e de antes do registro dela: não se sabe, e nada é inventado, nem com uma pilha nomeada depois."""
    engine = unchosen
    old = Run(1, "MapPit", 900, T0 - timedelta(days=20), T0 - timedelta(days=20) + timedelta(minutes=5), map_seconds=300,
              loot={"divine": Stack(2, 1.0, (Lot(2, 1.0, "ninja"),)), "chaos": Stack(3, 0.1)})
    engine.store.save(old, engine.session_id)
    assert engine.league.open_since is None and seal(engine, old) == ("firm", [])
    engine.play(1, {"divine": 1}, {"divine": 2})  # agora há mapas sem liga escolhida: só os de agora em diante
    assert seal(engine, engine.tracker.runs[-1]) == OPEN and seal(engine, old) == ("firm", [])
    assert engine.store.setting("league_open_since") == (engine.tracker.runs[-1].started_at - timedelta(days=1)).isoformat()


def test_clock_that_goes_back_never_makes_a_map_without_a_league_firm(unchosen):
    engine = unchosen
    engine.play(1, {"divine": 1}, {"divine": 2})
    since = engine.league.open_since
    engine.play(2, {"divine": 2}, {"divine": 3})
    assert engine.league.open_since == since  # o relógio andou para a frente: vale o primeiro
    engine.clock -= timedelta(days=400)
    engine.play(3, {"divine": 3}, {"divine": 4})
    assert engine.league.open_since < since and [seal(engine, run) for run in engine.tracker.runs] == [OPEN] * 3


@pytest.mark.parametrize("saved", ["", "ontem", "2026-13-40", "7"])
def test_unreadable_mark_is_written_again(unchosen, saved):
    unchosen.store.set_setting("league_open_since", saved)
    desk = LeagueDesk(unchosen.store)
    assert desk.open_since is None and not desk.unchosen(None, T0.isoformat())
    assert desk.tag() == (None, False) and desk.unchosen(None, T0.isoformat())
    assert not desk.unchosen(ALDUR, T0.isoformat()) and not desk.unchosen(None, "sem data")


def test_choosing_a_league_calls_the_readers_to_forget(unchosen):
    forgot = []
    unchosen._forget_readings = lambda: forgot.append(unchosen.catalog.snapshot().league)
    unchosen.send(cmd="league_set", league=ALDUR)  # nenhuma → uma, já com as cotações da nova
    unchosen.send(cmd="league_set", league=ALDUR)  # confirmar a mesma não apaga nada
    unchosen.send(cmd="league_set", league=RITES)
    assert forgot == [ALDUR, RITES]


def test_confirming_a_league_that_ended_keeps_the_mark(tmp_path, server):
    """Confirmar sem ler (o botão da faixa) uma liga que saiu da lista só tirava a marca de "não confirmada"."""
    server.leagues = [RITES]
    engine = legacy(tmp_path, ALDUR)
    state = engine._league_state()
    assert (state["id"], state["listed"], state["can_confirm"]) == (ALDUR, False, False)
    [error] = engine.send(cmd="league_set", league=ALDUR, include_session=True)
    assert error["type"] == "error" and "lista" in error["message"]
    assert engine.league.tag() == (ALDUR, False) and engine.store.setting("league_chosen_by") is None
    engine.play(1, {"chaos": 1}, {"chaos": 3})
    assert engine.rows("league, league_confirmed") == [(ALDUR, 0)]


@pytest.mark.parametrize("message", [{}, {"league": None}, {"league": ""}, {"league": True}, {"league": [ALDUR]},
                                     {"league": "auto"}, {"league": {"id": ALDUR}}])
def test_confirming_without_naming_the_league_keeps_the_mark(tmp_path, server, message):
    engine = legacy(tmp_path)
    assert engine._league_state()["can_confirm"] is True
    [error] = engine.send(cmd="league_set", include_session=True, **message)
    assert error["type"] == "error" and engine.league.tag() == (ALDUR, False)
    assert engine.send(cmd="league_set", league=ALDUR)[0]["type"] == "notice"
    assert engine.league.tag() == (ALDUR, True) and engine._league_state()["can_confirm"] is False


def test_confirmed_league_stays_confirmed_without_the_list(tmp_path, server, monkeypatch):
    engine = legacy(tmp_path)
    engine.send(cmd="league_set", league=ALDUR)
    engine.league.set_available([], T0)  # o servidor passou a responder sem nenhuma liga
    assert engine.send(cmd="league_set", league=ALDUR)[0]["type"] == "notice"  # repetir não muda nada
    assert engine.league.tag() == (ALDUR, True)
    assert engine.send(cmd="league_set", league=RITES)[0]["type"] == "error"


# ---- A lista que falta
def test_list_states_tell_why_there_is_nothing_to_choose(tmp_path, monkeypatch):
    store = RunStore(tmp_path / "t.db")
    desk = LeagueDesk(store)
    assert (desk.list_state(False), desk.list_state(True)) == (LIST_WAITING, LIST_UNAVAILABLE)
    with pytest.raises(LeagueError, match="não chegou"):
        desk.choose(ALDUR, T0)
    desk.set_available([], T0)
    assert desk.list_state(True) == LIST_EMPTY and desk.state()["listed"] is None
    with pytest.raises(LeagueError, match="não chegou"):
        desk.choose(ALDUR, T0)
    desk.set_available([{"id": ALDUR, "name": ALDUR, "fetched_at": None}], None)
    assert desk.list_state(True) == LIST_CACHED
    with pytest.raises(LeagueError, match="não está na lista"):
        desk.choose(RITES, T0)
    desk.set_available([{"id": ALDUR, "name": ALDUR, "fetched_at": None}], T0)
    assert desk.list_state(True) == LIST_OK and desk.choose(ALDUR, T0).confirmed
    store.close()


@pytest.mark.parametrize("failure", ["network", 404, 503, 500, "html", "shape", "empty"])
def test_server_down_or_empty_list_invents_nothing(tmp_path, monkeypatch, failure):
    def answer(request, timeout):
        if failure == "network":
            raise URLError("sem rede")
        if isinstance(failure, int):
            raise HTTPError(request.full_url, failure, "x", {}, None)
        if failure == "html":
            return _Raw(b"<html>502</html>")
        if failure == "shape":
            return _Raw(json.dumps({"schema_version": 1, "leagues": [{"id": "auto"}]}).encode())
        return _Raw(json.dumps({"schema_version": 1, "leagues": []}).encode())

    monkeypatch.setattr(feed_http, "urlopen", answer)
    engine = LeagueEngine(tmp_path)
    state = engine._league_state()
    assert (state["id"], state["available"], state["listed"], state["can_confirm"]) == (None, [], None, False)
    assert state["list"] == (LIST_EMPTY if failure == "empty" else LIST_UNAVAILABLE)
    for league in (ALDUR, RITES):
        [error] = engine.send(cmd="league_set", league=league)
        assert error["type"] == "error" and "lista de ligas" in error["message"]
    assert engine.league.tag() == (None, False) and engine.store.setting("league") is None


class _Raw(test_league.Response):
    def __init__(self, body):
        super().__init__({})
        self.seek(0)
        self.truncate()
        self.write(body)
        self.seek(0)


def test_list_in_disk_is_enough_to_choose_and_is_said_to_be_old(tmp_path, server, monkeypatch):
    LeagueEngine(tmp_path)  # a lista chegou uma vez e ficou em disco
    offline(monkeypatch)
    engine = LeagueEngine(tmp_path, listed=False)
    state = engine._league_state()
    assert state["list"] == LIST_CACHED and state["available_at"] is None
    assert engine.send(cmd="league_set", league=RITES)[0]["type"] == "notice" and engine.league.tag() == (RITES, True)
    engine.price_feed = None  # modo sem rede: não há pedido em andamento para esperar
    engine.league.set_available([], None)
    assert engine._league_state()["list"] == LIST_UNAVAILABLE


def test_waiting_for_the_first_answer_is_not_the_same_as_unavailable(tmp_path, server):
    engine = LeagueEngine(tmp_path, listed=False)
    assert engine._league_state()["list"] == LIST_WAITING
    engine.index.fetch()
    engine._league_tick()
    assert engine._league_state()["list"] == LIST_OK


def test_failed_list_is_asked_again_in_a_minute_instead_of_fifteen(tmp_path, monkeypatch):
    offline(monkeypatch)
    index = LeagueIndexClient(test_league.URL, tmp_path)
    assert index.pause() == 900
    assert index.fetch() == "failed" and index.pause() == 60
    serve(monkeypatch)
    assert index.fetch() == "updated" and index.pause() == 900


def test_source_without_leagues_never_publishes_an_empty_list():
    """Servidor: a poe.ninja sem ligas é erro (o índice anterior fica), não uma lista vazia publicada."""
    for listed in ([], {}, [{"name": "sem id"}], [{"id": "  "}], "x"):
        source = PoeNinja("truediv-test")
        source.fetch = lambda route, listed=listed: (listed, NOW.isoformat())
        with pytest.raises(ValueError, match="ligas"):
            source.leagues()


# ---- Banco que não grava: a liga e as cotações trocam juntas, ou nenhuma
def in_use(engine):
    return engine.league.choice.id, engine.feed.league, engine.catalog.snapshot().league


@pytest.mark.parametrize("broken", [
    "PRAGMA query_only = ON",  # somente leitura
    "CREATE TRIGGER t BEFORE INSERT ON settings WHEN NEW.key = 'league_chosen_at' BEGIN SELECT RAISE(ABORT, 'cheio'); END"])
def test_league_that_could_not_be_saved_is_not_in_use(tmp_path, server, broken):
    """A liga nova ficava na memória, confirmada, com as cotações da antiga: os mapas saíam com preço de outra liga."""
    engine = LeagueEngine(tmp_path)
    engine.send(cmd="league_set", league=ALDUR)
    engine.download()
    engine.store.db.execute(broken)
    [answer] = engine.send(cmd="league_set", league=RITES)
    assert answer["type"] == "error" and in_use(engine) == (ALDUR, ALDUR, ALDUR) and engine.league.tag() == (ALDUR, True)
    engine.store.db.execute("PRAGMA query_only = OFF")
    assert (engine.store.setting("league"), engine.store.setting("league_chosen_by")) == (ALDUR, BY_PLAYER)
    engine.play(1, {"chaos": 1}, {"chaos": 3})
    assert engine.rows("league, loot_divine") == [(ALDUR, pytest.approx(2 * test_league.CHAOS[ALDUR]))]
    engine.store.db.execute("DROP TRIGGER IF EXISTS t")
    assert engine.send(cmd="league_set", league=RITES)[0]["type"] == "notice" and in_use(engine) == (RITES,) * 3


def test_first_league_that_could_not_be_saved_leaves_none_in_use(tmp_path, server):
    engine = LeagueEngine(tmp_path)
    engine.store.db.execute("PRAGMA query_only = ON")
    assert engine.send(cmd="league_set", league=RITES)[0]["type"] == "error"
    assert engine.league.tag() == (None, False) and engine.feed.league is None
    assert engine.catalog.quote("chaos").value is None


def test_map_that_could_not_be_saved_does_not_leave_the_switch_in_the_middle(tmp_path, server):
    engine = LeagueEngine(tmp_path)
    engine.send(cmd="league_set", league=ALDUR)
    engine.download()
    engine.read(chaos=5)
    engine.enter(1)
    engine.store.db.execute("CREATE TRIGGER t BEFORE INSERT ON runs BEGIN SELECT RAISE(ABORT, 'cheio'); END")
    assert engine.send(cmd="league_set", league=RITES)[0]["type"] == "error"
    assert in_use(engine) == (RITES,) * 3 and engine.store.setting("league") == RITES
    tracker = engine.tracker  # nem mapa aberto nem base da liga anterior: o inventário dela viraria loot da nova
    assert tracker.current is None and tracker.last_inventory is None and tracker.runs[0].ended_at is not None
    engine.store.db.execute("DROP TRIGGER t")
    engine.download()
    engine.leave(chaos=1)  # de volta ao Hideout: dentro do mapa a leitura não é base
    engine.play(2, {"chaos": 1}, {"chaos": 2})
    assert engine.rows("league, loot_divine") == [(ALDUR, 0.0), (RITES, pytest.approx(test_league.CHAOS[RITES]))]


def test_mark_of_the_map_without_a_league_is_saved_later_if_the_bank_refuses(unchosen):
    engine = unchosen
    engine.store.db.execute("PRAGMA query_only = ON")
    assert engine.league.tag() == (None, False)  # o mapa começa do mesmo jeito
    since = engine.league.open_since
    assert since is not None and engine.store.setting("league_open_since") is None
    engine.store.db.execute("PRAGMA query_only = OFF")
    engine.clock += timedelta(hours=1)
    engine.league.tag()
    assert engine.store.setting("league_open_since") == since.isoformat()
