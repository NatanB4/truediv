"""G2 and G3 in stats (by map, strategy, level, and league), reveal median, and CSV, plus differential testing:
fixed-seed random worlds against the independent rate_oracle.py."""

from datetime import timedelta
from fractions import Fraction
import random

import pytest

from history_world import NOW, World, csv_rows, freeze, naive, random_cost
from rate_oracle import level, percentile, rate
from test_costs import FakeCatalog
from test_bad_reads import END, damage, with_cell
from test_engine_resilience import _engine
from test_run_check import poison
from test_period_totals import _correct_something, _random_world
from test_rate_rule import LEAGUE, add, free, mapa, priced
from truediv import coverage
from truediv.costs import CostLine, RunCost
from truediv.map_median import median_comparison
from truediv.run_level import live_level
from truediv.runs import Run
from truediv.store import ANY_LEAGUE


@pytest.fixture
def world(tmp_path, monkeypatch):
    freeze(monkeypatch)
    built = World(_engine(tmp_path))
    yield built
    built.engine.store.close()


# Stats, by league, and reveal median
def test_statistics_excludes_the_third_open_map_and_counts_it_in_its_scope(world):
    session = world.engine.session_id
    other = world.session("Earlier farm")
    world.add(session, 2)
    world.activate(session)
    world.enter_map().league = LEAGUE
    world.return_with(1)

    current = world.send(cmd="stats", session=session, league=LEAGUE)["periods"]["all"]
    assert current["overall"]["runs"] == 2
    assert current.get("open_maps", 0) == 1
    for scope, league in ((other, LEAGUE), (session, "Forbidden Rites")):
        period = world.send(cmd="stats", session=scope, league=league)["periods"]["all"]
        assert period.get("open_maps", 0) == 0


def test_each_league_has_its_own_count(world):
    session = world.session("A")
    add(world, session, {"a": priced()})
    add(world, session, {"a": free()})
    add(world, session, {"a": free()}, league="Forbidden Rites")
    damaged = add(world, session, {"a": priced()}, league="Estragada")  # unreadable: excluded from lists, as in all sums
    world.engine.store.db.execute("UPDATE runs SET map_seconds = 9e999 WHERE seed = ?", (damaged.seed,))
    world.engine.store.db.commit()
    world.activate(session)
    add(world, session, {"a": priced()}, league="Aberta").ended_at = None  # still open: it is not a league map yet
    world.engine.store.save(world.maps[-1][1], session)
    desk, tracker = world.engine.stats, world.engine.tracker
    found = {league: desk.periods(session, tracker, NOW, True, False, league)["all"]["overall"] for league in (LEAGUE, "Forbidden Rites")}
    assert [(row["runs"], row["left_out"]) for row in found.values()] == [(1, 1), (0, 1)]
    # a league with only "?" maps stays in the list (newest first), with its excluded count
    assert desk.leagues(session, tracker) == [{"league": "Forbidden Rites", "runs": 0, "left_out": 1},
                                              {"league": LEAGUE, "runs": 1, "left_out": 1}]


def test_percentiles_and_jackpots_ignore_the_unknown_maps(world):
    session = world.session("A")
    for value in (1.0, 1.2, 0.8, 1.1, 0.9, 1.0):
        add(world, session, {"a": priced(1, value)})
    for _ in range(6):  # excluded from everything: each used to be "0 profit" in the median
        add(world, session, {"a": free()})
    add(world, session, {"a": free(), "b": free(), "c": priced(1, 500.0)})  # it does not become a jackpot either
    stats = world.engine.stats.periods(session, world.engine.tracker, NOW, False, False, ANY_LEAGUE)["all"]
    row, = stats["by_map"]
    assert (row["runs"], row["left_out"], row["jackpots"]) == (6, 7, 0)
    assert (row["p25"], row["p50"], row["p75"]) == (pytest.approx(0.925), pytest.approx(1.0), pytest.approx(1.075))
    assert (row["base_p50"], stats["strategies"][0]["base_p50"], stats["strategies"][0]["jackpot_rate"]) == (
        pytest.approx(1.0), pytest.approx(1.0), 0)


