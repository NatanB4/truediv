"""G2 and G3 (user decisions from 30/11/2026): Div/h excludes only maps with "?" profit and says how many.
Missing prices on more than half the loot lines make profit "?".

Edge cases with handwritten expectations and random worlds checked against the independent rate_oracle.py: live engine
(tracker), database, history, receipt, CSV, sessions, stats, and median must agree. The real UI is verified by
tools/rate_contract.mjs using the sample in test_screen_contract.py.
"""

from datetime import timedelta
import math
import random

import pytest

from history_world import NOW, UNREADABLE, World, csv_rows, freeze, random_run
from rate_oracle import level
from test_engine_resilience import _engine
from test_period_totals import assert_same_everywhere
from test_run_check import BLOB, NOT_UTF8, poison
from truediv import confidence, coverage, run_level
from truediv.costs import CostLine, RunCost
from truediv.quality_store import CellStatus
from truediv.quotes import Stack, combined, stamped
from truediv.runs import Run
from truediv.store import ANY_LEAGUE

UNNAMED = "unique_unidentified"
LEAGUE = "Runes of Aldur"


def priced(quantity=1, unit=1.0):
    return stamped(quantity, unit, "ninja", "2026-11-20T00:00:00+00:00", 400.0)


def free(quantity=1):
    return stamped(quantity, None, "none")


def partial(have=10, missing=5):
    return combined(priced(have), free(missing))


@pytest.fixture
def world(tmp_path, monkeypatch):
    freeze(monkeypatch)
    built = World(_engine(tmp_path))
    yield built
    built.engine.store.close()


def mapa(loot, **extra):
    """One closed 10 min map (12 min window) with no cost, in the confirmed league."""
    def build(number, started):
        values = {"map_seconds": 600.0, "league": LEAGUE, "league_confirmed": True, **extra}
        return Run(number, "MapPit", 5000 + number, started, started + timedelta(minutes=12), loot=dict(loot), **values)

    return build


def add(world: World, session: int, loot, **extra) -> Run:
    """Another map in the session after those already there."""
    for _, run in world.maps:
        assert run.started_at < NOW - timedelta(minutes=19)
    minutes = 20 * (60 - len(world.maps))
    world.add(session, 1, mapa(loot, **extra), newest=timedelta(minutes=minutes))
    return world.maps[-1][1]


# G3: at what proportion of unpriced loot profit becomes "?"
CASES = [
    ("nenhuma pilha", {}, [], "firm"),
    ("1 de 1 sem preço", {"a": free()}, [], "unknown"),
    ("20 unidades, todas sem preço", {"a": free(20)}, [], "unknown"),
    ("tudo sem preço, 3 pilhas", {"a": free(), "b": free(), "c": free()}, [], "unknown"),
    ("metade exata: 1 de 2", {"a": priced(), "b": free()}, [], "approx"),
    ("metade exata: 2 de 4", {"a": priced(), "b": priced(), "c": free(), "d": free()}, [], "approx"),
    ("uma a mais que a metade: 2 de 3", {"a": priced(), "b": free(), "c": free()}, [], "unknown"),
    ("uma a mais que a metade: 3 de 5", {"a": priced(), "b": priced(), "c": free(), "d": free(), "e": free()}, [], "unknown"),
    ("menos da metade: 1 de 3", {"a": priced(), "b": priced(), "c": free()}, [], "approx"),
    ("a pilha que vale muito não compensa as outras: 2 de 3", {"a": priced(1, 900.0), "b": free(), "c": free()}, [], "unknown"),
    ("pilha em parte sem preço conta como com preço", {"a": partial()}, [], "approx"),
    ("parte quase toda sem preço: o preço por unidade é conhecido", {"a": partial(1, 999)}, [], "approx"),
    ("parcial e uma sem preço: 1 de 2", {"a": partial(), "b": free()}, [], "approx"),
    ("parcial e duas sem preço: 2 de 3", {"a": partial(), "b": free(), "c": free()}, [], "unknown"),
    ("cotação 0 gravada é preço", {"a": priced(3, 0.0)}, [], "firm"),
    ("linha sem nenhuma unidade não é loot", {"a": Stack(0, 1.0)}, [], "firm"),
    ("de antes da procedência, com valor", {"a": Stack(3, 0.5)}, [], "firm"),
    ("de antes da procedência, 0 é sem preço", {"a": Stack(3, 0.0)}, [], "unknown"),
    ("único a confirmar sozinho", {UNNAMED: free()}, [], "unknown"),
    ("um único a confirmar e uma pilha", {UNNAMED: free(), "a": priced()}, [], "approx"),
    ("dois únicos a confirmar são duas linhas: 2 de 3", {UNNAMED: free(2), "a": priced()}, [], "unknown"),
    ("dois únicos a confirmar e duas pilhas: 2 de 4", {UNNAMED: free(2), "a": priced(), "b": priced()}, [], "approx"),
    ('"não foi drop" na pilha sem preço', {"a": priced(), "b": free(), "c": free()}, ["b", "c"], "firm"),
    ('"não foi drop" na pilha com preço', {"a": priced(), "b": free()}, ["a"], "unknown"),
    ('"não foi drop" em tudo', {"a": free(), "b": free()}, ["a", "b"], "firm"),
    ('"não foi drop" desempata: 1 de 2', {"a": priced(), "b": free(), "c": free()}, ["c"], "approx"),
]


