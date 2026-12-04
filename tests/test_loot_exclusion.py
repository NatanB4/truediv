""""não foi drop" button: remove the item from map loot, profit, and stats, and allow undo."""

from datetime import timedelta
import json

from truediv.history_cache import HistoryCache
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.payloads import Payloads
from truediv.runs import Run, RunTracker, Stack

from test_engine_reset import T0, FakeEngine


class _Catalog:
    def get(self, key):
        return None


class LootEngine(FakeEngine):
    def __init__(self, tmp_path):
        super().__init__(tmp_path)
        self.payloads = Payloads(_Catalog())


def _map_with_trade(tracker, at=T0, seed=11):
    """Map the player returned from with 10 chaos and a Divine acquired in a trade."""
    tracker.snapshot({"chaos": Stack(10, 0.1)})
    tracker.feed(AreaGenerated(at, "MapIceCave", seed))
    tracker.feed(AreaLoaded(at, "MapIceCave", seed))
    tracker.feed(AreaGenerated(at + timedelta(minutes=5), "HideoutRemidusMonastery_", 1))
    tracker.feed(AreaLoaded(at + timedelta(minutes=5), "HideoutRemidusMonastery_", 1))
    tracker.snapshot({"chaos": Stack(20, 0.1), "divine": Stack(1, 5.0)})
    return tracker.runs[-1]


def _row(store, run):
    return store.db.execute("SELECT loot_divine, loot_json, excluded_json FROM runs WHERE seed = ?",
                            (run.seed,)).fetchone()


def test_exclude_in_live_run_recomputes_profit_and_keeps_the_record(tmp_path):
    engine = LootEngine(tmp_path)
    run = _map_with_trade(engine.tracker)
    engine._persist()
    assert run.profit_divine == 6.0

    engine.send(cmd="loot_exclude", started_at=run.started_at.isoformat(), seed=run.seed, item_id="divine")
    assert run.profit_divine == 1.0 and engine.tracker.session_stats(T0)["loot_divine"] == 1.0
    loot_divine, loot_json, excluded = _row(engine.store, run)
    assert loot_divine == 1.0 and "divine" in json.loads(loot_json)  # flagged, not deleted
    assert json.loads(excluded) == ["divine"]
    notice = engine.emitted[-1]
    assert notice["type"] == "notice" and notice["undo"]["cmd"] == "loot_restore"
    assert notice["code"] == "engine.loot.excluded" and notice["item_id"] == "divine"
    assert engine.published[-1][0] is True

    # Re-enter the same map with another Divine: its count does not return.
    tracker = engine.tracker
    tracker.feed(AreaGenerated(T0 + timedelta(minutes=6), "MapIceCave", run.seed))
    tracker.feed(AreaLoaded(T0 + timedelta(minutes=6), "MapIceCave", run.seed))
    tracker.feed(AreaGenerated(T0 + timedelta(minutes=9), "HideoutRemidusMonastery_", 1))
    tracker.feed(AreaLoaded(T0 + timedelta(minutes=9), "HideoutRemidusMonastery_", 1))
    tracker.snapshot({"chaos": Stack(20, 0.1), "divine": Stack(2, 5.0)})
    assert run.loot["divine"].quantity == 2 and run.profit_divine == 1.0


def test_undo_restores_the_item(tmp_path):
    engine = LootEngine(tmp_path)
    run = _map_with_trade(engine.tracker)
    key = {"started_at": run.started_at.isoformat(), "seed": run.seed, "item_id": "divine"}
    engine.send(cmd="loot_exclude", **key)
    engine.send(**engine.emitted[-1]["undo"])
    notice = engine.emitted[-1]
    assert notice["code"] == "engine.loot.restored" and notice["item_id"] == "divine"
    assert run.excluded == [] and run.profit_divine == 6.0
    assert _row(engine.store, run)[0] == 6.0


