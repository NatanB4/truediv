"""League (W7): single-league stats, medians, and comparisons, plus receipt and CSV for a session that
switched leagues, and unpriced entry cost. The test engine is from test_league.py."""

import csv
from datetime import timedelta
import io

import pytest

from test_league import ALDUR, CHAOS, NOW, RITES, T0, LeagueEngine, serve
from truediv.confidence import confidence
from truediv.cost_desk import CostDesk
from truediv.costs import CostLine, RunCost, price_profile
from truediv.map_median import median_comparison
from truediv.runs import Run, RunTracker, Stack
from truediv.stats import StatsDesk
from truediv.store import RunStore


@pytest.fixture
def server(monkeypatch):
    return serve(monkeypatch)


def save_run(store, seed, league, loot, session=None, area="MapPit", hours=0):
    start = T0 + timedelta(hours=hours, minutes=seed)
    store.save(Run(seed, area, seed, start, start + timedelta(minutes=5), map_seconds=300,
                   loot={"chaos": Stack(loot, 1.0)}, league=league, league_confirmed=league is not None), session)


def test_stats_and_medians_never_mix_leagues(tmp_path):
    """Aldur's median with Rites maps (or old maps with no league) would be a number from another economy."""
    store = RunStore(tmp_path / "t.db")
    for seed in range(1, 7):
        save_run(store, seed, ALDUR, 1)
        save_run(store, 100 + seed, RITES, 50)
        save_run(store, 200 + seed, None, 9)
    stats, tracker = StatsDesk(store), RunTracker()
    now = T0 + timedelta(days=1)
    median = lambda league: stats.periods(None, tracker, now, False, league=league)["all"]["overall"]["p50"]  # noqa: E731
    assert (median(ALDUR), median(RITES), median(None)) == (1.0, 50.0, 9.0)
    assert stats.periods(None, tracker, now, False)["all"]["overall"]["runs"] == 18  # no filter: lists only
    assert stats.leagues(None, tracker) == [
        {"league": league, "runs": 6, "left_out": 0} for league in (None, RITES, ALDUR)]
    assert len(store.stats_records(league=ALDUR)) == 6 and len(store.stats_records()) == 18

    # The reveal's "N× your median" line compares only maps from the same league.
    run = Run(999, "MapPit", 999, now, loot={"chaos": Stack(2, 1.0)}, league=ALDUR)
    assert median_comparison(store, run)["median"] == 1.0
    run.league = RITES
    assert median_comparison(store, run)["median"] == 50.0
    run.league = "Liga Nova"
    assert median_comparison(store, run) is None  # league without a sample: no comparison, never use another league's


def test_stats_commands_answer_for_the_league_in_use_or_the_one_asked(tmp_path, server):
    engine = LeagueEngine(tmp_path)
    engine.send(cmd="league_set", league=ALDUR)
    for seed in range(1, 7):
        save_run(engine.store, seed, ALDUR, 1, engine.session_id)
        save_run(engine.store, 100 + seed, RITES, 50, engine.session_id)
        save_run(engine.store, 200 + seed, None, 9, engine.session_id)
    [stats] = engine.send(cmd="stats", session="all")
    assert stats["league"] == ALDUR and stats["periods"]["all"]["overall"]["p50"] == 1.0
    assert [row["league"] for row in stats["leagues"]] == [None, RITES, ALDUR]
    assert engine.send(cmd="stats", session="all", league=RITES)[0]["periods"]["all"]["overall"]["p50"] == 50.0
    old = engine.send(cmd="stats", session="all", league="unknown")[0]
    assert old["league"] == "unknown" and old["periods"]["all"]["overall"]["p50"] == 9.0
    state = engine._stats_state(T0 + timedelta(days=1))
    assert state["league"] == ALDUR and state["periods"]["all"]["overall"]["runs"] == 6

    [drops] = engine.send(cmd="map_drops", range="all", session="all")
    assert drops["league"] == ALDUR and [(m["runs"], m["loot_per_map"]) for m in drops["maps"]] == [(6, 1.0)]
    assert engine.send(cmd="map_drops", range="all", session="all", league=RITES)[0]["maps"][0]["loot_per_map"] == 50.0
    # There is no "all leagues": the request does not combine economies (it becomes a league of that name, with no maps).
    assert engine.send(cmd="map_drops", range="all", session="all", league="all")[0]["maps"] == []
    assert engine.send(cmd="stats", session="all", league="all")[0]["periods"]["all"]["overall"]["runs"] == 0


def test_revelation_reference_uses_maps_of_the_same_league(tmp_path):
    from truediv.costs import RunCost

    store = RunStore(tmp_path / "t.db")
    cost = RunCost("profile", [], "Farm", 1)
    for seed in range(1, 7):
        for league, loot in ((ALDUR, 2), (RITES, 80)):
            start = T0 + timedelta(minutes=seed + (100 if league == RITES else 0))
            store.save(Run(seed, "MapPit", seed + (100 if league == RITES else 0), start, start + timedelta(minutes=5),
                           loot={"chaos": Stack(loot, 1.0)}, cost=cost, league=league))
    new = Run(999, "MapPit", 999, T0 + timedelta(days=1), cost=cost, league=ALDUR)
    assert store.loot_revelation_reference(new) == 2.0
    new.league = RITES
    assert store.loot_revelation_reference(new) == 80.0