@pytest.mark.parametrize("name,loot,excluded,expected", CASES, ids=[case[0] for case in CASES])
def test_half_of_the_loot_without_price(world, name, loot, excluded, expected):
    session = world.session("A")
    add(world, session, {"divine": priced(5)})  # 5 div in 10 min, firm
    run = add(world, session, loot, excluded=excluded)
    assert level(world, run) == expected, "a régua independente concorda com o caso escrito à mão"
    profit = float(sum((stack.value for key, stack in loot.items() if key not in excluded), 0.0))
    counted = expected != "unknown"
    hour = (5 + profit) * 3 if counted else 30.0
    for active in (False, True):  # from the database and tracker
        if active:
            world.activate(session)
        message = world.history(session)
        totals, row = message["totals"], message["runs"][0]
        assert row["confidence"]["level"] == expected
        codes = {reason["code"]: reason["count"] for reason in row["confidence"]["reasons"]}
        assert codes.get("mostly_unpriced") == (1 if expected == "unknown" else None)
        assert totals["rate_map"] == pytest.approx(hour) and totals["rate_level"] == (expected if counted else "firm")
        assert (totals["coverage"]["counted"], totals["coverage"]["left_out"]) == ((2, 0) if counted else (1, 1))
        assert totals["loot_divine"] == pytest.approx(5 + profit), "o lucro total continua somando tudo"
        assert totals["confidence"]["level"] == expected, "com a marca combinada"
        receipt = world.send(cmd="session_receipt", session=session)
        assert (receipt["rate_map"], receipt["rate_level"]) == (pytest.approx(hour), totals["rate_level"])
        assert receipt["coverage"] == totals["coverage"] and receipt["confidence"]["level"] == expected
        rows = csv_rows(world.send(cmd="session_csv", session=session))
        assert [line["Conta no Div/h"] for line in rows] == ["sim", "sim" if counted else "não"]
        assert rows[1]["Confiança"] == {"firm": "firme", "approx": "estimado (~)", "unknown": "incompleto (?)"}[expected]
        assert ("mais da metade do loot sem cotação" in rows[1]["Motivos"]) is (expected == "unknown")
        strategy, = world.engine.stats.periods(session, world.engine.tracker, NOW, active, False, ANY_LEAGUE)["all"]["strategies"]
        assert (strategy["runs"], strategy["left_out"]) == ((2, 0) if counted else (1, 1))
        assert (strategy["div_per_hour_map"], strategy["rate_level"]) == (pytest.approx(hour), totals["rate_level"])
        world.engine.stats.invalidate()
    live = world.engine.tracker.session_stats(NOW)
    assert (live["rate_map"], live["rate_level"], live["coverage"]) == (pytest.approx(hour), totals["rate_level"], totals["coverage"])


