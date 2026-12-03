"""Linha estragada no banco (truediv/run_check.py): o campo secundário que não se lê fica neutro e o mapa segue no lucro,
marcado; nada derruba as respostas, e nada do que está gravado é substituído."""

from datetime import timedelta
import json
import logging
import math
import sqlite3

import pytest

from history_world import World, csv_sum, freeze, naive_sum, same, screen
from test_engine_resilience import _engine
from test_run_check import BLOB, NOT_UTF8, poison, rows_in_db, two_sessions, valid
from truediv import history_cache, run_check
from truediv.costs import RunCost
from truediv.quality_store import EntryRead, BaseKind
from truediv.quotes import stamped
from truediv.run_check import BadText
from truediv.store import RunStore

DEEP = "[" * 100_000
# (coluna, valor gravado): o mapa continua no lucro, com o campo neutro e o selo "~".
DAMAGE = [
    ("consumed_json", '{"exalted": [1, Infinity]}'), ("consumed_json", "{"), ("consumed_json", "[]"), ("consumed_json", '{"a": [1]}'),
    ("consumed_json", DEEP), ("consumed_json", NOT_UTF8), ("consumed_json", BLOB),
    ("loading_seconds", math.inf), ("loading_seconds", "dez"), ("death_seconds", -math.inf), ("death_seconds", BLOB),
    ("stale_entries_json", '{"a": 1}'), ("stale_entries_json", "{"), ("stale_entries_json", "5"), ("stale_entries_json", NOT_UTF8),
    ("hideout_seconds", math.inf), ("hideout_seconds", "x"), ("deaths", 9e999), ("deaths", "x"), ("deaths", NOT_UTF8),
    ("entries", 9e999), ("entries", BLOB), ("area_level", "abc"), ("area_level", 9e999), ("area_level", BLOB),
    ("league", BLOB), ("league", NOT_UTF8), ("league_confirmed", "x"), ("area", BLOB), ("area", NOT_UTF8),
    ("excluded_json", ""), ("excluded_json", "{"), ("excluded_json", "{}"), ("excluded_json", "[5]"), ("excluded_json", NOT_UTF8),
    ("excluded_json", DEEP), ("excluded_json", "null"), ("consumed_json", "null"), ("stale_entries_json", "null"),
    # BLOB com texto bom dentro: o Python receberia bytes no lugar do texto
    ("area", b"MapPit"), ("league", b"Runes of Aldur"), ("consumed_json", b"{}"), ("stale_entries_json", b"[]"), ("excluded_json", b"[]"),
    # JSON que se leria com os bytes ruins trocados: o texto trocado não vale como o original
    ("consumed_json", bytearray(b'{"a\xff": [1, 1]}')), ("excluded_json", bytearray(b'["\xff"]')),
]
IDS = [f"{index}-{column}={value!r}"[:40] for index, (column, value) in enumerate(DAMAGE)]


@pytest.fixture
def world(tmp_path, monkeypatch):
    freeze(monkeypatch)
    built = World(_engine(tmp_path))
    yield built
    built.engine.store.close()


def everything(world: World, sessions) -> None:
    """Tudo o que a tela pede responde, e responde com JSON de verdade."""
    for scope in (*sessions, "all"):
        for period in ("today", "all"):
            valid(world.history(scope, period))
        for league in ("Runes of Aldur", "unknown"):
            valid(world.send(cmd="stats", session=scope, league=league))
            valid(world.send(cmd="map_drops", session=scope, range="all", league=league))
    for session in sessions:
        valid(world.send(cmd="session_receipt", session=session))
        valid(world.send(cmd="session_csv", session=session))
    valid({"rows": world.engine.sessions.list()})
    world.engine.publish(force=True)
    valid(world.engine.emitted[-1])


def raw(world: World, column: str) -> list[tuple]:
    """Os bytes de uma coluna em todos os mapas."""
    return world.engine.store.db.execute(f"SELECT rowid, typeof({column}), CAST({column} AS BLOB) FROM runs ORDER BY rowid").fetchall()


