"""C2 do QA de 28/11: estratégia com custo que estoura não congela a tela.

Preço manual de 1e308 ex com quantidade 1e10 virava `Infinity`. Todo estado do motor saía com `Infinity`, o
`JSON.parse` do Electron descartava a linha e a tela ficava em "Motor sem resposta". Agora:
- a entrada tem teto, conferido em div (o comando recusa com erro de validação);
- o estado sai sempre como JSON válido (`wire.dumps`);
- um banco já gravado com valores assim é conferido ao ler e, no custo dos mapas, regravado uma vez.
"""

import json
import logging
import math
import sqlite3
from types import SimpleNamespace

import pytest

from test_engine_resilience import _engine, _errors
from truediv import costs, demo, wire
from truediv.costs import MAX_PRICE, MAX_QUANTITY, CostLine, InvalidProfile, RunCost, validate_profile
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.runs import Run

from test_engine_capture import T0

QA_PROFILE = {"name": "INF", "components": [
    {"kind": "manual", "label": "INF", "price": 1e308, "unit": "ex", "quantity": 10_000_000_000}]}


@pytest.fixture(autouse=True)
def fresh_warnings(monkeypatch):
    """Cada teste vê os avisos de "uma vez por execução" do zero."""
    monkeypatch.setattr(costs, "_WARNED", set())
    monkeypatch.setattr(wire, "_SEEN", set())


def _strict(text: str):
    """JSON que o `JSON.parse` aceita: sem Infinity nem NaN."""
    def refuse(constant):
        raise ValueError(f"constante fora do JSON: {constant}")
    return json.loads(text, parse_constant=refuse)


def _catalog(rate):
    return SimpleNamespace(snapshot=lambda: SimpleNamespace(exalted_per_divine=rate), get=lambda item_id: None)


# 1. Entrada
@pytest.mark.parametrize("component,message", [
    ({"price": 1e308, "unit": "ex", "quantity": 1}, r"Preço: valor alto demais \(máximo 100\.000\.000 ex\)"),
    ({"price": MAX_PRICE + 1, "unit": "div", "quantity": 1}, r"Preço: valor alto demais \(máximo 100\.000 div\)"),
    ({"price": 1, "unit": "ex", "quantity": 1e10}, r"Quantidade: valor alto demais \(máximo 10\.000\)\."),
    ({"price": "inf", "unit": "div", "quantity": 1}, "Preço: valor alto demais"),
    ({"price": "nan", "unit": "div", "quantity": 1}, "Preço: informe um número"),
    ({"price": True, "unit": "div", "quantity": 1}, "Preço: informe um número"),
    ({"price": -5, "unit": "ex", "quantity": 1}, "Preço: informe zero ou um valor positivo"),
])
def test_strategy_prices_and_quantities_have_a_finite_ceiling(component, message):
    profile = {"name": "x", "components": [{"kind": "manual", "label": "Waystone", **component}]}
    with pytest.raises(InvalidProfile, match=message):
        validate_profile(profile, catalog=None)


def test_price_in_exalted_is_checked_in_divine_with_the_league_rate():
    over = {"name": "x", "components": [{"kind": "manual", "label": "W", "price": 60_000_000, "unit": "ex", "quantity": 1}]}
    with pytest.raises(InvalidProfile, match=r"máximo 100\.000 div"):
        validate_profile(over, catalog=_catalog(500.0))  # 60 milhões de ex a 500 ex/div = 120.000 div
    assert validate_profile(over, catalog=_catalog(1000.0))["components"][0]["price"] == 60_000_000  # 60.000 div


def test_tablet_uses_have_a_ceiling():
    profile = {"name": "x", "components": [
        {"kind": "tablet", "label": "Tablet", "price": 1, "unit": "div", "quantity": 1, "uses": 1e9}]}
    with pytest.raises(InvalidProfile, match="Usos: valor alto demais"):
        validate_profile(profile, catalog=None)


def test_largest_accepted_strategy_still_has_a_finite_cost():
    profile = {"name": "teto", "components": [
        {"kind": "manual", "label": f"c{i}", "price": MAX_PRICE, "unit": "div", "quantity": MAX_QUANTITY}
        for i in range(40)]}
    assert math.isfinite(sum(c["price"] * c["quantity"] for c in validate_profile(profile, None)["components"]))


