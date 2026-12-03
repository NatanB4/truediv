"""Id da estratégia: só inteiro de verdade e positivo. `True`, `1.9` e o algarismo de largura dupla viravam o id 1."""

import pytest

from test_confirm_delete import _ask, _strategies
from test_engine_resilience import _engine, _errors
from test_support_data import NOW
from truediv.runs import Run

BAD = [True, False, 1.0, 1.9, "1", "１", " 1 ", "x", [1], {"a": 1}, 0, -1, 2**63]
COMPONENT = {"kind": "manual", "label": "x", "price": 2, "unit": "div", "quantity": 1}
PROFILE = {"name": "B", "components": [COMPONENT]}


@pytest.mark.parametrize("bad", BAD, ids=ascii)
def test_profile_id_that_is_not_an_integer_changes_nothing(tmp_path, bad):
    engine = _engine(tmp_path)
    for name in ("A", "B"):
        _ask(engine, {"cmd": "profile_save", "profile": {"name": name, "components": [COMPONENT]}})
    _ask(engine, {"cmd": "profile_activate", "id": 1})
    before = _strategies(engine)
    for message in ({"cmd": "profile_delete", "id": bad, "confirm": True}, {"cmd": "profile_activate", "id": bad},
                    {"cmd": "profile_save", "id": bad, "profile": PROFILE}, {"cmd": "tablet_new", "id": bad, "key": "x"}):
        engine.emitted.clear()
        _ask(engine, message)
        assert _strategies(engine) == before and len(_errors(engine)) == 1
        assert not any(m["type"] == "notice" for m in engine.emitted)
    _ask(engine, {"cmd": "profile_delete", "id": 1, "confirm": True})
    assert [p["id"] for p in engine.store.profiles()] == [2], "o id certo continua valendo"
    engine.store.close()


@pytest.mark.parametrize("seed", [True, 1.0, "1", None], ids=ascii)
def test_map_cost_only_changes_the_map_with_that_integer_seed(tmp_path, seed):
    engine = _engine(tmp_path)
    run = Run(1, "MapPit", 1, NOW, NOW)
    engine.tracker.runs.append(run)
    engine.store.save(run, engine.session_id)
    before = engine.store.db.execute("SELECT * FROM runs").fetchall()
    for value, errors in ((seed, 1), (1, 0)):
        engine.emitted.clear()
        _ask(engine, {"cmd": "run_cost", "started_at": NOW.isoformat(), "seed": value, "source": "none"})
        assert len(_errors(engine)) == errors
        assert (engine.store.db.execute("SELECT * FROM runs").fetchall() == before and run.cost is None) is bool(errors)
    engine.store.close()