def test_stats_mark_profit_and_average_cost_when_a_map_has_an_unpriced_cost(world):
    session = world.session("A")
    known = CostLine("Waystone", 1, 0.5)
    missing = CostLine("Runa", 1, 0.0, "rune", "catalog", unpriced=True)
    for loot in (1.5, 2.5, 3.5, 4.5):
        add(world, session, {"a": priced(1, loot)}, cost=RunCost("custom", [known]), area_level=79)
    add(world, session, {"a": priced(1, 5.5)}, cost=RunCost("custom", [known, missing]), area_level=79)
    add(world, session, {"a": free()}, cost=RunCost("custom", [CostLine("Waystone", 1, 10.0)]), area_level=79)

    stats = world.send(cmd="stats", session=session, league=LEAGUE)["periods"]["all"]
    strategy, = stats["strategies"]
    for row in (stats["overall"], *stats["by_map"], *stats["by_level"], strategy):
        assert (row["runs"], row["left_out"], row["p50"], row["rate_level"]) == (5, 1, 3.0, "approx")
    for row in (stats["overall"], *stats["by_map"], *stats["by_level"]):
        assert (row["p25"], row["p75"]) == (2.0, 4.0)
    for row in (*stats["by_map"], *stats["by_level"], strategy):
        assert (row["map_seconds"], row["real_seconds"]) == (3000.0, 3600.0)
        assert (row["div_per_hour_map"], row["div_per_hour_real"]) == (18.0, 15.0)
    assert (strategy["avg_cost"], strategy["avg_cost_level"]) == (0.5, "approx")


def test_jackpot_rate_and_no_jackpot_profit_are_of_the_maps_that_count(world):
    session = world.session("A")
    for value in (1.0, 1.2, 0.8, 1.1, 0.9, 1.0, 30.0):
        add(world, session, {"a": priced(1, value)})
    for _ in range(7):
        add(world, session, {"a": free()})
    stats = world.engine.stats.periods(session, world.engine.tracker, NOW, False, False, ANY_LEAGUE)["all"]
    row, strategy = stats["by_map"][0], stats["strategies"][0]
    assert (row["jackpots"], row["left_out"], strategy["jackpot_rate"]) == (1, 7, pytest.approx(1 / 7))
    assert row["base_p50"] == strategy["base_p50"] == pytest.approx(1.0)


def test_maps_of_a_level_are_the_ones_that_count(world):
    session = world.session("A")
    add(world, session, {"a": priced()}, area_level=79)
    add(world, session, {"a": free()}, area_level=79).area = "MapIceCave"
    world.engine.store.db.execute("UPDATE runs SET area = 'MapIceCave' WHERE seed = ?", (world.maps[-1][1].seed,))
    row, = world.engine.stats.periods(session, world.engine.tracker, NOW, False, False, ANY_LEAGUE)["all"]["by_level"]
    assert (row["maps"], row["runs"], row["left_out"]) == (1, 1, 1)


@pytest.mark.parametrize("pause", [False, True])
def test_time_split_of_the_maps_that_count_with_its_mark_and_the_gain_of_the_same_base(world, pause):
    """Gain uses the same basis as the rate. With the pause, Hideout time is excluded."""
    session = world.session("A")
    for league_confirmed in (True, False):  # one firm and one "~": rate and gains get a badge
        add(world, session, {"a": priced(3)}, hideout_seconds=60.0, loading_seconds=30.0, league_confirmed=league_confirmed)
    add(world, session, {"a": free()}, hideout_seconds=60.0, loading_seconds=300.0)  # "?": excluded from everything
    add(world, session, {"a": priced(9)}, loading_seconds=None)  # predates measurement: excluded from the division, but not "?"
    add(world, session, {"a": priced(9)}, missing_segments=1)
    time = world.engine.stats.periods(session, world.engine.tracker, NOW, False, pause, ANY_LEAGUE)["all"]["time"]
    assert (time["runs"], time["runs_measured"], time["left_out"], time["closed"]) == (3, 2, 2, 5)
    base = 2 * 720 - (120 if pause else 0)
    assert time["div_per_hour"] == pytest.approx(6 * 3600 / base) and time["rate_level"] == "approx"
    assert time["gain"]["loading"] == pytest.approx(6 * 3600 / (base - 60) - 6 * 3600 / base)
    assert (time["gain"]["hideout"] is None) is pause


