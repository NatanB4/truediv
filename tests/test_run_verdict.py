"""Verdict for each saved map (truediv/run_check.py): when it is recomputed, what writes replace, and kinds of corruption
caught by only one part of the rule."""

from datetime import timedelta
import json
import math

import pytest

from history_world import World, freeze, plain_run
from test_engine_resilience import _engine
from test_run_check import NOT_UTF8, poison, two_sessions
from test_run_damage import DEEP, ask, raw
from truediv.costs import CostLine, RunCost
from truediv.map_median import median_comparison
from truediv.quotes import Stack
from truediv.run_check import aware, mark_of, unreadable
from truediv.runs import Run

LEAGUE = "Runes of Aldur"


@pytest.fixture
def world(tmp_path, monkeypatch):
    freeze(monkeypatch)
    built = World(_engine(tmp_path))
    yield built
    built.engine.store.close()


# N1: the column already replaced is no longer unreadable
COLUMNS = [
    # column, corruption, map field, other value, neutral value, neutral value as stored
    ("missing_segments", "x", "missing_segments", 0, 1, 1), ("missing_segments", math.inf, "missing_segments", 2, 1, 1),
    ("excluded_json", "{", "excluded", ["divine"], [], "[]"), ("consumed_json", "{", "consumed", {"a": Stack(1, 1.0)}, {}, "{}"),
    ("stale_entries_json", NOT_UTF8, "stale_baseline_entries", [1], [], "[]"), ("deaths", "x", "deaths", 4, 0, 0),
    ("entries", "x", "entries", 3, 1, 1), ("hideout_seconds", math.inf, "hideout_seconds", 5.0, 0.0, 0.0),
    ("loading_seconds", "x", "loading_seconds", 5.0, None, None), ("death_seconds", "x", "death_seconds", 5.0, None, None),
    ("league", NOT_UTF8, "league", "Forbidden Rites", None, None), ("league_confirmed", "x", "league_confirmed", True, False, 0),
]


@pytest.mark.parametrize("column,value,field,other,neutral,saved", COLUMNS, ids=lambda value: repr(value)[:20])
def test_column_that_changed_and_came_back_to_the_neutral_value_is_saved(world, column, value, field, other, neutral, saved):
    """Two writes with no query between them (player deletes and undoes). The second skipped the column,
    leaving the first value in the database."""
    _, second = two_sessions(world)
    poison(world, world.maps[-1][1], column, value)
    untouched = raw(world, column)
    world.activate(second)
    store, run = world.engine.store, world.engine.tracker.runs[-1]
    store.save(run, second)
    assert raw(world, column) == untouched, "sem mudar nada, os bytes ficam"

    def found():
        return store.db.execute(f"SELECT {column} FROM runs WHERE seed = ?", (run.seed,)).fetchone()[0]

    for number in (other, neutral, other, neutral):
        setattr(run, field, number)
        store.save(run, second)
        assert raw(world, column) != untouched
    assert found() == saved
    assert world.history(second)["totals"]["unreadable"] == 0
    assert [row["damaged"] for row in world.history(second)["runs"] if row["seed"] == run.seed] == [False]


def test_the_other_unreadable_columns_stay_when_one_of_them_changes(world):
    _, second = two_sessions(world)
    victim = world.maps[-1][1]
    poison(world, victim, "consumed_json", NOT_UTF8)
    poison(world, victim, "deaths", "x")
    before = raw(world, "consumed_json")
    world.activate(second)
    run = world.engine.tracker.runs[-1]
    for deaths in (2, 0, 1, 0):
        run.deaths = deaths
        world.engine.store.save(run, second)
        assert raw(world, "consumed_json") == before
    assert world.engine.store.db.execute("SELECT deaths FROM runs WHERE seed = ?", (run.seed,)).fetchone() == (0,)


def test_level_that_does_not_read_stays_while_the_map_has_none(world):
    """The saved level takes precedence over an empty one (`COALESCE`). Saving without a level does not replace the column."""
    _, second = two_sessions(world)
    poison(world, world.maps[-1][1], "area_level", "abc")
    before = raw(world, "area_level")
    world.activate(second)
    run = world.engine.tracker.runs[-1]
    for _ in range(2):
        world.engine.store.save(run, second)
    assert raw(world, "area_level") == before
    run.area_level = 79
    world.engine.store.save(run, second)
    assert world.engine.store.db.execute("SELECT area_level FROM runs WHERE seed = ?", (run.seed,)).fetchone() == (79,)


