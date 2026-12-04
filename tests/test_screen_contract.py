"""UI contract: messages from the real engine, with expectations from the naive calculation. tools/coverage_test.mjs
passes them to the real `useRunHistory.js`, coverage.js, rates.js, and confidence.js. The rules on both sides
(what goes into Div/h, its badge, and minimum time) cannot diverge without failing one of the two tests."""

from datetime import timedelta
from fractions import Fraction
import json
import os
from pathlib import Path
import random

import pytest

from history_world import NOW, PERIODS, World, freeze, naive, naive_sum, random_run
from rate_oracle import MINUTE, level, rate, seconds, state
from test_engine_resilience import _engine
from test_period_totals import _naive_loot
from truediv import history_cache
from truediv.confidence import Reason, combine
from truediv.coverage import per_hour
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.session_receipt import RATE_FIRM_SECONDS, RATE_MIN_SECONDS

FIXTURE = Path(__file__).parent / "fixtures" / "history_totals.json"
_ROW = ("number", "started_at", "seed", "name", "league", "loot_divine", "cost_divine", "profit_divine", "seconds", "deaths",
        "state", "active")
_ITEM = ("id", "quantity", "unit", "total", "unpriced", "recorded", "quotes")
_SESSION = ("rate_divine", "rate_map_seconds", "rate_real_seconds", "rate_level", "coverage", "session_seconds")


@pytest.fixture
def world(tmp_path, monkeypatch):
    freeze(monkeypatch)
    built = World(_engine(tmp_path))
    yield built
    built.engine.store.close()


def _row(run: dict | None) -> dict | None:
    return run and {**{key: run[key] for key in _ROW if key in run}, "confidence": run["confidence"],
                    "loot": [{key: item[key] for key in _ITEM} for item in run["loot"]]}


def _history(world: World, scope, period: str) -> dict:
    message = world.history(scope, period)
    older = {**message["older"], "loot": [{key: item[key] for key in _ITEM} for item in message["older"]["loot"]]}
    return {**message, "runs": [_row(run) for run in message["runs"]], "older": older}


def _state(world: World) -> dict:
    world.engine.publish(force=True)
    state = world.engine.emitted[-1]
    return {"type": "state", "session_info": {"id": state["session_info"]["id"]}, "current": _row(state["current"]),
            "runs": [_row(run) for run in state["runs"]], "session": {key: state["session"][key] for key in _SESSION},
            "stats": {"session": state["stats"]["session"]}}


def _map_rate(world: World, run) -> dict:
    """Div/h for one map by hand: the value (None when no rate exists), badge, and reason for its absence."""
    mark, where, spent = level(world, run), state(world, run), seconds(world, run)
    blocked = where if where != "confirmed" else "unknown" if mark == "unknown" else ""
    value = float(naive(run)["profit"] * 3600 / Fraction(spent)) if not blocked and spent >= MINUTE else None
    return {"key": f"{run.started_at.isoformat()}|{run.seed}", "value": value, "level": None if blocked else mark,
            "blocked": blocked, "confidence": mark if where != "waiting" else None}


def _scene(world: World, name: str, messages: list[dict], choice, scope, period: str = "all") -> dict:
    """`messages` in UI arrival order. Expected values are what the engine has now, by the naive sum."""
    runs = world.chosen(scope, period)
    rows = world.engine._history_runs(None, None if scope == "all" else scope)
    chosen = {(run.started_at.isoformat(), run.seed) for run in runs}
    parts = [row["confidence"] for row in rows if (row["started_at"], row["seed"]) in chosen
             and (row["state"], row["confidence"]["level"]) != ("waiting", "firm")]  # without the return, no map is firm yet
    leagues = {run.league for run in runs}
    last = [message for message in messages if message["type"] == "state"][-1]
    return {"name": name, "stale": last != _state(world),  # the last `state` predates what the expectation describes
             "choice": choice, "range": period, "messages": messages, "expected": naive_sum(runs),
            "rate": rate(world, runs), "session": rate(world, world.chosen(world.engine.session_id)),
            "maps": [_map_rate(world, run) for run in runs],
            "confidence": combine(parts) if parts else None, "loot": _naive_loot(runs), "mixed": len(leagues) > 1}