def test_time_split_without_any_map_is_not_the_same_as_only_unknown_ones(world):
    session = world.session("A")
    desk, tracker = world.engine.stats, world.engine.tracker
    empty = desk.periods(session, tracker, NOW, False, False, ANY_LEAGUE)["all"]["time"]
    assert (empty["runs"], empty["closed"], empty["left_out"], empty["rate_level"]) == (0, 0, 0, None)
    add(world, session, {"a": free()})
    add(world, session, {"a": priced()}).ended_at = None  # no end: "?" and not a closed map
    world.engine.store.save(world.maps[-1][1], session)
    desk.invalidate()
    found = desk.periods(session, tracker, NOW, False, False, ANY_LEAGUE)["all"]["time"]
    assert (found["runs"], found["closed"], found["left_out"], found["rate_level"]) == (0, 1, 2, None)


def test_time_split_mark_is_of_the_measured_maps(world):
    session = world.session("A")
    add(world, session, {"a": priced(3)}, loading_seconds=30.0)
    add(world, session, {"a": priced(3)}, loading_seconds=None, league_confirmed=False)  # "~", but excluded from the division
    time = world.engine.stats.periods(session, world.engine.tracker, NOW, False, False, ANY_LEAGUE)["all"]["time"]
    assert (time["runs"], time["runs_measured"], time["rate_level"]) == (2, 1, "firm")


# the unreadable cell counts in rates as it does for the list badge
@pytest.mark.parametrize("column,how", [
    ("status", END), ("status", "'xyz'"), ("status", "CAST('labeled' AS BLOB)"), ("run_started_at", END), ("run_seed", "'x'")])
@pytest.mark.parametrize("active", [True, False])
def test_cell_that_does_not_read_takes_the_map_out_of_the_rates(world, column, how, active):
    first, second, run = with_cell(world)
    world.activate(first if active else second)

    def counted():
        world.engine.stats.invalidate()
        stats = world.send(cmd="stats", session=first, league=LEAGUE)
        rows = [stats["periods"]["all"]["by_map"][0], stats["periods"]["all"]["overall"], stats["leagues"][0]]
        totals = [world.history(first)["totals"], world.send(cmd="session_receipt", session=first)]
        if active:
            totals.append(world.engine.tracker.session_stats(NOW))
        return ({(row["runs"], row["left_out"]) for row in rows}
                | {(found["coverage"]["counted"], found["coverage"]["left_out"]) for found in totals})

    assert counted() == {(4, 0)}, "a célula rotulada não tira o mapa"
    damage(world, "unknown_cells", "status", "'pending'")
    damage(world, "unknown_cells", column, how)
    assert counted() == {(3, 1)}
    assert live_level(world.engine.store.db, run) == "unknown"
    damage(world, "unknown_cells", "status", "'labeled'")
    assert counted() == {(4, 0)}, "e volta quando a célula é conferida"
    level = lambda: world.send(cmd="stats", session=first, league=LEAGUE)["periods"]["all"]["overall"]["rate_level"]  # noqa: E731
    for status, expected in (("labeled", "firm"), ("dismissed", "approx"), ("labeled", "firm")):
        damage(world, "unknown_cells", "status", f"'{status}'")
        world.engine.stats.invalidate()
        assert level() == expected, "o nível guardado é refeito quando só a descartada muda"


def test_stored_level_is_redone_when_a_column_changes_to_a_value_of_the_same_hash(world):
    """hash(0) == hash(b""): unreadable missed entries leave the map at "?" and exclude it from rates."""
    session = world.session("A")
    add(world, session, {"a": priced()})
    run = add(world, session, {"a": priced()})

    def counted():
        world.engine.stats.invalidate()
        found = world.engine.stats.periods(session, world.engine.tracker, NOW, False, False, ANY_LEAGUE)["all"]["overall"]
        return found["runs"], found["left_out"]

    assert counted() == (2, 0)
    poison(world, run, "missing_segments", "")
    assert counted() == (1, 1)