def ask(world: World, **message) -> list[dict]:
    world.engine.emitted.clear()
    world.engine.commands.put(message)
    world.engine._handle_commands()
    return world.engine.emitted


@pytest.mark.parametrize("column,value", DAMAGE, ids=IDS)
@pytest.mark.parametrize("where", ["ativa", "fora da lista"])
def test_secondary_field_stays_neutral_and_the_map_stays_in_the_profit(world, caplog, monkeypatch, column, value, where):
    monkeypatch.setattr(history_cache, "HISTORY_LIMIT", 3)
    caplog.set_level(logging.WARNING)
    first, second = two_sessions(world)
    owner, victim = world.maps[8] if where == "ativa" else world.maps[0]
    poison(world, victim, column, value)
    before = rows_in_db(world)
    world.activate(second)
    everything(world, (first, second))
    for scope in (first, second, "all"):
        expected = naive_sum(world.chosen(scope))  # a conta de antes do estrago: o lucro não muda
        shown = screen(world.history(scope))
        if column == "deaths" and scope in (owner, "all") and where != "ativa":
            expected["deaths"] -= 1  # as mortes do mapa é que não se sabem (na ativa a régua já vem do tracker)
        assert same(shown, expected), (scope, shown, expected)
        assert world.history(scope)["totals"]["unreadable"] == 0
        level = world.history(scope)["totals"]["confidence"]
        assert (level["level"] == "firm") is (scope not in (owner, "all")), level
        if scope != "all":
            receipt = world.send(cmd="session_receipt", session=scope)
            assert receipt["profit_divine"] == pytest.approx(expected["profit"]) and receipt["maps"] == expected["maps"]
            assert receipt["confidence"]["level"] == ("approx" if scope == owner else "firm")
            assert csv_sum(world.send(cmd="session_csv", session=scope))["profit"] == pytest.approx(expected["profit"], abs=1e-5)
    marked = [run for run in world.engine._history_runs(None, owner) if run["damaged"]]
    assert [(run["seed"], run["confidence"]["level"]) for run in marked] == [(victim.seed, "approx")]
    codes = {reason["code"] for reason in marked[0]["confidence"]["reasons"]}
    assert "damaged" in codes and isinstance(marked[0]["name"], str) and marked[0]["name"]
    listed = {row["id"]: row for row in world.engine.sessions.list()}[owner]
    assert (listed["unreadable"], sum(row["maps"] for row in listed["leagues"])) == (0, listed["maps"])
    if column == "league":  # sem liga que se leia, o mapa é dos "não registrada", em toda parte
        assert {row["league"] for row in listed["leagues"]} == {"Runes of Aldur", None}
        stats = world.send(cmd="stats", session=owner, league="unknown")["periods"]["all"]
        assert sum(row["runs"] for row in stats["by_map"]) == 1
    assert rows_in_db(world) == before, "ler não regrava nada"
    lines = [record.getMessage() for record in caplog.records if "campo ilegível" in record.getMessage()]
    assert len(lines) == 1 and column in lines[0], "uma linha no log, com o nome do campo e sem o conteúdo"


@pytest.mark.parametrize("column,value", [case for case in DAMAGE if case[0] != "area"], ids=[i for i, c in zip(IDS, DAMAGE) if c[0] != "area"])
def test_saving_the_map_does_not_write_the_neutral_value_over_the_original(world, column, value):
    """O mapa do tracker é regravado a toda hora (o último, ao abrir outro): o neutro nunca vai por cima do que está lá."""
    _, second = two_sessions(world)
    poison(world, world.maps[-1][1], column, value)
    before = raw(world, column)
    world.activate(second)
    run = world.engine.tracker.runs[-1]
    world.engine.store.save(run, second)
    world.engine._persist()
    assert raw(world, column) == before, "gravar o mapa sem mudar nada deixa os bytes como estavam"
    run.deaths, run.map_seconds = run.deaths + 1, run.map_seconds + 1  # o que mudou no mapa é gravado
    world.engine.store.save(run, second)
    assert (raw(world, column) == before) is (column != "deaths")
    assert world.engine.store.db.execute("SELECT deaths, map_seconds FROM runs WHERE seed = ?", (run.seed,)).fetchone() == (
        run.deaths, run.map_seconds)
    world.activate(second)
    assert world.engine.tracker.runs[-1].damaged is (column != "deaths")