def test_exclude_and_restore_in_the_same_turn_leaves_the_item_in_the_loot(world):
    _, second = two_sessions(world)
    victim = world.maps[-1][1]
    victim.missing_segments = 1  # partial: excluded from stats queries, which rechecked the row
    world.engine.store.save(victim, second)
    poison(world, victim, "excluded_json", "{")
    world.activate(second)
    key = {"started_at": victim.started_at.isoformat(), "seed": victim.seed, "item_id": "divine"}
    world.engine.commands.put({"cmd": "loot_exclude", **key})
    world.engine.commands.put({"cmd": "loot_restore", **key})
    world.engine._handle_commands()
    row = world.engine.store.db.execute("SELECT excluded_json, loot_divine FROM runs WHERE seed = ?", (victim.seed,)).fetchone()
    assert row == ("[]", 1.0) and world.engine.tracker.runs[-1].excluded == []


# Cached verdict: hash(0) == hash("") and hash(inf) == hash(314159)
@pytest.mark.parametrize("column,good,bad,kept", [
    ("deaths", 0, "", True), ("missing_segments", 0, "", True), ("hideout_seconds", 0.0, "", True), ("league_confirmed", 0, "", True),
    ("entries", 0, "", True), ("map_seconds", 314159.0, math.inf, False), ("loot_divine", 314159, math.inf, False),
    ("hideout_seconds", -314159.0, -math.inf, True), ("map_seconds", 0, "", False), ("deaths", 0, b"", True),
])
def test_verdict_is_redone_when_the_column_changes_to_a_value_of_the_same_hash(world, column, good, bad, kept):
    assert hash(good) == hash(bad)
    first, _ = two_sessions(world)
    victim = world.maps[1][1]
    if column == "loot_divine":
        # Save the items and consistent total first. Only the total changes in the collision.
        victim.loot = {"divine": Stack(1, good)}
        world.engine.store.save(victim, first)
    else:
        poison(world, victim, column, good)
    assert [row["damaged"] for row in world.history(first)["runs"]] == [False] * 4
    poison(world, victim, column, bad)
    page = world.history(first)
    assert page["totals"]["unreadable"] == int(not kept)
    assert sorted(row["damaged"] for row in page["runs"]) == ([False] * 3 + [True] if kept else [False] * 3)


def test_mark_of_a_row_tells_apart_what_the_hash_of_the_row_does_not():
    assert len({mark_of((value,)) for value in (0, b"", math.inf, 314159, None, b"0", b"\xff", -1, -2)}) == 9
    assert mark_of((1, b"ab", None)) == mark_of((1, b"ab", None))


# What each part of the rule catches on its own
@pytest.mark.parametrize("value", ["texto", 1.5, b"\x01", math.inf])
def test_seed_that_does_not_read_takes_the_map_out(world, value):
    first, second = two_sessions(world)
    poison(world, world.maps[1][1], "seed", value)
    assert [world.history(scope)["totals"]["unreadable"] for scope in (first, second, "all")] == [1, 0, 1]
    assert world.history(first)["totals"]["runs"] == 3


@pytest.mark.parametrize("column", ["started_at", "ended_at"])
@pytest.mark.parametrize("broken", [b"2026-11-26\xff20:00:00-03:00", b"2026-11-26\xe220:00:00-03:00"])
def test_bad_byte_in_the_separator_of_a_date_is_not_a_date(world, column, broken):
    """Python accepts any character in place of "T", even the replacement for an invalid byte."""
    first, _ = two_sessions(world)
    poison(world, world.maps[1][1], column, bytearray(broken))
    assert world.history(first)["totals"]["unreadable"] == 1
    replaced = world.engine.store.db.execute("SELECT CAST(? AS TEXT)", (broken,)).fetchone()[0]
    with pytest.raises(ValueError):
        aware(replaced)
    assert aware("2026-11-26T20:00:00-03:00") == aware("2026-11-26 20:00:00-03:00")