# The demo uses the same rule
def test_demo_session_rate_and_level_follow_the_same_rule(tmp_path):
    from truediv.demo_quality import DemoQuality
    from truediv.demo_sessions import EMPTY_PERIOD
    from truediv.demo_stats import demo_stats
    from truediv.payloads import Payloads
    from truediv.runs import RunTracker
    from truediv.store import RunStore

    store, tracker = RunStore(tmp_path / "demo.db"), RunTracker()
    quality = DemoQuality(store, FakeCatalog(), Payloads(FakeCatalog()), tracker, lambda message: None)
    for number, loot in enumerate(({"a": priced(2)}, {"a": free()}, {"a": priced(5)})):
        tracker.runs.append(mapa(loot)(number, NOW - timedelta(hours=3 - number)))
    quality.quality.add_unknowns(1, (tracker.runs[2].started_at.isoformat(), tracker.runs[2].seed), 1, [(0, 0, 1, "x.png")])
    session = tracker.session_stats(NOW)
    assert (session["coverage"]["counted"], session["coverage"]["left_out"]) == (1, 2), "as células a conferir estão ligadas"
    for pause, real in ((False, 10.0), (True, 2 * 3600 / 660)):  # 2 div in a 12 min window, or in 10 min × 1.1 with the pause
        shown = demo_stats(NOW, session, pause)["session"]
        assert shown["div_per_hour_real"] == pytest.approx(real) and shown["div_per_hour_map"] == pytest.approx(12.0)
        assert shown["div_per_hour_real"] * shown["rate_real_seconds"] / 3600 == pytest.approx(session["rate_divine"])
        assert (shown["rate_level"], shown["coverage"]) == ("firm", session["coverage"])
    none = coverage.totals([])
    assert demo_stats(NOW, none, False)["session"]["div_per_hour_real"] is None
    for period in (EMPTY_PERIOD, *demo_stats(NOW, session, False)["periods"].values()):
        for part in (*period["by_map"], *period["strategies"], *period["by_level"], period["overall"], period["time"]):
            assert {"left_out", "rate_level"} <= part.keys()
        assert period["time"]["closed"] >= period["time"]["runs"]
    rows = [quality._with_quality(quality.payloads.run(run, run.map_seconds, False)) for run in tracker.runs]
    found = coverage.totals(quality._figures(rows))
    assert (found["coverage"]["counted"], found["coverage"]["left_out"], found["rate_map"]) == (1, 2, pytest.approx(12.0))
    store.close()


def _current(world: World, session: int, loot, **extra) -> Run:
    run = mapa(loot, **extra)(900, NOW - timedelta(minutes=15))
    run.ended_at = None
    world.engine.store.save(run, session)
    return run


def test_median_of_the_revelation_uses_only_the_maps_that_count(world):
    session, store = world.session("A"), world.engine.store
    for value in (2.0, 3.0, 4.0, 5.0, 6.0):
        add(world, session, {"a": priced(1, value)})
    for _ in range(8):
        add(world, session, {"a": free()})
    found = median_comparison(store, _current(world, session, {"a": priced(1, 8.0)}))
    assert (found["median"], found["runs"], found["confidence"], found["median_confidence"]) == (4.0, 5, "firm", "firm")
    assert store.loot_revelation_reference(_current(world, session, {"a": priced()})) == 1.0  # no strategy
    add(world, session, {"a": priced(1, 4.0)}, league_confirmed=False)  # "~": include it and flag it
    found = median_comparison(store, _current(world, session, {"a": priced(1, 8.0), "b": free()}))
    assert (found["median"], found["runs"], found["confidence"], found["median_confidence"]) == (4.0, 6, "approx", "approx")


def test_median_mark_is_of_the_maps_of_the_level_that_was_compared(world):
    session, store = world.session("A"), world.engine.store
    for value in (2.0, 3.0, 4.0, 5.0, 6.0):
        add(world, session, {"a": priced(1, value)}, area_level=79)
    add(world, session, {"a": priced(1, 4.0)}, area_level=80, league_confirmed=False)  # "~", but at another level
    found = median_comparison(store, _current(world, session, {"a": priced(1, 8.0)}, area_level=79))
    assert (found["level"], found["runs"], found["median_confidence"]) == (79, 5, "firm")
    found = median_comparison(store, _current(world, session, {"a": priced(1, 8.0)}, area_level=80))
    assert (found["level"], found["runs"], found["median_confidence"]) == (None, 6, "approx")