def test_exclude_in_archived_run_updates_history_and_stats(tmp_path):
    engine = LootEngine(tmp_path)
    session = engine.session_id
    for i in range(5):
        at = T0 + timedelta(minutes=10 * i)
        engine.store.save(Run(i, "MapPit", i, at, at + timedelta(minutes=5), map_seconds=300,
                              loot={"chaos": Stack(10, 0.1), "divine": Stack(1, 5.0)}), session)
    engine.tracker = RunTracker()  # the runs remained only in the database
    history = HistoryCache(engine.store, engine.payloads.record, lambda: 0)
    before = history.runs(None)
    assert {row["id"] for row in before[0]["loot"]} == {"chaos", "divine"}

    engine.send(cmd="loot_exclude", started_at=T0.isoformat(), seed=0, item_id="divine")
    after = {row["seed"]: row for row in history.runs(None)}
    assert [item["id"] for item in after[0]["loot"]] == ["chaos"] and after[0]["profit_divine"] == 1.0
    assert after[1]["profit_divine"] == 6.0  # only the flagged map changes
    stats = engine.stats.periods(session, engine.tracker, T0 + timedelta(hours=2), False)["all"]
    group = stats["by_map"][0]
    assert group["runs"] == 5 and abs(group["div_per_hour_map"] - 60.0) < 1e-9  # profit 25 in 1500 s (was 30)
    assert stats["overall"]["p50"] == 6.0
    profits = sorted(r["profit_divine"] for r in after.values())
    assert profits == [1.0, 6.0, 6.0, 6.0, 6.0]

    engine.send(cmd="loot_restore", started_at=T0.isoformat(), seed=0, item_id="divine")
    assert {item["id"] for item in history.runs(None)[-1]["loot"]} == {"chaos", "divine"}


def test_exclude_rejects_unknown_map_or_item(tmp_path):
    engine = LootEngine(tmp_path)
    run = _map_with_trade(engine.tracker)
    engine.send(cmd="loot_exclude", started_at=run.started_at.isoformat(), seed=run.seed, item_id="mirror")
    assert engine.emitted[-1] == {
        "type": "error",
        "code": "engine.loot.item_missing", "params": {},
        "message": "Esse item não está no loot deste mapa.", "cmd": "loot_exclude"
    }
    engine.send(cmd="loot_exclude", started_at="2020-01-01T00:00:00+00:00", seed=1, item_id="divine")
    assert engine.emitted[-1]["type"] == "error"
    engine.send(cmd="loot_exclude", started_at=run.started_at.isoformat(), seed="11", item_id="divine")
    assert engine.emitted[-1] == {
        "type": "error",
        "code": "engine.loot.target_invalid", "params": {},
        "message": "Mapa ou item inválido.", "cmd": "loot_exclude"
    }
    assert run.excluded == []


def test_excluded_item_leaves_csv_receipt_drops_and_median(tmp_path):
    """"não foi drop" applies everywhere that reads saved loot: CSV, receipt, drops per map, and median."""
    from truediv import coverage
    from truediv.map_drops import aggregate, _rows
    from truediv.map_median import median_comparison
    from truediv.session_receipt import csv_text, receipt

    engine = LootEngine(tmp_path)
    session = engine.session_id
    for i in range(6):
        at = T0 + timedelta(minutes=10 * i)
        engine.store.save(Run(i, "MapPit", i, at, at + timedelta(minutes=5), map_seconds=300,
                              loot={"chaos": Stack(10, 0.1), "divine": Stack(1, 5.0)}), session)
    engine.tracker = RunTracker()
    for i in range(6):
        engine.send(cmd="loot_exclude", started_at=(T0 + timedelta(minutes=10 * i)).isoformat(), seed=i, item_id="divine")
    runs = HistoryCache(engine.store, engine.payloads.record, lambda: 0).runs(None, session)

    lines = csv_text(runs).strip().splitlines()[1:]
    assert len(lines) == 6 and all(line.split(";")[8] == "1,000" for line in lines)  # profit without the Divine
    meta = engine.sessions.get(session)
    result = receipt(meta, runs, [], coverage.totals(coverage.stored_figures(engine.store.db, session)[session]))
    assert abs(result["loot_divine"] - 6.0) < 1e-9 and result["top_drop"]["name"] != "divine"
    assert abs(result["profit_divine"] - 6.0) < 1e-9 and abs(result["rate_map"] - 12.0) < 1e-9  # 6 div in 30 min
    (pit,) = aggregate(_rows(engine.store, None, session))
    assert [item["id"] for item in pit["items"]] == ["chaos"] and abs(pit["loot_per_map"] - 1.0) < 1e-9
    current = Run(99, "MapPit", 99, T0 + timedelta(hours=3), loot={"chaos": Stack(20, 0.1)})
    assert abs(median_comparison(engine.store, current)["median"] - 1.0) < 1e-9