# Receipt and CSV
def test_receipt_and_csv_of_a_session_that_changed_league(tmp_path, server):
    engine = LeagueEngine(tmp_path)
    engine.send(cmd="league_set", league=ALDUR)
    engine.download()
    engine.play(1, {"chaos": 10, "junk": 0}, {"chaos": 20, "junk": 3})  # the rune has no quote in any league
    engine.send(cmd="league_set", league=RITES)
    engine.prices.tick(in_map=False)
    engine.play(2, {"chaos": 1}, {"chaos": 6})
    engine.tracker.close_session(engine.clock)
    engine._persist()

    [found] = engine.send(cmd="session_receipt", session=engine.session_id)
    assert found["leagues"] == [{"league": ALDUR, "maps": 1}, {"league": RITES, "maps": 1}]
    assert found["compare"]["mixed"] is True and found["compare"]["enough"] is False
    assert found["unpriced_items"] == 1
    assert found["loot_divine"] == pytest.approx(10 * CHAOS[ALDUR] + 5 * CHAOS[RITES])  # the rune is excluded instead of adding 0
    assert {r["code"]: r["count"] for r in found["confidence"]["reasons"]} == {"unpriced": 1, "range_unknown": 2}

    [sent] = engine.send(cmd="session_csv", session=engine.session_id)
    rows = list(csv.reader(io.StringIO(sent["text"][1:]), delimiter=";"))
    assert [(row[2], row[11], row[12]) for row in rows[1:]] == [("Ice Cave", ALDUR, "1"), ("Ice Cave", RITES, "0")]
    assert "sem cotação" in rows[1][10]

    [history] = engine.send(cmd="history", range="all", session=engine.session_id)
    newest, oldest = history["runs"]
    assert (newest["league"], oldest["league"], oldest["unpriced_items"]) == (RITES, ALDUR, 1)
    junk = next(item for item in oldest["loot"] if item["id"] == "junk")
    assert (junk["unit"], junk["total"], junk["unpriced"], junk["source"]) == (None, 0.0, 3, "none")
    chaos = next(item for item in oldest["loot"] if item["id"] == "chaos")
    assert chaos["quotes"] == [{"quantity": 10, "unit": CHAOS[ALDUR], "source": "ninja", "quoted_at": NOW.isoformat(),
                                "rate": 400.0, "ninja": None, "firm": False}]


# Cost: an unpriced item is not counted as 0 either
STRATEGY = {"id": 1, "name": "Farm", "components": [
    {"kind": "catalog", "item_id": "chaos", "quantity": 4},
    {"kind": "manual", "label": "Waystone T15", "price": 60, "unit": "ex", "quantity": 1},
    {"kind": "manual", "label": "Taxa fixa", "price": 0.5, "unit": "div", "quantity": 1},
]}


def test_cost_of_a_league_without_quotes_is_marked_instead_of_zero_or_one_to_one(tmp_path, server):
    """Immediately after switching leagues (or on its first day), no quote or Ex/Div rate exists. The catalog item
    does not cost 0, and a price in exalted does not become the same number in divine."""
    engine = LeagueEngine(tmp_path)
    engine.send(cmd="league_set", league=ALDUR)
    engine.download()
    priced = price_profile(STRATEGY, engine.catalog)
    assert [(line.unpriced, line.total) for line in priced.lines] == [
        (False, pytest.approx(4 * CHAOS[ALDUR])), (False, pytest.approx(60 / 400)), (False, 0.5)]
    assert priced.unpriced == 0

    engine.send(cmd="league_set", league=RITES)  # Rites quotes have not arrived yet
    blind = price_profile(STRATEGY, engine.catalog)
    assert [(line.unpriced, line.total) for line in blind.lines] == [(True, 0.0), (True, 0.0), (False, 0.5)]
    assert (blind.unpriced, blind.total) == (2, 0.5)
    desk = CostDesk(engine.store, engine.catalog)  # the strategy list also says what was excluded
    desk.handle("profile_save", {"profile": {"name": "Farm", "components": STRATEGY["components"]}}, engine.tracker)
    assert [(p["cost"], p["cost_unpriced"]) for p in desk.profiles()] == [(0.5, 2)]
    again = RunCost.from_dict(blind.to_dict())  # the badge is saved with the cost frozen on the map
    assert [line.unpriced for line in again.lines] == [True, True, False]
    old = CostLine.from_dict({"label": "Antigo", "quantity": 1, "unit_divine": 0.0})  # cost saved before W7
    assert old.unpriced is False

    run = Run(1, "MapPit", 1, T0, cost=blind, league=RITES, league_confirmed=True)
    payload = engine._with_quality(engine.payloads.run(run, 0.0, True))
    assert payload["cost_unpriced"] == 2 and payload["cost"]["lines"][0]["unpriced"] is True
    assert payload["confidence"]["level"] == "approx"
    assert payload["confidence"]["reasons"] == [{
        "code": "cost_unpriced", "count": 2,
        "items": [
            {"id": "chaos", "name": "Chaos Orb", "quantity": 4},
            {"id": None, "name": "Waystone T15", "quantity": 1},
        ],
    }]
    assert confidence([], cost_unpriced=0)["level"] == "firm"


def test_consumed_item_without_quote_is_marked_in_the_suggested_cost(tmp_path, server):
    engine = LeagueEngine(tmp_path)
    engine.send(cmd="league_set", league=ALDUR)
    engine.download()
    engine.read(chaos=10, junk=5)
    engine.enter(1)
    engine.leave(chaos=12, junk=5)
    engine.read(chaos=8, junk=2)  # spent 4 chaos and 3 runes (unpriced) before the next map
    engine.enter(2)
    run = engine.tracker.current
    desk = CostDesk(engine.store, engine.catalog)
    desk.handle("run_cost", {"started_at": run.started_at.isoformat(), "seed": run.seed, "source": "suggestion"},
                engine.tracker)
    lines = {line.item_id: line for line in run.cost.lines}
    assert (lines["chaos"].unpriced, lines["chaos"].total) == (False, pytest.approx(4 * CHAOS[ALDUR]))
    assert (lines["junk"].unpriced, lines["junk"].total) == (True, 0.0)
