from datetime import datetime, timedelta, timezone

import pytest

from truediv.costs import CostLine, RunCost
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.runs import Run, RunTracker, Stack
from truediv.stats import (PERIODS, StatsDesk, group_stats, jackpots, percentile, period_stats, samples,
                           session_stats)
from truediv.store import RunStore

T0 = datetime(2026, 11, 24, 12, 0, tzinfo=timezone.utc)
HIDEOUT = ("HideoutRemidusMonastery_", 1)


def _core(period: dict) -> dict:
    """Only Sprint 5 fields. Breakdown by level, noise, and time have their own tests."""
    return {key: period[key] for key in ("by_map", "strategies", "overall")}


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def record(n, loot, *, area="MapIceCave", cost=None, map_seconds=300.0, total=600.0, hideout=200.0):
    """Saved run as returned by `RunStore.stats_records`. `loot` is {item: value in div}."""
    return {"started_at": at(n * 1000).isoformat(), "area": area, "ended_at": at(n * 1000 + total).isoformat(),
            "map_seconds": map_seconds, "hideout_seconds": hideout,
            "loot": {key: [1, value] for key, value in loot.items()}, "cost": cost}


def profile_cost(profile_id, name, total):
    return RunCost("profile", [CostLine("Waystone", 1, total)], name, profile_id)


def test_percentiles_with_few_and_many_runs():
    assert percentile([], 50) is None
    assert percentile([3.0], 25) == percentile([3.0], 75) == 3.0
    assert percentile([1.0, 2.0], 25) == pytest.approx(1.25)
    values = [float(v) for v in range(1, 101)]
    assert percentile(values, 50) == pytest.approx(50.5)
    assert percentile(values, 25) == pytest.approx(25.75)
    assert percentile(values, 75) == pytest.approx(75.25)


def test_jackpot_by_iqr_fence():
    group = samples([record(i, {"chaos": v}) for i, v in enumerate([1.0, 1.2, 0.8, 1.1, 0.9, 1.0, 30.0])], [])
    assert jackpots(group) == {at(6000).isoformat()}


def test_jackpot_by_single_big_item_even_inside_the_fence():
    # Spread-out profits: the map with the big item does not cross the IQR fence.
    loots = [{"chaos": 0.5}, {"chaos": 0.5}, {"chaos": 0.5}, {"chaos": 1.0},
             {"a": 15.0, "b": 15.0, "c": 10.0}, {"a": 20.0, "b": 20.0, "c": 10.0},
             {"mirror": 12.0, "chaos": 0.5}]
    group = samples([record(i, loot) for i, loot in enumerate(loots)], [])
    profits = [s.profit for s in group]
    assert max(profits) <= percentile(profits, 75) + 3 * (percentile(profits, 75) - percentile(profits, 25))
    # Loot median = 1.0: the mirror (12 div, 96% of loot) exceeds 10×; the 40 and 50 div maps have no dominant item.
    assert jackpots(group) == {at(6000).isoformat()}


def test_small_group_marks_no_jackpot():
    stats = group_stats([record(i, {"chaos": v}) for i, v in enumerate([1.0, 1.0, 1.0, 500.0])], [], False)
    row = stats["by_map"][0]
    assert row["runs"] == 4 and row["jackpots"] == 0 and row["jackpot_runs"] == []
    assert row["base_p50"] == row["p50"] == 1.0


def test_by_map_percentiles_base_and_rates():
    records = [record(i, {"chaos": v}) for i, v in enumerate([1.0, 1.2, 0.8, 1.1, 0.9, 1.0, 30.0])]
    row = group_stats(records, [], False)["by_map"][0]
    assert row["area_name"] == "Ice Cave" and row["profile_id"] is None and row["profile_name"] is None
    assert row["p50"] == 1.0 and row["jackpots"] == 1 and row["jackpot_runs"] == [at(6000).isoformat()]
    assert row["base_p50"] == pytest.approx(1.0)
    profit = sum([1.0, 1.2, 0.8, 1.1, 0.9, 1.0, 30.0])
    assert row["div_per_hour_map"] == pytest.approx(profit / (7 * 300 / 3600))
    assert row["div_per_hour_real"] == pytest.approx(profit / (7 * 600 / 3600))