def test_real_change_replaces_the_unreadable_field(world):
    _, second = two_sessions(world)
    victim = world.maps[-1][1]
    poison(world, victim, "excluded_json", "{")
    world.activate(second)
    victim = world.maps[-1][1]
    key = {"started_at": victim.started_at.isoformat(), "seed": victim.seed}
    world.send(cmd="loot_exclude", item_id="divine", **key)
    row = world.engine.store.db.execute("SELECT excluded_json, loot_divine FROM runs WHERE seed = ?", (victim.seed,)).fetchone()
    assert row == ('["divine"]', 0.0)


@pytest.mark.parametrize("value", ["", "{", "[5]", NOT_UTF8])
def test_excluded_that_can_change_the_loot_is_money(world, value):
    """Com um item fora do loot gravado, não se sabe qual era: o mapa sai da soma. Sem diferença, é só um campo neutro."""
    first, second = two_sessions(world)
    victim = world.maps[1][1]
    victim.loot = {"divine": stamped(2, 1.0, "ninja"), "chaos": stamped(1, 5.0, "ninja")}
    victim.excluded = ["chaos"]
    world.engine.store.save(victim, first)
    poison(world, victim, "excluded_json", value)
    world.activate(second)
    totals = world.history(first)["totals"]
    assert (totals["unreadable"], totals["runs"], totals["confidence"]["level"]) == (1, 3, "unknown")
    victim.excluded = []
    world.engine.store.save(victim, first)
    poison(world, victim, "excluded_json", value)
    totals = world.history(first)["totals"]
    assert (totals["unreadable"], totals["runs"], totals["confidence"]["level"]) == (0, 4, "approx")
    assert totals["gross_divine"] == pytest.approx(3 + 7)


def test_unread_entries_that_do_not_read_leave_the_map_partial(world):
    first, second = two_sessions(world)
    for index, value in ((1, "x"), (2, math.inf), (7, NOT_UTF8)):
        poison(world, world.maps[index][1], "missing_segments", value)
    world.activate(second)
    everything(world, (first, second))
    for scope, partial in ((first, 2), (second, 1)):
        totals = world.history(scope)["totals"]
        assert totals["coverage"]["partial"] == partial and totals["confidence"]["level"] == "unknown"
        assert same(screen(world.history(scope)), naive_sum(world.chosen(scope)))
        assert world.send(cmd="session_receipt", session=scope)["coverage"]["partial"] == partial


# A1: texto que não é UTF-8, em qualquer coluna, na sessão ativa ou em outra
@pytest.mark.parametrize("column", run_check.COLUMNS)
@pytest.mark.parametrize("where", ["ativa", "outra"])
def test_text_that_is_not_utf8_takes_nothing_down(world, column, where):
    first, second = two_sessions(world)
    index = 7 if where == "ativa" else 1
    poison(world, world.maps[index][1], column, NOT_UTF8 if column != "seed" else "texto")
    before = raw(world, column)[index]
    world.activate(second)
    everything(world, (first, second))
    for message in ({"cmd": "session_new"}, {"cmd": "session_activate", "id": first}, {"cmd": "session_activate", "id": second},
                    {"cmd": "session_forget_preview", "id": first}):
        assert not [m for m in ask(world, **message) if m["type"] == "error"], message
    assert raw(world, column)[index] == before, "nada foi substituído no banco"