def test_qa_strategy_is_refused_by_the_engine_and_not_saved(tmp_path):
    engine = _engine(tmp_path)
    engine.commands.put({"cmd": "profile_save", "profile": QA_PROFILE})
    assert engine._handle_commands() is False
    assert _errors(engine) == ["Preço: valor alto demais (máximo 100.000.000 ex)."]
    assert engine.store.profiles() == []
    engine.store.close()


# 2. Estado sempre válido
def test_wire_turns_non_finite_values_into_null_and_logs_once(caplog):
    message = {"type": "state", "a": math.inf, "b": [math.nan, 1.5], "c": {"d": -math.inf}}
    with caplog.at_level(logging.WARNING, logger="truediv.wire"):
        first, second = wire.dumps(message), wire.dumps(message)
    assert _strict(first) == {"type": "state", "a": None, "b": [None, 1.5], "c": {"d": None}} == _strict(second)
    records = [r for r in caplog.records if r.name == "truediv.wire"]
    assert len(records) == 1 and ".a" in records[0].getMessage() and ".c.d" in records[0].getMessage()


def test_wire_does_not_hide_other_serialization_bugs():
    loop: dict = {}
    loop["self"] = loop
    with pytest.raises(ValueError, match="Circular"):
        wire.dumps(loop)


def test_demo_lines_are_valid_json_too(capsys):
    demo._emit({"type": "state", "total": math.inf})
    assert _strict(capsys.readouterr().out) == {"type": "state", "total": None}


# 3. Banco já envenenado
def _poison(tmp_path, *, extra_costs=()):
    """Banco de antes da correção: a estratégia do QA ativa, uma de tablet com NaN, uma que nem é objeto e um
    mapa da sessão com o custo `Infinity`. `extra_costs`: (seed, cost_json cru) de outros mapas."""
    engine = _engine(tmp_path)
    run = Run(1, "MapPit", 7, T0, cost=RunCost("profile", [CostLine("INF", 1e10, math.inf)], "INF", 1))
    engine.store.save(run, engine.session_id)
    for offset, (seed, _) in enumerate(extra_costs, start=1):
        engine.store.save(Run(1 + offset, "MapIceCave", seed, T0.replace(minute=offset)), engine.session_id)
    engine.store.close()
    db = sqlite3.connect(tmp_path / "truediv.db")
    for seed, raw in extra_costs:
        db.execute("UPDATE runs SET cost_json = ? WHERE seed = ?", (raw, seed))
    db.execute("INSERT INTO cost_profiles (name, profile_json) VALUES (?, ?)", ("INF", json.dumps(QA_PROFILE)))
    db.execute("INSERT INTO cost_profiles (name, profile_json) VALUES (?, ?)", ("NaN", json.dumps(
        {"name": "NaN", "components": [{"kind": "tablet", "label": "T", "price": math.nan, "unit": "div",
                                        "quantity": 1, "uses": math.inf}]})))
    db.execute("INSERT INTO cost_profiles (name, profile_json) VALUES (?, ?)", ("Lista", "[1, 2, 3]"))
    profile_id = db.execute("SELECT id FROM cost_profiles WHERE name = 'INF'").fetchone()[0]
    db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('active_profile', ?)", (str(profile_id),))
    db.commit()
    db.close()
    assert b"Infinity" in (tmp_path / "truediv.db").read_bytes()  # o banco está mesmo envenenado
    return profile_id


def _backups(tmp_path):
    folder = tmp_path / "backups"
    return sorted(path.name for path in folder.glob("*.db")) if folder.exists() else []