def test_map_with_unknown_profit_is_not_compared_with_the_median(world):
    session, store = world.session("A"), world.engine.store
    for value in (2.0, 3.0, 4.0, 5.0, 6.0):
        add(world, session, {"a": priced(1, value)})
    assert median_comparison(store, _current(world, session, {"a": free(), "b": free(), "c": priced()})) is None
    assert median_comparison(store, _current(world, session, {"a": priced()}, missing_segments=1)) is None
    run = _current(world, session, {"a": priced()})
    assert median_comparison(store, run)["kind"] == "below"
    world.engine.quality.add_unknowns(1, (run.started_at.isoformat(), run.seed), 1, [(0, 0, 1, "x.png")], 0)
    assert median_comparison(store, run) is None, "célula a conferir: o lucro é um piso"


def test_revelation_reference_ignores_the_unknown_maps(world):
    session, store = world.session("A"), world.engine.store
    cost = RunCost("profile", [CostLine("Waystone", 1, 0.1)], "T15", 1)
    for value in (2.0, 3.0, 4.0, 5.0, 6.0):
        add(world, session, {"a": priced(1, value)}, cost=cost)
    for _ in range(8):
        add(world, session, {"a": free()}, cost=cost)
    assert store.loot_revelation_reference(_current(world, session, {}, cost=cost)) == 4.0


# Differential test: fixed-seed random worlds against the independent criteria
def _groups(runs, key):
    found: dict = {}
    for run in runs:
        found.setdefault(key(run), []).append(run)
    return found


def assert_same_stats(world: World, session, pause: bool) -> None:
    """Per map, strategy, level, and overall: count, excluded count, rates, percentiles, and average cost."""
    engine, current = world.engine, world.engine.tracker.current
    stats = engine.stats.periods(session, engine.tracker, NOW, session == engine.session_id, pause, ANY_LEAGUE)["all"]
    runs = [run for run in world.chosen(session) if run is not current]

    def profile(run):
        return run.cost.profile_id if run.cost else None

    for rows, key, name in (("by_map", lambda run: (run.area, run.area_level, profile(run)), ("area", "area_level", "profile_id")),
                            ("strategies", lambda run: (profile(run),), ("profile_id",)),
                            ("by_level", lambda run: (run.area_level,), ("level",))):
        groups = _groups(runs, key)
        found = {tuple(row[field] for field in name): row for row in stats[rows]}
        assert found.keys() == groups.keys(), rows
        for group_key, group in groups.items():
            row, expected = found[group_key], rate(world, group, pause)
            counted = [run for run in group if level(world, run) != "unknown"]
            profits = [float(naive(run)["profit"]) for run in counted]
            assert (row["runs"], row["left_out"], row["rate_level"]) == (expected["counted"], expected["left_out"], expected["level"])
            # each row's time divides its rate, and is emitted even when the rate does not exist yet
            assert row["map_seconds"] == pytest.approx(expected["seconds"]), rows
            assert row["real_seconds"] == pytest.approx(expected["real_seconds"]), rows
            for rate_field, seconds_field in (("div_per_hour_map", "map_seconds"), ("div_per_hour_real", "real_seconds")):
                if row[rate_field] is not None:
                    assert row[rate_field] * row[seconds_field] / 3600 == pytest.approx(expected["profit"], rel=1e-9, abs=1e-9)
            enough = rows != "by_level" or len(counted) >= 5
            for field, value in (("div_per_hour_map", expected["rate_map"]), ("div_per_hour_real", expected["rate_real"]),
                                 ("p50", percentile(profits, 50))):
                assert row[field] == (pytest.approx(value, rel=1e-9, abs=1e-9) if enough and value is not None else None), (rows, field)
            if rows == "strategies" and counted:
                cost = sum((naive(run)["cost"] for run in counted), Fraction(0)) / len(counted)
                assert row["avg_cost"] == pytest.approx(float(cost), abs=1e-9)
    counted = [run for run in runs if level(world, run) != "unknown"]
    assert (stats["overall"]["runs"], stats["overall"]["left_out"]) == (len(counted), len(runs) - len(counted))
    if len(counted) >= 5:
        profits = [float(naive(run)["profit"]) for run in counted]
        assert [stats["overall"][f"p{q}"] for q in (25, 50, 75)] == pytest.approx([percentile(profits, q) for q in (25, 50, 75)], abs=1e-9)
    assert stats["overall"]["rate_level"] == rate(world, runs)["level"]
    time = stats["time"]
    assert (time["runs"], time["left_out"], time["rate_level"]) == (len(counted), len(runs) - len(counted), rate(world, runs)["level"])
    assert time["closed"] == sum(run.ended_at is not None for run in runs)