def test_app_opens_on_text_that_is_not_utf8_and_does_not_rewrite_the_cost(world, tmp_path):
    """A conferência dos custos na abertura regrava custo com número inválido: nunca a partir de texto trocado."""
    _, second = two_sessions(world)
    raw = b'{"total": Infinity, "lines": [{"label": "\xff\xfe", "quantity": 1, "unit_divine": Infinity}]}'
    poison(world, world.maps[1][1], "cost_json", bytearray(raw))
    world.activate(second)
    world.engine.store.close()
    reopened = _engine(tmp_path)
    assert reopened.store.db.execute("SELECT CAST(cost_json AS BLOB) FROM runs WHERE cost_json LIKE '%Infinity%'").fetchall() == [(raw,)]
    reopened.store.close()


@pytest.mark.parametrize("text", ["", "Ação", "poe2 \U0001f600", "a\x00b", "� já estava", "ÿþ", " "])
def test_good_text_reads_the_same_as_without_the_factory(tmp_path, text):
    store = RunStore(tmp_path / "db.sqlite")
    store.set_setting("nome", text)
    found = store.setting("nome")
    plain = sqlite3.connect(tmp_path / "db.sqlite").execute("SELECT value FROM settings WHERE key = 'nome'").fetchone()[0]
    assert found == plain == text and type(found) is str
    store.close()


def test_replaced_text_never_goes_back_to_the_database(tmp_path):
    store = RunStore(tmp_path / "db.sqlite")
    raw = b'{"1:T\xff": 3}'
    store.db.execute("INSERT INTO settings VALUES ('tablet_uses', CAST(? AS TEXT))", (raw,))
    store.db.execute("INSERT INTO cost_profiles (name, profile_json) VALUES ('x', CAST(? AS TEXT))", (b'{"name": "\xff", "components": []}',))
    with pytest.raises(sqlite3.DataError):
        store.setting("tablet_uses")  # ler, somar um uso e regravar trocaria os bytes do original
    profile, = store.profiles()
    assert profile["invalid"] is True and profile["components"] == [], "o editor não recebe texto trocado para salvar"
    assert isinstance(store.db.execute("SELECT value FROM settings").fetchone()[0], BadText)
    store.close()


# A2: o conjunto inteiro estragado e o overlay
def test_set_with_only_broken_maps_is_unknown_and_not_empty(world):
    first, second = two_sessions(world)
    for _, run in world.maps[:4]:
        poison(world, run, "loot_json", "{")
    world.activate(first)
    world.engine.publish(force=True)
    state = world.engine.emitted[-1]
    receipt = world.send(cmd="session_receipt", session=first)
    totals = world.history(first)["totals"]
    for mark in (state["confidence"], receipt["confidence"], totals["confidence"]):
        assert (mark["level"], mark["firm_share"], mark["reasons"]) == ("unknown", None, [{"code": "unreadable", "count": 4}])
    assert state["session"]["unreadable"] == receipt["unreadable"] == totals["unreadable"] == 4
    assert (state["session"]["runs"], receipt["maps"], totals["runs"]) == (0, 0, 0)


def test_unreadable_count_of_the_overlay_follows_the_session(world):
    first, second = two_sessions(world)
    poison(world, world.maps[1][1], "loot_json", "{")

    def shown():
        world.engine.publish(force=True)
        return world.engine.emitted[-1]["session"]["unreadable"], world.engine.emitted[-1]["confidence"]

    world.activate(first)
    assert shown()[0] == 1
    tracker = world.engine._fresh_tracker()  # troca de liga no meio: a sessão é a mesma
    assert tracker.unreadable == 1
    ask(world, cmd="session_new")
    assert shown() == (0, None)
    ask(world, cmd="session_activate", id=second)
    assert shown()[0] == 0
    ask(world, cmd="session_activate", id=first)
    assert shown()[0] == 1


# A3: o número ao lado da exclusão é o do que sai
@pytest.mark.parametrize("broken", [0, 1, 4])
def test_delete_confirmation_counts_every_map_that_goes_away(world, broken):
    first, second = two_sessions(world)
    for _, run in world.maps[:broken]:
        poison(world, run, "loot_json", "{")
    world.activate(second)
    listed = {row["id"]: row for row in world.engine.sessions.list()}[first]
    preview = [m for m in ask(world, cmd="session_forget_preview", id=first) if m["type"] == "session_forget_preview"][-1]
    assert (listed["maps"], listed["unreadable"], preview["maps"], preview["runs"]) == (4, broken, 4, 4)
    ask(world, cmd="session_delete", id=first, confirm=True, protected=True, mark=world.engine._forget_preview(first)["mark"])
    gone = 10 - world.engine.store.db.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
    assert gone == listed["maps"] == preview["maps"]