def test_poisoned_database_opens_with_a_valid_state_and_the_strategies_still_listed(tmp_path, caplog):
    profile_id = _poison(tmp_path)
    with caplog.at_level(logging.WARNING):
        engine = _engine(tmp_path)  # a sessão com o mapa envenenado continua
        engine.publish(force=True)
    state = next(m for m in reversed(engine.emitted) if m.get("type") == "state")
    _strict(json.dumps(state, allow_nan=False))  # já sai finito da origem, sem precisar do saneador
    profiles = {p["name"]: p for p in state["profiles"]}
    assert set(profiles) == {"INF", "NaN", "Lista"}  # todas na lista: dá para corrigir ou excluir pela tela
    inf = profiles["INF"]["components"][0]
    assert profiles["INF"]["id"] == profile_id and inf["invalid"] is True
    assert (inf["price"], inf["quantity"]) == (1e308, 10_000_000_000)  # o valor finito gravado fica como estava
    assert (profiles["INF"]["cost"], profiles["INF"]["cost_unpriced"]) == (0, 1)  # fora do custo, não custa 0
    nan = profiles["NaN"]["components"][0]
    assert (nan["price"], nan["uses"], nan["invalid"]) == (None, None, True)  # só o não finito vira null
    assert profiles["Lista"]["invalid"] is True and profiles["Lista"]["components"] == []
    run = engine.tracker.runs[0]
    assert (run.cost_divine, run.cost.unpriced) == (0.0, 1)
    stored = [row[0] for row in engine.store.db.execute("SELECT cost_json FROM runs")]
    assert stored and not any("Infinity" in text for text in stored)  # o custo do mapa foi regravado na abertura
    assert any(name.endswith("pre_migration.db") for name in _backups(tmp_path))  # com cópia antes
    messages = [r.getMessage() for r in caplog.records if r.name.startswith("truediv")]
    assert not any("INF" in text or "NaN\"" in text for text in messages)  # log sem texto livre (só ids)
    cost = engine.costs.entry_cost()  # o próximo mapa com a estratégia ativa envenenada não quebra
    assert cost.total == 0.0 and cost.unpriced == 1
    engine.store.close()


def test_second_opening_does_not_rewrite_or_warn_again(tmp_path, caplog, monkeypatch):
    _poison(tmp_path)
    _engine(tmp_path).store.close()
    before = (_backups(tmp_path), [r for r in sqlite3.connect(tmp_path / "truediv.db").execute("SELECT cost_json FROM runs")])
    monkeypatch.setattr(costs, "_WARNED", set())
    caplog.clear()  # só os avisos da segunda abertura
    with caplog.at_level(logging.WARNING, logger="truediv.store"):
        _engine(tmp_path).store.close()
    after = (_backups(tmp_path), [r for r in sqlite3.connect(tmp_path / "truediv.db").execute("SELECT cost_json FROM runs")])
    assert after == before and not [r for r in caplog.records if r.name == "truediv.store"]


def test_names_with_nan_or_infinity_are_not_mistaken_for_broken_costs(tmp_path, caplog):
    good = json.dumps(RunCost("profile", [CostLine("Remnant of Infinity NaN", 2, 0.5)], "Fernanda").to_dict())
    engine = _engine(tmp_path)
    engine.store.save(Run(1, "MapPit", 7, T0), engine.session_id)
    engine.store.close()
    db = sqlite3.connect(tmp_path / "truediv.db")
    db.execute("UPDATE runs SET cost_json = ?", (good,))
    db.commit()
    db.close()
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="truediv.store"):
        reopened = _engine(tmp_path)
    # Mesmos valores (o motor pode regravar o mapa ao fechá-lo, com 2.0 no lugar de 2): a conferência não mexeu.
    assert json.loads(reopened.store.db.execute("SELECT cost_json FROM runs").fetchone()[0]) == json.loads(good)
    assert _backups(tmp_path) == [] and not [r for r in caplog.records if r.name == "truediv.store"]
    assert reopened.tracker.runs[0].cost_divine == 1.0
    reopened.store.close()


def test_malformed_or_non_object_map_cost_does_not_break_the_opening(tmp_path):
    _poison(tmp_path, extra_costs=((8, '{"lines": [1'), (9, "[1, 2]")))
    engine = _engine(tmp_path)
    # Custo ilegível é dinheiro que não se sabe: o mapa fica fora da soma, contado, e o lucro da sessão sai "?" (era um
    # mapa "sem custo" e firme: o lucro aparecia maior do que é).
    assert {run.seed for run in engine.tracker.runs} == {7} == {record["seed"] for record in engine.store.history()}
    engine.publish(force=True)
    assert engine.emitted[-1]["session"]["unreadable"] == 2 and engine.emitted[-1]["confidence"]["level"] == "unknown"
    _strict(json.dumps(engine.emitted[-1], allow_nan=False))
    engine.store.close()