def assert_same_csv(world: World, session) -> None:
    """CSV columns give the UI's Div/h: sum the profit and minutes of eligible rows."""
    rows = [row for row in csv_rows(world.send(cmd="session_csv", session=session)) if row["Conta no Div/h"] == "sim"]
    expected = rate(world, world.chosen(session))
    profit = sum(float(row["Lucro (div)"].replace(",", ".")) for row in rows)
    minutes = sum(float(row["Minutos no mapa"].replace(",", ".")) for row in rows)
    assert len(rows) == expected["counted"]
    assert minutes * 60 == pytest.approx(expected["seconds"], abs=1e-4) and profit == pytest.approx(expected["profit"], abs=1e-6)
    marks = {row["Confiança"] for row in rows}
    assert marks <= {"firme", "estimado (~)"}
    assert (("estimado (~)" in marks) if rows else None) == (expected["level"] == "approx" if rows else None)


@pytest.mark.parametrize("seed", range(20, 32))
def test_random_worlds_match_the_oracle_everywhere(world, seed):
    rng = random.Random(seed)
    sessions = _random_world(world, rng)
    if seed % 2:  # in half the worlds, some league-less maps are from when the player already played without choosing one
        world.without_league_since(rng.choice(world.maps)[1].started_at)
    for step in range(3):
        for session in sessions:
            assert_same_stats(world, session, pause=step == 1)
            assert_same_csv(world, session)
            found, expected = coverage.totals(coverage.stored_figures(world.engine.store.db, session).get(session, [])), None
            if session != world.engine.session_id:
                expected = rate(world, world.chosen(session))
                assert (found["coverage"]["counted"], found["coverage"]["left_out"], found["rate_level"]) == (
                    expected["counted"], expected["left_out"], expected["level"])
        for run, row in zip(world.engine.tracker.runs, coverage.tracker_figures(world.engine.tracker, NOW), strict=True):
            assert row.level == level(world, run), "o nível de cada mapa no tracker é o do selo dele, mesmo fora da taxa"
        world.engine.publish(force=True)
        state = world.engine.emitted[-1]
        expected = rate(world, world.chosen(world.engine.session_id))
        for part in (state["session"], state["stats"]["session"]):
            assert (part["coverage"]["counted"], part["coverage"]["left_out"], part["rate_level"]) == (
                expected["counted"], expected["left_out"], expected["level"])
            assert part["rate_map_seconds"] == pytest.approx(expected["seconds"])
        shown = {(row["started_at"], row["seed"]): row["confidence"]["level"] for row in state["runs"] if row["state"] != "waiting"}
        for run in world.engine.tracker.runs[-30:]:
            key = (run.started_at.isoformat(), run.seed)
            assert key not in shown or shown[key] == level(world, run)
        for _ in range(rng.randint(1, 4) if world.maps else 0):
            _correct_something(world, rng)


def test_random_costs_are_the_ones_of_the_shared_world():
    """The random world has a cost with an unpriced line and a map without cost, so the oracle verifies "~" for cost."""
    costs = [random_cost(random.Random(seed)) for seed in range(40)]
    assert any(cost is None for cost in costs) and any(cost and cost.unpriced for cost in costs)