def test_pause_hideout_changes_only_real_rate_in_groups():
    records = [record(i, {"chaos": 2.0}) for i in range(3)]
    off = group_stats(records, [], False)["by_map"][0]
    on = group_stats(records, [], True)["by_map"][0]
    assert on["div_per_hour_map"] == off["div_per_hour_map"]
    assert on["div_per_hour_real"] == pytest.approx(6.0 / (3 * 400 / 3600))
    assert off["div_per_hour_real"] == pytest.approx(6.0 / (3 * 600 / 3600))
    assert on["p50"] == off["p50"]


def test_two_strategies_with_different_items():
    profiles = [{"id": 1, "name": "T15 juicado"}, {"id": 2, "name": "T15 seco"}]
    juiced = profile_cost(1, "T15 juicado", 1.0)
    dry = profile_cost(2, "T15 seco", 0.1)
    records = [record(0, {"divine": 3.0}, cost=juiced), record(1, {"exalted": 0.5}, cost=dry),
               record(2, {"divine": 5.0}, cost=juiced), record(3, {"exalted": 0.3}, cost=dry, area="MapPit")]
    stats = group_stats(records, profiles, False)
    by_name = {row["profile_name"]: row for row in stats["strategies"]}
    assert by_name["T15 juicado"]["runs"] == 2 and by_name["T15 juicado"]["p50"] == pytest.approx(3.0)
    assert by_name["T15 juicado"]["avg_cost"] == pytest.approx(1.0)
    assert by_name["T15 seco"]["p50"] == pytest.approx(0.3) and by_name["T15 seco"]["avg_cost"] == pytest.approx(0.1)
    assert by_name["T15 seco"]["jackpot_rate"] == 0 and by_name["T15 seco"]["base_p50"] == pytest.approx(0.3)
    groups = {(row["area"], row["profile_id"]) for row in stats["by_map"]}
    assert groups == {("MapIceCave", 1), ("MapIceCave", 2), ("MapPit", 2)}


def test_runs_without_profile_id_use_unique_profile_name_and_no_cost_is_no_profile():
    profiles = [{"id": 7, "name": "Breach"}]
    old = RunCost("profile", [CostLine("Waystone", 1, 0.2)], "Breach", None)
    stats = group_stats([record(0, {"chaos": 1.0}, cost=old), record(1, {"chaos": 1.0})], profiles, False)
    names = {(row["profile_id"], row["profile_name"]) for row in stats["strategies"]}
    assert names == {(7, "Breach"), (None, "Sem estratégia")}


def test_session_pause_changes_only_real_rate():
    t = RunTracker(lambda: profile_cost(1, "P", 0.0))
    t.snapshot({"chaos": Stack(0, 1.0)})
    t.feed(AreaGenerated(at(0), "MapPit", 9))
    t.feed(AreaLoaded(at(0), "MapPit", 9))
    t.feed(AreaGenerated(at(1800), *HIDEOUT))
    t.feed(AreaLoaded(at(1800), *HIDEOUT))
    t.snapshot({"chaos": Stack(10, 1.0)})
    off, on = session_stats(t, at(3600), False), session_stats(t, at(3600), True)
    assert off["seconds"] == 3600 and on["seconds"] == 1800
    assert off["seconds_map"] == on["seconds_map"] == 1800
    assert off["div_per_hour_map"] == on["div_per_hour_map"] == pytest.approx(20.0)
    assert off["div_per_hour_real"] == pytest.approx(10.0) and on["div_per_hour_real"] == pytest.approx(20.0)
    t.feed(AreaGenerated(at(3600), "MapPit", 10))  # the Hideout stretch is saved in the run
    assert t.runs[0].hideout_seconds == 1800


def test_pause_setting_persists_and_payload_follows(tmp_path):
    path = tmp_path / "runs.db"
    store = RunStore(path)
    desk = StatsDesk(store)
    assert desk.pause_hideout is False
    with pytest.raises(ValueError):
        desk.set_pause_hideout("yes")
    desk.set_pause_hideout(True)
    run = Run(1, "MapPit", 9, at(0), ended_at=at(600), map_seconds=300, loot={"chaos": Stack(4, 1.0)},
              hideout_seconds=200)
    store.save(run)
    store.close()

    store = RunStore(path)
    desk = StatsDesk(store)
    payload = desk.payload(RunTracker(), at(700))
    assert payload["pause_hideout"] is True
    assert payload["session"]["div_per_hour_real"] is None  # new session with no time
    assert set(payload["periods"]) == set(PERIODS)
    empty = {"runs": 0, "left_out": 0, "rate_level": None, "p25": None, "p50": None, "p75": None}
    assert _core(payload["periods"]["session"]) == {"by_map": [], "strategies": [], "overall": empty}  # session with no map
    assert payload["periods"]["all"]["by_map"][0]["div_per_hour_real"] == pytest.approx(4.0 / (400 / 3600))
    desk.set_pause_hideout(False)
    assert desk.payload(RunTracker(), at(700))["periods"]["all"]["by_map"][0]["div_per_hour_real"] == pytest.approx(24.0)
    store.close()