def test_stored_strategy_goes_back_through_validation_when_saved():
    """O que `profiles()` devolve, salvo de novo pelo editor, passa por `validate_profile`: o valor fora do teto
    é recusado (o jogador corrige) e o válido volta igual."""
    stored = costs.stored_profile({"id": 1, **QA_PROFILE})
    with pytest.raises(InvalidProfile, match="valor alto demais"):
        validate_profile({"name": stored["name"], "components": stored["components"]}, None)
    good = {"name": "ok", "components": [{"kind": "manual", "label": "W", "price": 3.0, "unit": "div", "quantity": 1.0}]}
    again = costs.stored_profile({"id": 2, **validate_profile(good, None)})
    assert validate_profile({"name": again["name"], "components": again["components"]}, None) == good


def test_poisoned_strategy_can_be_fixed_and_the_unreadable_one_deleted(tmp_path):
    profile_id = _poison(tmp_path)
    engine = _engine(tmp_path)
    fixed = {"name": "INF", "components": [{"kind": "manual", "label": "INF", "price": 2, "unit": "div", "quantity": 1}]}
    engine.commands.put({"cmd": "profile_save", "profile": fixed, "id": profile_id})
    unreadable = next(p["id"] for p in engine.store.profiles() if p["name"] == "Lista")
    engine.commands.put({"cmd": "profile_delete", "id": unreadable, "confirm": True})
    assert engine._handle_commands() is False and _errors(engine) == []
    names = {p["name"]: p for p in engine.store.profiles()}
    assert set(names) == {"INF", "NaN"}
    assert "invalid" not in names["INF"]["components"][0] and names["INF"]["components"][0]["price"] == 2.0
    engine.store.close()


def test_active_strategy_with_an_invalid_tablet_still_registers_the_map(tmp_path):
    """Validação de custos: com o tablet gravado com `uses: Infinity` (vira None) ativo, `entry_cost` fazia
    `int(None)`, o tracker ia para o lado seguro e nenhum mapa era registrado."""
    _poison(tmp_path)
    engine = _engine(tmp_path)
    nan_id = next(p["id"] for p in engine.store.profiles() if p["name"] == "NaN")
    engine.commands.put({"cmd": "profile_activate", "id": nan_id})
    engine.commands.put({"cmd": "tablet_new", "id": nan_id, "key": f"{nan_id}:T"})
    assert engine._handle_commands() is False
    assert _errors(engine) == ["Tablet não encontrado."]  # o tablet inválido não tem contagem para zerar
    at = T0.replace(hour=13)
    engine.tail.events = [AreaGenerated(at, "MapSteppe", 11), AreaLoaded(at, "MapSteppe", 11)]
    engine._feed_log()
    run = engine.tracker.current
    assert run is not None and (run.area, run.seed) == ("MapSteppe", 11)
    assert (run.cost.total, run.cost.unpriced) == (0.0, 1)
    assert "tablet_uses" not in {key for (key,) in engine.store.db.execute("SELECT key FROM settings")} or \
        f"{nan_id}:T" not in json.loads(engine.store.setting("tablet_uses") or "{}")
    engine.store.close()


def test_failed_backup_skips_the_rewrite_instead_of_breaking_the_opening(tmp_path, monkeypatch, caplog):
    from truediv import db_backup

    _poison(tmp_path)

    def broken(*args, **kwargs):
        raise db_backup.BackupError("disco cheio")

    monkeypatch.setattr(db_backup, "backup", broken)
    with caplog.at_level(logging.WARNING, logger="truediv.store"):
        engine = _engine(tmp_path)  # abre mesmo sem a cópia
    assert any("não regravados" in r.getMessage() for r in caplog.records if r.name == "truediv.store")
    assert b"Infinity" in (tmp_path / "truediv.db").read_bytes()  # sem cópia, não mexeu no banco
    assert engine.tracker.runs[0].cost.unpriced == 1  # a leitura neutraliza do mesmo jeito
    engine.store.close()


def test_components_that_are_not_a_list_do_not_break_the_strategy_list():
    for raw in (5, "texto", {"kind": "manual"}):
        found = costs.stored_profile({"id": 3, "name": "x", "components": raw})
        assert found["invalid"] is True and found["components"] == []