def test_session_with_only_broken_maps_is_not_compared(world):
    first, second = two_sessions(world)
    for _, run in world.maps[:4]:
        poison(world, run, "loot_json", "{")
    for _, run in world.maps[4:]:
        poison(world, run, "league", None)  # sem liga registrada: compara com as outras que também não têm nenhuma
    assert world.send(cmd="session_receipt", session=second)["compare"]["sessions"] == 0


def test_map_saved_without_a_time_zone_counts_in_the_period(world):
    """Data sem fuso é hora local: a linha do período compara instantes, e a estatística não para por causa dela."""
    _, second = two_sessions(world)
    poison(world, world.maps[-1][1], "started_at", world.maps[-1][1].started_at.replace(tzinfo=None).isoformat())
    for active in (False, True):
        if active:
            world.activate(second)
        stats = world.send(cmd="stats", session=second, league="Runes of Aldur")["periods"]
        assert [sum(row["runs"] for row in stats[period]["by_map"]) for period in ("today", "all")] == [6, 6]
        assert world.history(second, "today")["totals"]["unreadable"] == 0


# M1 e B1: formas que a regra aceitava e a leitura não, com o mapa fora da lista
@pytest.mark.parametrize("column,value,kept", [
    ("loot_json", "", False), ("quotes_json", DEEP, False), ("cost_json", DEEP, False), ("quotes_json", BLOB, False),
    ("cost_json", '{"lines": [{"label": "x", "quantity": 1, "unit_divine": 1, "item_id": ["a"]}]}', True),
    ("cost_json", '{"lines": [{"label": "x", "quantity": 1, "unit_divine": 1, "item_id": 5}]}', True),
    ("cost_json", '{"lines": [], "profile_id": [1]}', True), ("cost_json", '{"lines": [], "profile": {"a": 1}}', True),
    ("cost_json", '{"lines": [{"label": "x", "quantity": 1, "unit_divine": 1, "source": ["a"]}]}', True),
    ("area", 5, True), ("league", 5, True), ("quotes_json", "null", True), ("quotes_json", "", True), ("cost_json", "null", True),
], ids=lambda value: repr(value)[:30])
def test_rule_and_reading_accept_the_same_rows(world, monkeypatch, column, value, kept):
    monkeypatch.setattr(history_cache, "HISTORY_LIMIT", 3)
    first, second = two_sessions(world)
    poison(world, world.maps[0][1], column, value)
    world.activate(second)
    everything(world, (first, second))
    assert world.history(first)["totals"]["unreadable"] == int(not kept)
    world.activate(first)
    everything(world, (first, second))


@pytest.mark.parametrize("loots", [[(-3, 1.0), (3, 2.0)], [(-3, 1.0), (3, 1.0)], [(-3, 0.0), (3, 2.0)], [(2, 1.0), (-5, 0.5)]])
def test_negative_stacks_outside_the_list_do_not_divide_by_zero(world, monkeypatch, loots):
    """Banco mexido à mão: as quantidades de um item podem se anular, e a média delas dividia por zero."""
    monkeypatch.setattr(history_cache, "HISTORY_LIMIT", 1)
    session = world.session("A")
    world.add(session, 4)
    for (_, run), (quantity, unit) in zip(world.maps, loots):
        poison(world, run, "loot_json", json.dumps({"mirror": [quantity, unit]}))
        poison(world, run, "quotes_json", None)
        poison(world, run, "loot_divine", quantity * unit)
    older = {row["id"]: row for row in valid(world.history(session))["older"]["loot"]}
    found = older.get("mirror", {"quantity": 0, "total": 0})  # somou zero de tudo: nem linha tem
    assert found["quantity"] == sum(quantity for quantity, _ in loots)
    assert found["total"] == pytest.approx(sum(quantity * unit for quantity, unit in loots))