def _scenes(world: World, count: int) -> list[dict]:
    """Two sessions with `count` maps in the active one and the in-progress map in each `history`/`state` order."""
    rng = random.Random(29)
    # The league-less maps here have provenance saved: they were run without a league and are never firm. The engine
    # records when that starts at the first map (here they go directly into the database, so include the date).
    world.without_league_since(NOW - timedelta(days=365))
    first, second = world.session("Antiga"), world.session("Atual")
    world.add(first, 4, lambda number, at: random_run(rng, number, at), newest=timedelta(days=9), step=timedelta(days=2))
    world.add(second, count, lambda number, at: random_run(rng, number, at), newest=timedelta(minutes=30),
              step=timedelta(minutes=40000 / count))
    world.activate(second)
    found = []

    def every(name: str, messages=None) -> None:
        for choice, scope in (("active", second), ("all", "all")):
            sent = messages[choice] if messages else [_state(world), _history(world, scope, "all")]
            found.append(_scene(world, f"{name} ({choice})", sent, choice, scope))

    def both() -> dict:
        return {"active": _history(world, second, "all"), "all": _history(world, "all", "all")}

    every("sem mapa aberto")
    for period in PERIODS:
        found.append(_scene(world, f"período {period}", [_state(world), _history(world, second, period)], "active", second, period))
    found.append(_scene(world, "outra sessão", [_state(world), _history(world, first, "all")], first, first))
    before, old_state = both(), _state(world)
    world.enter_map(seconds_ago=300)
    every("mapa novo só no state", {choice: [old_state, before[choice], _state(world)] for choice in before})
    every("mapa novo só no history", {choice: [old_state, message] for choice, message in both().items()})
    before, old_state = both(), _state(world)
    world.return_with(5, seconds_ago=200)
    every("volta lida: state depois", {choice: [old_state, before[choice], _state(world)] for choice in before})
    every("volta lida: history depois", {choice: [old_state, message] for choice, message in both().items()})
    before, old_state = both(), _state(world)
    for event in (AreaGenerated(NOW - timedelta(seconds=120), "MapPit", 88), AreaLoaded(NOW - timedelta(seconds=120), "MapPit", 88)):
        world.engine.tracker.feed(event)
    world._track()
    every("fechou e abriu outro: state depois", {choice: [old_state, before[choice], _state(world)] for choice in before})
    every("fechou e abriu outro: history depois", {choice: [old_state, message] for choice, message in both().items()})
    every("os dois juntos")
    # correction in between: one map loses its price ("não foi drop"), another gains a cell to review
    before, old_state = both(), _state(world)
    for run in world.engine.tracker.runs[:2]:
        key = {"started_at": run.started_at.isoformat(), "seed": run.seed}
        for item in sorted(run.loot):
            if item not in run.excluded and any(lot.unit is not None for lot in run.loot[item].lots):
                world.send(cmd="loot_exclude", item_id=item, **key)
    world.engine.quality.add_unknowns(1, (world.engine.tracker.runs[2].started_at.isoformat(), world.engine.tracker.runs[2].seed), 1,
                                      [(0, 0, 1, "x.png")], 0)
    every("depois de corrigir dois mapas", {choice: [old_state, before[choice], _state(world), both()[choice]] for choice in before})
    # only "?" maps in the session: no rate
    for run in world.engine.tracker.runs:
        if run is not world.engine.tracker.current:
            run.missing_segments = run.missing_segments or 1
            world.engine.store.save(run, second)
    world.engine.tracker.version += 1
    every('só mapas "?"')
    # new session with only the in-progress map, no uncertainty: no badge yet; with the return read, it is firm
    second = world.session("Só esperando")
    world.activate(second)
    run = world.enter_map(seconds_ago=100)
    run.league_confirmed = True
    world._track()
    every("só o mapa esperando a volta")
    world.return_with(5, seconds_ago=20)
    every("a volta dele lida")
    return found


def _contract(world: World) -> dict:
    """Samples that are not messages: minimum rate time and badge reason order."""
    times = (0.0, 1.0, 59.0, 59.999999, 60.0, 60.000001, 61.0, 299.0, 3600.0, 12345.678)
    return {"scenes": _scenes(world, 7), "reasons": [reason.value for reason in Reason],
            "shown_rate": [RATE_MIN_SECONDS, RATE_FIRM_SECONDS],
            "per_hour": [[profit, spent, per_hour(profit, spent)] for profit in (0.0, 1.5, -2.25, 700.0) for spent in times]}


def _close(found, expected) -> bool:
    if isinstance(expected, dict):
        return isinstance(found, dict) and found.keys() == expected.keys() and all(_close(found[k], expected[k]) for k in expected)
    if isinstance(expected, list):
        return isinstance(found, list) and len(found) == len(expected) and all(map(_close, found, expected))
    if isinstance(expected, float) and isinstance(found, (int, float)):
        return abs(found - expected) <= 1e-9 * max(1.0, abs(expected))
    return found == expected


def test_screen_fixture_is_what_the_engine_sends_today(world, monkeypatch):
    """The UI tests the sample from this engine. To regenerate it after changing the contract, run this test
    with TRUEDIV_WRITE_FIXTURE=1."""
    monkeypatch.setattr(history_cache, "HISTORY_LIMIT", 3)
    made = json.loads(json.dumps(_contract(world), allow_nan=False))
    if os.environ.get("TRUEDIV_WRITE_FIXTURE"):
        FIXTURE.write_text(json.dumps(made, ensure_ascii=False, separators=(",", ":")), encoding="utf-8", newline="\n")
    assert _close(made, json.loads(FIXTURE.read_text(encoding="utf-8")))


def test_fixture_covers_every_kind_of_map(world, monkeypatch):
    """The sample proves the contract only with all cases: firm, "~", read "?", partial, and waiting maps."""
    scenes = json.loads(FIXTURE.read_text(encoding="utf-8"))["scenes"]
    kinds = {(row["blocked"], row["level"]) for scene in scenes for row in scene["maps"]}
    assert kinds >= {("", "firm"), ("", "approx"), ("unknown", None), ("partial", None), ("waiting", None)}
    assert {scene["rate"]["level"] for scene in scenes} == {"firm", "approx", None}
    assert any(scene["rate"]["left_out"] for scene in scenes)