def test_limit_and_reason_live_in_one_place():
    assert confidence.UNPRICED_SHARE == 0.5
    lines = [{"id": str(i), "reason": None, "unit": 1.0, "quantity": 1, "total": 1.0} for i in range(2)]
    missing = [{"id": f"m{i}", "reason": "unpriced", "unit": None, "quantity": 1, "total": 0.0} for i in range(3)]
    assert not confidence.mostly_unpriced([*lines, *missing[:2]]) and confidence.mostly_unpriced([*lines, *missing])
    assert not confidence.mostly_unpriced([])
    assert (run_level._PENDING, run_level._DISMISSED) == (CellStatus.PENDING, CellStatus.DISMISSED)


def test_cost_without_price_is_still_an_estimate(world):
    """The decision concerns loot. Unpriced cost, even all of it, makes profit "~"."""
    session = world.session("A")
    cost = RunCost("profile", [CostLine("Runa", 3, 0.0, "rune", "catalog", unpriced=True)], "T15", 1)
    add(world, session, {"a": priced()}, cost=cost)
    totals = world.history(session)["totals"]
    assert (totals["rate_level"], totals["coverage"]["left_out"]) == ("approx", 0)


# G2: the 29/11 review case
def test_review_case_two_equal_maps_one_without_price(world):
    """Two identical 50-div maps, one unpriced: Div/h was 300 with no badge. With only the priced map: 600."""
    session = world.session("A")
    add(world, session, {"a": priced(50)}, map_seconds=300.0)
    add(world, session, {"a": free(50)}, map_seconds=300.0)
    world.activate(session)
    totals = world.history(session)["totals"]
    assert totals["rate_map"] == pytest.approx(600.0)
    assert (totals["coverage"]["counted"], totals["coverage"]["left_out"], totals["rate_level"]) == (1, 1, "firm")
    assert world.engine.tracker.session_stats(NOW)["rate_map"] == pytest.approx(600.0)
    assert world.send(cmd="session_receipt", session=session)["rate_map"] == pytest.approx(600.0)


@pytest.mark.parametrize("extra,expected", [
    ({"missing_segments": 1}, "unknown"), ({"ended_at": None}, "unknown"), ({"stale_baseline_entries": [1]}, "approx"),
    ({"league_confirmed": False}, "approx"), ({"league": None, "league_confirmed": False, "since": -1}, "approx"),
    ({"league": None, "league_confirmed": False, "since": 1, "loot": {"a": Stack(4, 1.0)}}, "firm"),
    ({"league": None, "league_confirmed": False}, "approx"),
    ({"league": None, "league_confirmed": False, "excluded": ["a"]}, "approx"),
    ({"league": None, "league_confirmed": False, "loot": {"a": Stack(4, 1.0)}}, "firm"),
    ({"cost": RunCost("profile", [CostLine("Waystone", 1, 0.25)], "T15", 1)}, "firm"),
], ids=["sem leitura", "sem fim", "base velha", "liga não confirmada", "sem liga escolhida", "sem liga, de antes do registro",
        "sem liga, com procedência", "sem liga, com procedência, não foi drop", "de antes da liga", "com custo"])
def test_every_unknown_is_out_and_every_estimate_is_in(world, extra, expected):
    session = world.session("A")
    add(world, session, {"a": priced(2)})
    run = add(world, session, {"a": priced(4)})
    for key, value in extra.items():
        setattr(run, key, value)
    if "since" in extra:  # in minutes from the start of this map: since when the player has played without a chosen league
        world.without_league_since(run.started_at + timedelta(minutes=extra["since"]))
    world.engine.store.save(run, session)
    add(world, session, {"a": priced(2)})
    assert level(world, run) == expected
    for active in (False, True):  # from the database and tracker
        if active:
            world.activate(session)
        assert_same_everywhere(world, [session])
        totals = world.history(session)["totals"]
        assert totals["coverage"]["left_out"] == (expected == "unknown") and totals["rate_level"] == (
            "approx" if expected == "approx" else "firm")