def test_periods_cut_runs_by_start():
    # T0 = 24/11 12:00 UTC; "now" = 25/11 12:00. Runs from 40, 10, and 2 days ago, today, and the session.
    now = T0 + timedelta(days=1)
    def run_at(when, value):
        return {**record(0, {"chaos": value}), "started_at": when.isoformat(),
                "ended_at": (when + timedelta(seconds=600)).isoformat()}
    session_start = now - timedelta(hours=1)
    records = [run_at(now - timedelta(days=40), 1.0), run_at(now - timedelta(days=10), 2.0),
               run_at(now - timedelta(days=2), 3.0), run_at(now - timedelta(hours=3), 4.0),
               run_at(session_start, 5.0), run_at(session_start + timedelta(minutes=20), 6.0)]
    periods = period_stats(records, [], False, now, session_start)
    runs = {period: sum(row["runs"] for row in periods[period]["by_map"]) for period in PERIODS}
    assert runs == {"session": 2, "today": 3, "week": 4, "month": 5, "all": 6}
    assert periods["session"]["by_map"][0]["p50"] == pytest.approx(5.5)
    assert periods["session"]["strategies"][0]["profile_name"] == "Sem estratégia"
    empty = {"runs": 0, "left_out": 0, "rate_level": None, "p25": None, "p50": None, "p75": None}
    assert _core(period_stats(records, [], False, now, None)["session"]) == {"by_map": [], "strategies": [], "overall": empty}


def test_overall_range_per_period_needs_five_runs():
    # Same window as above: "today" has 3 maps (below minimum), "all" has 6 (profits 1 to 6).
    now = T0 + timedelta(days=1)
    def run_at(when, value):
        return {**record(0, {"chaos": value}), "started_at": when.isoformat(),
                "ended_at": (when + timedelta(seconds=600)).isoformat()}
    session_start = now - timedelta(hours=1)
    records = [run_at(now - timedelta(days=40), 1.0), run_at(now - timedelta(days=10), 2.0),
               run_at(now - timedelta(days=2), 3.0), run_at(now - timedelta(hours=3), 4.0),
               run_at(session_start, 5.0), run_at(session_start + timedelta(minutes=20), 6.0)]
    periods = period_stats(records, [], False, now, session_start)
    assert periods["today"]["overall"] == {"runs": 3, "left_out": 0, "rate_level": "firm", "p25": None, "p50": None, "p75": None}
    everything = periods["all"]["overall"]
    assert everything["runs"] == 6
    assert (everything["p25"], everything["p50"], everything["p75"]) == pytest.approx((2.25, 3.5, 4.75))


def test_jackpot_uses_only_runs_of_the_period():
    # 30 days: four 1-div maps and one 30 today. In "all", six older 20-div maps enter and 30 stops being a jackpot.
    now = T0 + timedelta(days=1)
    def run_at(when, value):
        return {**record(0, {"chaos": value}), "started_at": when.isoformat(),
                "ended_at": (when + timedelta(seconds=600)).isoformat()}
    old = [run_at(now - timedelta(days=60, hours=i), 20.0) for i in range(6)]
    recent = [run_at(now - timedelta(days=5, hours=i), v) for i, v in enumerate([1.0, 1.1, 0.9, 1.0])]
    big = run_at(now - timedelta(hours=1), 30.0)
    periods = period_stats(old + recent + [big], [], False, now, None)
    month = periods["month"]["by_map"][0]
    assert month["runs"] == 5 and month["jackpot_runs"] == [big["started_at"]]
    assert periods["month"]["strategies"][0]["jackpot_rate"] == pytest.approx(0.2)
    assert periods["all"]["by_map"][0]["jackpots"] == 0
    # Today has only 1 map: below the 5-map minimum, nothing is a jackpot.
    today = periods["today"]["by_map"][0]
    assert today["runs"] == 1 and today["jackpots"] == 0 and today["base_p50"] == today["p50"] == 30.0