def test_map_that_does_not_read_is_only_unreadable_and_comes_out_as_text(world):
    first, _ = two_sessions(world)
    victim = world.maps[1][1]
    poison(world, victim, "consumed_json", "{")  # a secondary field on a map already outside the sum does not flag anything
    poison(world, victim, "loot_json", "{")
    poison(world, victim, "area", b"Map\xffPit")
    poison(world, victim, "started_at", b"2026-11-26T20:00:00-03:00")
    db = world.engine.store.db
    (started, seed, area), = unreadable(db, first)
    assert (started, seed, type(started), type(area)) == ("2026-11-26T20:00:00-03:00", victim.seed, str, str) and area.startswith("Map")
    assert db.check.damaged == {}
    assert RunCost.from_json(DEEP) is None, "custo aninhado demais é custo ilegível, não um erro"


@pytest.mark.parametrize("value", [NOT_UTF8, b"Runes of Aldur", bytearray(b"Runes of Aldur\xff"), None])
def test_map_of_unreadable_league_is_one_without_league_in_the_drops_and_in_the_medians(world, value):
    """With no readable league, the map is "not recorded" in the drops table, median, and reveal reference.
    It remains present in all three."""
    session, cost = world.session("A"), RunCost("profile", [CostLine("Waystone", 1, 0.5)], "T15", 1)

    def build(number, started):
        run = plain_run(number, started)
        run.cost, run.loot = cost, {"divine": Stack(number, 1.0)}
        return run

    world.add(session, 6, build)
    for _, run in world.maps[1:]:  # the first stays in its own league
        poison(world, run, "league", value)
    store = world.engine.store

    def asked(league):
        started = world.maps[-1][1].started_at + timedelta(hours=1)
        return Run(99, "MapPit", 99, started, started + timedelta(minutes=5), map_seconds=300.0,
                   loot={"divine": Stack(8, 1.0)}, cost=cost, league=league, league_confirmed=True)

    drops = {league: world.send(cmd="map_drops", session=session, range="all", league=league)["maps"] for league in ("unknown", LEAGUE)}
    assert [sum(row["runs"] for row in rows) for rows in drops.values()] == [5, 1]
    found = median_comparison(store, asked(None))
    assert (found["runs"], found["median"], found["profit"]) == (5, 3.5, 7.5)
    assert store.loot_revelation_reference(asked(None)) == 4.0
    assert median_comparison(store, asked(LEAGUE)) is None and store.loot_revelation_reference(asked(LEAGUE)) == 1.0


@pytest.mark.parametrize("column,value", [("excluded_json", "{"), ("excluded_json", b"[]"), ("hideout_seconds", "x"), ("area_level", "abc")])
def test_median_with_a_map_of_unreadable_secondary_field(world, column, value):
    session = world.session("A")
    world.add(session, 6)
    poison(world, world.maps[2][1], column, value)
    started = world.maps[-1][1].started_at + timedelta(hours=1)
    run = Run(99, "MapPit", 99, started, None, map_seconds=300.0, loot={"divine": Stack(2, 1.0)},
              cost=world.maps[0][1].cost, league=LEAGUE, league_confirmed=True)
    found = median_comparison(world.engine.store, run)
    assert (found["runs"], found["median"]) == (6, pytest.approx(1 - 0.0324))


@pytest.mark.parametrize("column,value", [("consumed_json", "{"), ("deaths", "x"), ("league", NOT_UTF8)])
def test_overlay_marks_the_map_of_the_tracker_that_has_an_unreadable_field(world, column, value):
    """The session badge comes from the tracker maps, independently of the list. The badge travels with the map."""
    _, second = two_sessions(world)
    world.activate(second)
    ask(world, cmd="state")
    assert next(m for m in world.engine.emitted if m["type"] == "state")["confidence"]["level"] == "firm"
    poison(world, world.maps[5][1], column, value)
    world.activate(second)
    ask(world, cmd="state")
    state = next(m for m in world.engine.emitted if m["type"] == "state")
    assert state["confidence"]["level"] == "approx"
    assert "damaged" in {reason["code"] for reason in state["confidence"]["reasons"]}
    shown = [run for run in state["runs"] if run["damaged"]]
    assert [run["seed"] for run in shown] == [world.maps[5][1].seed] and shown[0]["confidence"]["level"] == "approx"
    assert json.loads(json.dumps(state, allow_nan=False))["session"]["unreadable"] == 0
