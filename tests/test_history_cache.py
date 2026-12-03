from datetime import datetime, timedelta, timezone
from pathlib import Path

from truediv.costs import CostLine, RunCost
from truediv.history_cache import HistoryCache
from truediv.payloads import Payloads
from truediv.runs import Run, Stack
from truediv.store import RunStore

T0 = datetime(2026, 11, 24, 12, 0, tzinfo=timezone(timedelta(hours=-3)))


class _Counting:
    """Payloads.record contado: diz quantas runs foram montadas de novo."""

    def __init__(self) -> None:
        self.built: list[str] = []
        self.payloads = Payloads(type("Empty", (), {"get": lambda self, key: None})())

    def __call__(self, record: dict) -> dict:
        self.built.append(record["area"])
        return self.payloads.record(record)


def _cache(tmp_path, token=lambda: 0):
    store = RunStore(tmp_path / "runs.db")
    build = _Counting()
    return store, build, HistoryCache(store, build, token)


def test_history_builds_each_run_once_and_matches_the_store(tmp_path):
    store, build, cache = _cache(tmp_path)
    store.save(Run(1, "MapPit", 9, T0 - timedelta(days=2), T0 - timedelta(days=2), loot={"chaos": Stack(3, 0.1)}))
    store.save(Run(2, "MapIceCave", 7, T0, T0 + timedelta(minutes=5), loot={"divine": Stack(1, 1.0)}))

    everything = cache.runs(None)
    assert everything == [build.payloads.record(r) for r in store.history()]
    assert [r["name"] for r in cache.runs((T0 - timedelta(hours=1)).isoformat())] == ["Ice Cave"]
    cache.runs(None)
    assert build.built == ["MapIceCave", "MapPit"]  # períodos e pedidos seguintes saem do cache


def test_history_rebuilds_only_the_run_that_changed_in_the_store(tmp_path):
    store, build, cache = _cache(tmp_path)
    live = Run(2, "MapIceCave", 7, T0, loot={"divine": Stack(1, 1.0)})
    store.save(Run(1, "MapPit", 9, T0 - timedelta(hours=2), T0 - timedelta(hours=1)))
    store.save(live)
    cache.runs(None)

    live.loot, live.ended_at = {"divine": Stack(3, 1.0)}, T0 + timedelta(minutes=5)  # o mapa terminou
    store.save(live)
    assert store.set_run_cost(live.started_at.isoformat(), 7, RunCost("custom", [CostLine("Waystone", 1, 0.5)]))
    runs = cache.runs(None)

    assert build.built == ["MapIceCave", "MapPit", "MapIceCave"]
    assert runs[0]["loot_divine"] == 3.0 and runs[0]["cost_divine"] == 0.5
    assert runs[0]["profit_divine"] == 2.5


def test_history_rebuilds_everything_when_the_token_changes(tmp_path):
    version = [0]
    store, build, cache = _cache(tmp_path, lambda: version[0])
    store.save(Run(1, "MapPit", 9, T0, T0 + timedelta(minutes=5)))
    cache.runs(None)
    cache.runs(None)
    version[0] += 1  # cotação nova, fonte de preço trocada ou catálogo de únicos carregado
    cache.runs(None)
    assert build.built == ["MapPit", "MapPit"]


def test_payloads_resolve_each_icon_once_and_retry_missing_ones(tmp_path):
    icon = tmp_path / "chaos.png"
    calls = []

    class Item:
        name, category, icon_path = "Chaos Orb", "Currency", icon

    class Catalog:
        def get(self, key):
            calls.append(key)
            return Item() if key == "chaos" else None

    payloads = Payloads(Catalog())
    assert payloads.icon("chaos") is None  # ícone ainda não baixado: tenta de novo depois
    icon.write_bytes(b"png")
    assert payloads.icon("chaos") == Path(icon).resolve().as_uri()
    payloads.icon("chaos")
    assert calls == ["chaos", "chaos"]


def test_payloads_describe_cache_resets_when_the_reader_changes():
    payloads = Payloads(type("Empty", (), {"get": lambda self, key: None})())
    seen = []

    def first(key):
        seen.append(key)
        return ("Headhunter", "Únicos", "file:///hh.png")

    payloads.describe = first
    revision = payloads.revision
    assert payloads.icon("unique:Headhunter") == "file:///hh.png"
    payloads.items({"unique:Headhunter": Stack(1, 10.0)})
    assert seen == ["unique:Headhunter"]
    payloads.describe = lambda key: ("Headhunter", "Únicos", "file:///hh2.png")
    assert payloads.icon("unique:Headhunter") == "file:///hh2.png"
    assert payloads.revision == revision + 1
