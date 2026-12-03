"""F5, F6, F9, F10 e o agrupamento por nível (F4) nas estatísticas."""

from datetime import datetime, timedelta, timezone
import random

import pytest

from truediv.costs import CostLine, RunCost
from truediv.map_drops import aggregate
from truediv.map_median import compare, median_comparison
from truediv.noise import maps_needed, p50_interval, verdict
from truediv.runs import Run, Stack
from truediv.stats import group_stats
from truediv.store import RunStore
from truediv.time_split import time_split

T0 = datetime(2026, 11, 24, 12, 0, tzinfo=timezone.utc)


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def cost(profile_id, total=0.5):
    return RunCost("profile", [CostLine("Waystone", 1, total)], f"P{profile_id}", profile_id)


def record(n, loot_value, *, area="MapPit", level=None, profile=None, total=600.0, map_seconds=300.0,
           hideout=200.0, loading=None, death=None, deaths=0, cost_value=0.5):
    return {"started_at": at(n * 1000).isoformat(), "ended_at": at(n * 1000 + total).isoformat(), "area": area,
            "map_seconds": map_seconds, "hideout_seconds": hideout, "loot": {"chaos": [1, loot_value]},
            "cost": cost(profile, cost_value) if profile else None, "area_level": level,
            "loading_seconds": loading, "death_seconds": death, "deaths": deaths}


# F4: mapa × nível × estratégia e o painel por nível.
def test_groups_split_by_level_and_by_level_rows():
    records = [record(i, 1.0 + i, level=79) for i in range(5)] + [record(10 + i, 5.0, level=80) for i in range(5)]
    records += [record(20, 9.0)]  # run antiga, sem nível
    stats = group_stats(records, [], False)
    assert [(row["area_level"], row["runs"]) for row in stats["by_map"]] == [(None, 1), (79, 5), (80, 5)]
    levels = stats["by_level"]
    assert [row["level"] for row in levels] == [79, 80, None]
    assert levels[0]["p50"] == pytest.approx(3.0) and levels[1]["p50"] == pytest.approx(5.0)
    assert levels[2]["p50"] is None  # 1 run: sem faixa


# F5: comparação com a mediana na revelação.
def test_compare_kinds():
    assert compare(3.2, 1.6)["kind"] == "multiple" and compare(3.2, 1.6)["ratio"] == pytest.approx(2.0)
    assert compare(1.9, 1.6)["kind"] == "above"
    assert compare(1.62, 1.6)["kind"] == "even"
    assert compare(-0.4, 1.6)["kind"] == "below" and compare(-0.4, 1.6)["ratio"] is None
    assert compare(0.5, -0.2)["kind"] == "above"  # mediana negativa: sem "×"


def _saved(store, n, area, profit, profile_id=1, level=79, missing=0):
    run = Run(n, area, n, at(n * 1000), at(n * 1000 + 600), map_seconds=300, cost=cost(profile_id, 0.0),
              loot={"chaos": Stack(1, profit)}, area_level=level, missing_segments=missing)
    store.save(run)
    return run


def test_median_comparison_needs_five_maps_of_the_same_map_and_strategy(tmp_path):
    store = RunStore(tmp_path / "t.db")
    for n, profit in enumerate([1.0, 1.2, 1.6, 2.0], start=1):
        _saved(store, n, "MapPit", profit)
    _saved(store, 10, "MapIceCave", 9.0)  # outro mapa
    _saved(store, 11, "MapPit", 9.0, profile_id=2)  # outra estratégia
    _saved(store, 12, "MapPit", 9.0, missing=1)  # incompleta
    current = Run(99, "MapPit", 99, at(99000), cost=cost(1, 0.0), loot={"chaos": Stack(1, 3.2)}, area_level=79)
    assert median_comparison(store, current) is None  # só 4 mapas
    _saved(store, 5, "MapPit", 1.6, level=80)
    result = median_comparison(store, current)
    assert result["runs"] == 5 and result["level"] is None  # nível 79 tem 4: compara com o mapa inteiro
    assert result["median"] == pytest.approx(1.6) and result["kind"] == "multiple"
    assert result["ratio"] == pytest.approx(2.0) and result["area_name"] == "Pit"
    store.close()


