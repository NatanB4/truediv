"""QA dos comandos de sessão: o que o motor confere por conta própria nas correções de interface."""

from pathlib import Path

from test_sessions import _engine_with_previous_session

from truediv.payloads import Payloads


def test_open_choice_answered_twice_creates_only_one_new_session(tmp_path):
    """M8: duplo clique em "Começar nova sessão" na pergunta da abertura (ou resposta atrasada)."""
    previous, engine = _engine_with_previous_session(tmp_path)
    before = len(engine.sessions.list())
    engine.send(cmd="session_open_choice", choice="new")
    created = engine.session_id
    assert created != previous and engine.session_prompt is None
    engine.send(cmd="session_open_choice", choice="new")  # a pergunta já foi respondida
    assert engine.session_id == created
    assert len(engine.sessions.list()) == before + 1
    engine.send(cmd="session_open_choice", choice="continue", remember=True)  # nem a memória muda
    assert engine.store.setting("session_on_open") is None


def test_run_payload_lists_the_excluded_items_with_names():
    """A1: os itens "não foi drop" vêm no payload do mapa, para a dashboard devolver depois do aviso."""

    class Item:
        name, category, icon_path = "Chaos Orb", "Currency", Path("nao-existe.png")

    class Catalog:
        def get(self, key):
            return Item() if key == "chaos" else None

    payloads = Payloads(Catalog())
    rows = payloads.excluded(["chaos", "desconhecido", "chaos", 3])
    assert [(row["id"], row["name"]) for row in rows] == [("chaos", "Chaos Orb"), ("desconhecido", "desconhecido")]
    assert payloads.excluded([]) == []


def test_record_payload_from_the_store_carries_excluded_and_drops_it_from_loot(tmp_path):
    """A1 num payload real: run gravada com um item "não foi drop", lida do banco e montada como o histórico."""
    from datetime import datetime, timedelta, timezone

    from truediv.runs import Run, Stack
    from truediv.store import RunStore

    class Item:
        name, category, icon_path = "Chaos Orb", "Currency", Path("nao-existe.png")

    class Catalog:
        def get(self, key):
            return Item() if key == "chaos" else None

    store = RunStore(tmp_path / "truediv.db")
    start = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
    run = Run(1, "MapPit", 7, start, start + timedelta(minutes=5), loot={"chaos": Stack(3, 0.01), "exalted": Stack(1, 0.002)})
    run.excluded = ["chaos"]
    store.save(run)
    payload = Payloads(Catalog()).record(store.history()[0])
    assert [row["id"] for row in payload["excluded"]] == ["chaos"]
    assert payload["excluded"][0]["name"] == "Chaos Orb"
    assert "chaos" not in [row["id"] for row in payload["loot"]]
