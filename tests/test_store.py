from datetime import datetime, timedelta, timezone

from truediv.costs import RunCost
from truediv.runs import Run, Stack
from truediv.store import RunStore

T0 = datetime(2026, 11, 24, 12, 0, tzinfo=timezone(timedelta(hours=-3)))


def test_history_upserts_runs_and_filters_by_start(tmp_path):
    store = RunStore(tmp_path / "runs.db")
    old = Run(1, "MapPit", 9, T0 - timedelta(days=2), loot={"chaos": Stack(3, 0.1)})
    run = Run(2, "MapIceCave", 7, T0, loot={"divine": Stack(1, 1.0)})
    store.save(old)
    store.save(run)
    run.entries, run.deaths, run.stale_baseline_entries = 2, 1, [2]
    store.save(run)  # same run (start + seed): update without duplicating

    recent = store.history((T0 - timedelta(hours=1)).isoformat())
    assert [r["area"] for r in recent] == ["MapIceCave"]
    assert recent[0]["entries"] == 2 and recent[0]["loot"] == {"divine": [1, 1.0]}
    assert recent[0]["stale_baseline_entries"] == [2]
    assert store.history()[1]["stale_baseline_entries"] == []
    assert [r["area"] for r in store.history()] == ["MapIceCave", "MapPit"]
    store.close()


def test_loot_reference_uses_finished_maps_from_the_same_profile(tmp_path):
    store = RunStore(tmp_path / "runs.db")
    profile_id = store.save_profile({"name": "Farm"})
    cost = RunCost("profile", profile="Farm", profile_id=profile_id)
    current = Run(1, "MapPit", 1, T0, cost=cost)

    def save(seed, gross, run_cost=cost, *, ended=True, missing=0):
        start = T0 - timedelta(minutes=seed)
        store.save(Run(seed, "MapPit", seed, start, T0 if ended else None, cost=run_cost,
                       loot={"divine": Stack(gross, 1.0)}, missing_segments=missing))

    assert store.loot_revelation_reference(current) == 1.0
    for seed, gross in enumerate((0, 2, 4, 5), start=2):
        save(seed, gross)
    save(6, 100, RunCost("profile", profile="Farm", profile_id=profile_id + 1))
    save(7, 100, missing=1)
    save(8, 100, ended=False)
    assert store.loot_revelation_reference(current) == 1.0

    save(9, 30, RunCost("profile", profile="Farm"))  # original history format
    current.ended_at = T0
    store.save(current)
    assert store.loot_revelation_reference(current) == 4.0
    store.close()


def test_history_is_capped_but_the_count_is_not(tmp_path):
    """L13: the list includes only the newest. `limit=-1` brings all maps for totals and the count notice."""
    from truediv.store import HISTORY_LIMIT

    store = RunStore(tmp_path / "runs.db")
    for i in range(5):
        store.save(Run(i, "MapPit", i, T0 + timedelta(minutes=i)), session_id=1 if i < 3 else 2)
    assert len(store.history(limit=2)) == 2 and len(store.history_rows(limit=-1)) == 5
    assert len(store.history_rows(None, -1, 2)) == 2
    assert len(store.history_rows((T0 + timedelta(minutes=3)).isoformat(), -1)) == 2
    assert HISTORY_LIMIT == 500 and len(store.history_rows()) == 5