def test_cells_to_check_take_the_map_out_until_they_are_solved(world):
    """Correction in between: visible cell is "?", discarded is "~", and undo returns to "?", on every screen."""
    session = world.session("A")
    add(world, session, {"a": priced(2)})
    run = add(world, session, {"a": priced(4)})
    world.activate(session)
    run = world.maps[-1][1]
    key = (run.started_at.isoformat(), run.seed)
    world.engine.quality.add_unknowns(1, key, 1, [(0, 0, 1, "x.png")], 0)
    world.engine.stats.invalidate()
    cell = world.engine.quality.cells(key)[0]["id"]
    for command, expected, left in ((None, "unknown", 1), ("cell_dismiss", "approx", 0), ("cell_restore", "unknown", 1)):
        if command:
            world.send(cmd=command, id=cell, confirm=True)
        assert level(world, run) == expected
        assert_same_everywhere(world, [session])
        totals = world.history(session)["totals"]
        assert totals["coverage"]["left_out"] == left
        stored = coverage.totals(coverage.stored_figures(world.engine.store.db, session)[session])
        for found in (world.engine.tracker.session_stats(NOW), stored):
            assert (found["coverage"]["left_out"], found["rate_level"]) == (left, "firm" if left else "approx")
        assert totals["rate_level"] == ("firm" if left else "approx")


def test_not_a_drop_moves_the_map_in_and_out_of_the_rate(world):
    session = world.session("A")
    add(world, session, {"a": priced(2)})
    run = add(world, session, {"a": priced(4), "b": free()})
    world.activate(session)
    run = world.maps[-1][1]
    key = {"started_at": run.started_at.isoformat(), "seed": run.seed}
    steps = [(None, None, "approx"), ("loot_exclude", "a", "unknown"), ("loot_restore", "a", "approx"), ("loot_exclude", "b", "firm")]
    for command, item, expected in steps:
        if command:
            world.send(cmd=command, item_id=item, **key)
        assert level(world, run) == expected
        assert_same_everywhere(world, [session])
        assert world.history(session)["totals"]["coverage"]["left_out"] == (expected == "unknown")


def test_open_map_waits_then_counts_or_is_left_out(world):
    session = world.session("A")
    add(world, session, {"a": priced(2)})
    world.activate(session)
    run = world.enter_map(seconds_ago=900)

    def shown():
        found = world.history(session)["totals"]
        state = world.engine.tracker.session_stats(NOW)
        receipt = world.send(cmd="session_receipt", session=session)
        assert found["coverage"]["counted"] == 1 and found["rate_map"] == pytest.approx(12.0), "o aberto vem à parte"
        assert receipt["coverage"] == state["coverage"] and receipt["rate_map"] == pytest.approx(state["rate_map"])
        return [state["coverage"][key] for key in ("counted", "left_out", "waiting")]

    assert shown() == [1, 0, 1], "aguardando a volta: nem entra nem é contado como de fora"
    world.return_with(5, seconds_ago=300)  # no price saved at the time: valued stack from before provenance tracking
    assert shown() == [2, 0, 0]
    run.loot = {"a": free(), "b": free(), "c": priced()}
    world._track()
    assert shown() == [1, 1, 0], "aberto, lido e com mais da metade sem preço"
    assert level(world, run) == "unknown"
    open_row = world.history(session)["totals"]["open"]
    assert (open_row["state"], open_row["confidence"]["level"]) == ("confirmed", "unknown")