def test_run_check_command_survives_a_previous_map_that_does_not_read(world):
    """As bases possíveis de um mapa olham o mapa anterior da sessão: com ele ilegível, nenhuma é oferecida."""
    quality, (first, _) = world.engine.quality, two_sessions(world)
    previous, run = world.maps[0][1], world.maps[1][1]
    quality.add_read(previous.started_at - timedelta(minutes=1), "passiva", first, {})
    entry = EntryRead(99, 1, run.ended_at.isoformat(), run.started_at.isoformat(), {}, None, BaseKind.NONE, {}, None, None, first)
    key = (run.started_at.isoformat(), run.seed)
    db = world.engine.store.db
    for value in ("2026-01-01T99:99", "2026-01-01", ""):
        db.execute("UPDATE runs SET started_at = ? WHERE seed = ?", (value, previous.seed))
        db.commit()
        assert isinstance(quality.candidates(entry, key), list)
    db.execute("UPDATE runs SET started_at = '2026-01-01T99:99', entries = 'x' WHERE seed = ?", (previous.seed,))
    assert quality.candidates(entry, key) == []


def test_correction_of_a_map_that_does_not_read_is_a_plain_not_found(world):
    first, second = two_sessions(world)
    broken, damaged = world.maps[1][1], world.maps[2][1]
    poison(world, broken, "loot_json", "{")
    poison(world, damaged, "stale_entries_json", "{")
    quality = world.engine.quality
    assert quality.run_state((broken.started_at.isoformat(), broken.seed)) is None
    key = (damaged.started_at.isoformat(), damaged.seed)
    loot, missing, stale = quality.run_state(key)
    assert (missing, stale) == (0, []) and loot.keys() == {"divine"}
    assert quality.update_run(key, loot, missing, stale) is True
    assert world.engine.store.db.execute("SELECT stale_entries_json FROM runs WHERE seed = ?", (damaged.seed,)).fetchone() == ("{",)
    assert quality.update_run(key, loot, missing, [2]) is True
    assert world.engine.store.db.execute("SELECT stale_entries_json FROM runs WHERE seed = ?", (damaged.seed,)).fetchone() == ("[2]",)
    for command in ("loot_exclude", "loot_restore"):
        errors = [m["message"] for m in ask(world, cmd=command, started_at=broken.started_at.isoformat(), seed=broken.seed,
                                            item_id="divine") if m["type"] == "error"]
        assert errors == ["Esse item não está no loot deste mapa."]


def test_open_map_outside_the_list_is_not_in_the_confidence_twice(world, monkeypatch):
    """O mapa em andamento pode ficar fora da lista (relógio do jogo adiantado): ele vem à parte, e não na soma."""
    monkeypatch.setattr(history_cache, "HISTORY_LIMIT", 2)
    session = world.session("A")
    world.add(session, 3, newest=timedelta(minutes=-30))  # mapas com o início depois do que está em andamento
    world.activate(session)
    world.engine.tracker.runs[-1].ended_at = world.engine.tracker.runs[-1].started_at + timedelta(minutes=5)
    world.enter_map(seconds_ago=90)
    message = world.history(session)
    assert message["totals"]["open"]["seed"] == 77 and 77 not in {run["seed"] for run in message["runs"]}
    assert sum(message["totals"]["confidence"]["maps"].values()) == message["totals"]["runs"] == 3


def test_cost_of_a_broken_map_is_not_even_read(monkeypatch, world):
    two_sessions(world)
    poison(world, world.maps[0][1], "cost_json", DEEP)
    read = []
    real = RunCost.from_json.__func__
    monkeypatch.setattr(RunCost, "from_json", classmethod(lambda cls, text: read.append(text) or real(cls, text)))
    world.engine.sessions.list()
    assert read and DEEP not in read