# F9: intervalo do p50 e "ainda é ruído?".
def _strategy(profile_id, profits, rate):
    return {"profile_id": profile_id, "profile_name": f"P{profile_id}", "runs": len(profits),
            "p50": sorted(profits)[len(profits) // 2], "div_per_hour_real": rate, "div_per_hour_map": rate,
            **p50_interval(profits)}


def test_interval_is_fixed_and_needs_five_runs():
    assert p50_interval([1.0, 2.0]) == {"p50_low": None, "p50_high": None}
    profits = [0.5, 1.0, 1.2, 1.4, 2.0, 9.0]
    assert p50_interval(profits) == p50_interval(profits)  # seed fixa
    interval = p50_interval(profits)
    assert interval["p50_low"] <= 1.2 <= interval["p50_high"]


def test_equal_distributions_are_noise_and_big_gap_is_real():
    noise = 0
    for seed in range(100):
        rng = random.Random(seed)
        a = [rng.lognormvariate(0, 1) for _ in range(8)]
        b = [rng.lognormvariate(0, 1) for _ in range(8)]
        result = verdict([_strategy(1, a, 10.0), _strategy(2, b, 9.0)])
        noise += result["status"] == "noise"
    assert noise >= 95
    rng = random.Random(1)
    high = [5 + rng.random() for _ in range(15)]
    low = [1 + rng.random() for _ in range(15)]
    result = verdict([_strategy(1, low, 3.0), _strategy(2, high, 12.0)])
    assert result["status"] == "real" and result["first"] == 2 and result["maps_needed"] is None


def test_maps_needed_estimate():
    first = {"runs": 6, "p50": 2.0, "p50_low": 1.0, "p50_high": 3.0}
    second = {"runs": 6, "p50": 1.0, "p50_low": 0.0, "p50_high": 2.0}
    # Meias-larguras somam 2 e a distância é 1: cada uma precisa de 4× os mapas (6 → 24), 18 + 18.
    assert maps_needed(first, second) == 36
    assert maps_needed(first, {**second, "p50": 2.0}) is None  # empate: não dá para estimar
    assert verdict([_strategy(1, [1.0] * 6, 5.0)]) is None  # uma estratégia só


# F10: para onde vai o tempo.
def test_time_split_sums_to_the_run_windows_and_skips_unmeasured():
    records = [
        record(1, 2.0, total=600, map_seconds=300, hideout=200, loading=60, death=20, deaths=1, cost_value=0.0),
        record(2, 2.0, total=600, map_seconds=400, hideout=100, loading=40, death=0, cost_value=0.0),
        record(3, 2.0, total=600, map_seconds=500, hideout=100),  # antiga: sem loading medido
    ]
    split = time_split(records, pause_hideout=False)
    assert split["runs"] == 3 and split["runs_measured"] == 2
    assert split["seconds"] == {"map": 700, "hideout": 300, "loading": 80, "deaths": 20, "other": 100}
    assert split["total"] == pytest.approx(1200) and split["deaths"] == 1
    assert split["div_per_hour"] == pytest.approx(4.0 / (1200 / 3600))
    assert split["gain"]["loading"] == pytest.approx(4.0 / (1120 / 3600) - 12.0)
    paused = time_split(records, pause_hideout=True)
    assert paused["gain"]["hideout"] is None
    assert paused["div_per_hour"] == pytest.approx(4.0 / (900 / 3600))


def test_time_split_in_period_stats():
    stats = group_stats([record(1, 1.0, loading=30.0, death=0.0)], [], False)
    assert stats["time"]["runs_measured"] == 1 and stats["time"]["seconds"]["loading"] == 30.0


# F6: o que cada mapa dá.
def test_map_drops_frequency_share_and_min_appearances():
    import json
    rows = []
    for n in range(4):
        loot = {"chaos": [2, 0.1], "breach": [1, 1.0]} if n < 3 else {"chaos": [4, 0.1], "rare": [1, 5.0]}
        rows.append(("MapPit", json.dumps(loot), "[]"))
    rows.append(("MapPit", json.dumps({"chaos": [9, 0.1], "fake": [1, 50.0]}), json.dumps(["fake"])))
    (pit,) = aggregate(rows)
    assert pit["runs"] == 5
    items = {item["id"]: item for item in pit["items"]}
    assert set(items) == {"chaos", "breach"}  # "rare" apareceu 1 vez; "fake" foi marcado como não foi drop
    assert items["breach"]["frequency"] == pytest.approx(3 / 5)
    assert items["chaos"]["avg_quantity"] == pytest.approx((2 * 3 + 4 + 9) / 5)
    assert items["breach"]["value_per_map"] == pytest.approx(3.0 / 5)
    total_share = sum(item["share"] for item in pit["items"]) + pit["others"]["share"]
    assert total_share == pytest.approx(1.0)  # as fatias fecham o loot do mapa
    loot = sum(item["value_per_map"] for item in pit["items"]) + pit["others"]["value_per_map"]
    assert loot == pytest.approx(pit["loot_per_map"])


def test_map_and_level_verdicts_use_the_same_interval_test():
    rng = random.Random(3)
    records = [record(i, 1 + rng.random(), level=79, area="MapPit") for i in range(8)]
    records += [record(20 + i, 1 + rng.random(), level=80, area="MapPit", map_seconds=200) for i in range(6)]
    stats = group_stats(records, [], False)
    assert stats["map_noise"]["status"] == "noise"  # mesmos lucros: o "melhor mapa" ainda é ruído
    assert stats["map_noise"]["first"]["area_level"] == 80  # menos tempo de mapa: maior Div/h
    assert stats["level_noise"]["status"] == "noise" and stats["level_noise"]["first"] == 80
    records += [record(40 + i, 9 + rng.random(), level=81, area="MapIceCave") for i in range(10)]
    stats = group_stats(records, [], False)
    assert stats["level_noise"] == {**stats["level_noise"], "first": 81, "status": "real"}
    assert stats["map_noise"]["first"]["area"] == "MapIceCave" and stats["map_noise"]["status"] == "real"


def test_map_drops_lists_levels_seen():
    rows = [("MapPit", '{"chaos": [1, 0.1]}', "[]", level) for level in (80, 79, 79, None)]
    (pit,) = aggregate(rows)
    assert pit["levels"] == [79, 80]