# Only "?" maps: the rate does not exist anywhere
def test_only_unknown_maps_have_no_rate_anywhere(world):
    session = world.session("A")
    for _ in range(6):
        add(world, session, {"a": free(), "b": free(), "c": priced(3)})
    world.activate(session)
    totals = world.history(session)["totals"]
    receipt = world.send(cmd="session_receipt", session=session)
    live = world.engine.tracker.session_stats(NOW)
    for found in (totals, receipt, live):
        assert (found["rate_map"], found["rate_real"], found["rate_level"]) == (None, None, None)
        assert (found["rate_map_seconds"], found["rate_real_seconds"]) == (0, 0)
        assert (found["coverage"]["counted"], found["coverage"]["left_out"], found["coverage"]["confirmed"]) == (0, 6, 6)
    assert totals["loot_divine"] == receipt["profit_divine"] == 18.0, "o lucro total continua somando tudo"
    assert totals["confidence"]["level"] == receipt["confidence"]["level"] == "unknown"
    assert {row["Conta no Div/h"] for row in csv_rows(world.send(cmd="session_csv", session=session))} == {"não"}
    world.engine.publish(force=True)
    state = world.engine.emitted[-1]["stats"]["session"]
    assert (state["div_per_hour_map"], state["div_per_hour_real"], state["coverage"]["left_out"]) == (None, None, 6)
    stats = world.engine.stats.periods(session, world.engine.tracker, NOW, True, False, ANY_LEAGUE)["all"]
    for rows in ("by_map", "strategies", "by_level"):
        row, = stats[rows]
        assert (row["runs"], row["left_out"], row["rate_level"]) == (0, 6, None), rows
        assert (row["div_per_hour_map"], row["div_per_hour_real"], row["p50"], row["p50_low"]) == (None, None, None, None), rows
        assert (row["map_seconds"], row["real_seconds"]) == (0, 0), rows
    assert (stats["overall"]["runs"], stats["overall"]["left_out"], stats["overall"]["p50"]) == (0, 6, None)
    assert stats["overall"]["rate_level"] is None
    assert (stats["strategies"][0]["jackpot_rate"], stats["strategies"][0]["avg_cost"]) == (None, None)
    assert (stats["noise"], stats["map_noise"], stats["level_noise"]) == (None, None, None)
    assert (stats["time"]["runs"], stats["time"]["div_per_hour"], stats["time"]["rate_level"]) == (0, None, None)
    assert (stats["time"]["closed"], stats["time"]["left_out"]) == (6, 6), "só de mapas \"?\" não é um período sem mapas"
    assert world.engine.stats.leagues(session, world.engine.tracker) == [{"league": LEAGUE, "runs": 0, "left_out": 6}]


def test_session_with_only_unknown_maps_has_no_rate_in_the_comparison(world):
    for number in range(4):
        session = world.session(str(number))
        for _ in range(2):
            add(world, session, {"a": free()} if number < 3 else {"a": priced()})
    receipt = world.send(cmd="session_receipt", session=session)
    assert receipt["compare"]["sessions"] == 3 and receipt["compare"]["rate_p50"] is None
    assert receipt["compare"]["rate_sessions"] == 0
    assert receipt["compare"]["rate_better_than"] is None


def test_comparison_of_the_receipt_is_of_the_rates_that_the_screen_shows(world):
    """Through the engine path: rate, time, and badge for each previous session, calculated by hand."""
    for seconds, confirmed in ((600.0, True), (600.0, True), (480.0, True), (240.0, True), (600.0, False)):
        session = world.session(str(seconds))
        add(world, session, {"a": priced(6)}, map_seconds=seconds, league_confirmed=confirmed)
        add(world, session, {"a": free()}, map_seconds=3000.0)  # "?": its time is excluded from the rate
    short, own = world.session("curta"), world.session("esta")
    for value, seconds in ((priced(90), 299.0), (free(), 3000.0)):
        add(world, short, {"a": value}, map_seconds=seconds)
    assert world.send(cmd="session_receipt", session=short)["compare"]["rate_better_than"] is None
    add(world, own, {"a": priced(1)}, map_seconds=600.0)
    compare = world.send(cmd="session_receipt", session=own)["compare"]
    assert compare["rate_sessions"] == 4, "quantas sustentam a frase"
    assert (compare["sessions"], compare["rate_p50"]) == (6, pytest.approx(36.0))  # 36, 36, 45, and 36; exclude short ones
    assert (compare["rate_better_than"], compare["rate_level"]) == (0, "approx")
    world.engine.sessions.delete(next(row["id"] for row in world.engine.sessions.list() if row["name"] == "480.0"))
    assert world.send(cmd="session_receipt", session=own)["compare"]["rate_level"] == "approx", "a não confirmada"


# corrupted database row: the rate follows the map badge
@pytest.mark.parametrize("column,value,counted,mark", [
    ("loading_seconds", math.inf, 2, "approx"), ("hideout_seconds", "x", 2, "approx"), ("consumed_json", NOT_UTF8, 2, "approx"),
    ("stale_entries_json", "{", 2, "approx"), ("league", BLOB, 2, "approx"), ("excluded_json", "{", 2, "approx"),
    ("area", NOT_UTF8, 2, "approx"), ("missing_segments", "x", 1, "firm"), ("missing_segments", NOT_UTF8, 1, "firm"),
    ("loot_json", NOT_UTF8, 1, "firm"), ("cost_json", "{", 1, "firm"), ("map_seconds", math.inf, 1, "firm"),
], ids=lambda value: repr(value)[:24])
def test_damaged_row_has_the_same_rate_in_the_database_and_in_the_tracker(world, column, value, counted, mark):
    session = world.session("A")
    add(world, session, {"a": priced(2)})
    run = add(world, session, {"a": priced(4)})
    poison(world, run, column, value)
    lost = int(column in ("loot_json", "cost_json", "map_seconds"))
    for active in (False, True):
        if active:
            world.activate(session)
        stored = coverage.totals(coverage.stored_figures(world.engine.store.db, session)[session])
        receipt = world.send(cmd="session_receipt", session=session)
        found = [stored, receipt, world.history(session)["totals"]]
        if active:
            found.append(world.engine.tracker.session_stats(NOW))
        for part in found:
            assert (part["coverage"]["counted"], part["rate_level"], part["unreadable"]) == (counted, mark, lost)
            assert part["coverage"]["left_out"] == 2 - counted - lost, "o mapa que não dá para somar não é contado duas vezes"
            assert part["rate_map"] == pytest.approx(18.0 if counted == 2 else 12.0)
        stats = world.engine.stats.periods(session, world.engine.tracker, NOW, active, False, ANY_LEAGUE)["all"]
        assert (stats["overall"]["runs"], stats["overall"]["left_out"], stats["overall"]["rate_level"]) == (counted, 2 - counted - lost, mark)
        rows = csv_rows(world.send(cmd="session_csv", session=session))
        assert [row["Conta no Div/h"] for row in rows].count("sim") == counted
        assert all(row["Conta no Div/h"] == "não" for row in rows if row["Confiança"] == UNREADABLE)
        assert sum(row["Confiança"] == UNREADABLE for row in rows) == lost
        world.engine.stats.invalidate()


# one minimum time on both sides (UI: tools/rate_contract.mjs)
@pytest.mark.parametrize("seconds,exists", [(0, False), (59.999, False), (60.0, True), (60.001, True)])
def test_one_minute_is_enough_and_less_is_not(world, seconds, exists):
    assert (coverage.per_hour(1.0, seconds) is not None) is exists
    session = world.session("A")
    run = add(world, session, {"a": priced()}, map_seconds=seconds)
    run.ended_at = run.started_at + timedelta(seconds=seconds)
    world.engine.store.save(run, session)
    assert (world.history(session)["totals"]["rate_map"] is not None) is exists
    assert (world.send(cmd="session_receipt", session=session)["rate_real"] is not None) is exists
    group, = world.engine.stats.periods(session, world.engine.tracker, NOW, False, False, ANY_LEAGUE)["all"]["by_map"]
    assert (group["div_per_hour_map"] is not None) is (group["div_per_hour_real"] is not None) is exists
    assert (world.engine.stats.periods(session, world.engine.tracker, NOW, False, False, ANY_LEAGUE)["all"]["time"]["div_per_hour"]
            is not None) is exists


# Nothing is rewritten
def test_reading_the_numbers_writes_nothing(world):
    session = world.session("A")
    rng = random.Random(5)
    world.add(session, 12, lambda number, at: random_run(rng, number, at))
    for number in range(3):  # before provenance, league, and cost
        add(world, session, {"a": Stack(3, 0.5), "b": Stack(1, 0.0)}, league=None, league_confirmed=False)
    db = world.engine.store.db

    def dump():
        return [db.execute(f"SELECT * FROM {table} ORDER BY 1, 2").fetchall() for table in ("runs", "sessions", "unknown_cells", "inventory_reads")]

    before, changes = dump(), db.total_changes
    for scope in (session, "all"):
        for period in ("today", "week", "month", "all"):
            world.history(scope, period)
        world.send(cmd="stats", session=scope)
        world.send(cmd="map_drops", session=scope, range="all")
    world.send(cmd="session_receipt", session=session)
    world.send(cmd="session_csv", session=session)
    world.engine.sessions.list()
    assert dump() == before and db.total_changes == changes
