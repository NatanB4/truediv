"""G1 of the 29/11 review: with more than 500 maps, the UI summed only the 500 listed maps.

UI = receipt = CSV = session list = stats = overlay for profit, loot, cost, deaths, and count, using the naive
sum from tests/history_world.py as the benchmark. The actual UI is verified in tools/coverage_test.mjs.
"""

from datetime import timedelta, timezone
import random

import pytest

from history_world import (BRT, NOW, PERIODS, World, card, csv_sum, freeze, naive_sum, plain_run, random_run, same,
                           screen)
from rate_oracle import level, rate, seconds
from test_engine_resilience import _engine
from truediv import history_cache
from truediv.confidence import combine
from truediv.coverage import RunState
from truediv.quality_store import CellStatus
from truediv.quotes import stamped
from truediv.runs import Stack
from truediv.stats import samples
from truediv.store import ANY_LEAGUE, HISTORY_LIMIT


@pytest.fixture
def world(tmp_path, monkeypatch):
    freeze(monkeypatch)
    built = World(_engine(tmp_path))
    yield built
    built.engine.store.close()


def _loot_rows(message: dict) -> dict:
    """Loot panel: per item, sum the list's lines and those the engine sends for maps outside the list."""
    found: dict[str, list] = {}
    for item in [item for run in message["runs"] for item in run["loot"]] + message["older"]["loot"]:
        row = found.setdefault(item["id"], [0, 0.0, 0])
        row[0], row[1], row[2] = row[0] + item["quantity"], row[1] + item["total"], row[2] + item["unpriced"]
    return found


def _naive_loot(runs) -> dict:
    found: dict[str, list] = {}
    for run in runs:
        for key, stack in run.loot.items():
            if key not in run.excluded:
                row = found.setdefault(key, [0, 0.0, 0])
                row[0], row[1], row[2] = row[0] + stack.quantity, row[1] + stack.value, row[2] + stack.unpriced
    return found


def _states(world, runs) -> dict:
    engine = world.engine
    current, found = engine.tracker.current, {state.value: 0 for state in RunState}
    for run in runs:
        waiting = run is current and engine.tracker.waiting
        partial = run.missing_segments or (run.ended_at is None and run is not current)
        found["waiting" if waiting else "partial" if partial else "confirmed"] += 1
    expected = rate(world, runs)
    return {**found, "counted": expected["counted"], "left_out": expected["left_out"]}


def assert_same_everywhere(world: World, sessions: list[int]) -> None:
    """All surfaces against the naive sum: each session and "all sessions", for each period."""
    engine = world.engine
    listed = {row["id"]: row for row in engine.sessions.list()}
    for scope in [*sessions, "all"]:
        for period, since in PERIODS.items():
            runs, message = world.chosen(scope, period), world.history(scope, period)
            expected, totals, live = naive_sum(runs), message["totals"], message["totals"]["open"]
            assert same(screen(message), expected), (scope, period, screen(message), expected)
            assert message["total"] == len(runs) and len(message["runs"]) == min(len(runs), history_cache.HISTORY_LIMIT)
            # coverage and rate: only eligible maps, with profit and time from the same maps
            current = engine.tracker.current
            closed = [run for run in runs if run is not current]
            assert totals["coverage"] == _states(world, closed), (scope, period)
            assert (live and live["state"]) == next((s for s, n in _states(world, [current]).items() if n), None) \
                if current in runs else live is None
            assert_same_rate(totals, rate(world, closed), (scope, period))
            spent = totals["map_seconds"] + (live["seconds"] if live else 0.0)
            assert spent == pytest.approx(sum(seconds(world, run) for run in runs))
            # loot panel and leagues: the list plus maps outside it
            loot, naive_loot = _loot_rows(message), _naive_loot(runs)
            assert loot.keys() == naive_loot.keys()
            for key, row in naive_loot.items():
                assert (loot[key][0], loot[key][2]) == (row[0], row[2]), (scope, period, key)
                assert loot[key][1] == pytest.approx(row[1], abs=1e-6)
            leagues = [run["league"] for run in message["runs"]]
            leagues += [row["league"] for row in message["older"]["leagues"] for _ in range(row["maps"])]
            assert sorted(map(str, leagues)) == sorted(str(run.league) for run in runs)
            assert message["older"]["maps"] == len(runs) - len(message["runs"])
            # confidence: each map's confidence combined by the same function used in the receipt and session
            every = engine._history_runs(since.isoformat() if since else None, None if scope == "all" else scope)
            parts = [run["confidence"] for run in every
                     if live is None or (run["started_at"], run["seed"]) != (live["started_at"], live["seed"])]
            lost = totals["unreadable"]
            assert_same_confidence(totals["confidence"], combine(parts, lost) if parts or lost else None)
            # stats: closed maps in the same period that are included in the rate
            firm = [run for run in closed if level(world, run) != "unknown"]
            active = scope == engine.session_id
            stats = engine.stats.periods(None if scope == "all" else scope, engine.tracker, NOW, active, False, ANY_LEAGUE)
            groups = stats[period]["strategies"]
            assert sum(row["runs"] for row in groups) == len(firm) == totals["coverage"]["counted"]
            assert sum(row["left_out"] for row in groups) == totals["coverage"]["left_out"]
            assert sum(row["runs"] * (row["avg_cost"] or 0.0) for row in groups) == pytest.approx(naive_sum(firm)["cost"], abs=1e-6)
            records = [record for record in engine.store.stats_records(None if scope == "all" else scope)
                       if record["level"] != "unknown" and (since is None or record["started_at"] >= since.isoformat())]
            assert sum(record["deaths"] for record in records) == naive_sum(firm)["deaths"]
            assert sum(row.profit for row in samples(records, [])) == pytest.approx(totals["rate_divine"], abs=1e-6)
        if scope == "all":
            continue
        # whole session: receipt, CSV, session list (and overlay for the active session)
        expected = naive_sum(world.chosen(scope))
        receipt = world.send(cmd="session_receipt", session=scope)
        assert same(card(receipt), expected), (scope, card(receipt), expected)
        assert receipt["coverage"] == _states(world, world.chosen(scope))
        assert_same_rate(receipt, rate(world, world.chosen(scope)), scope)
        csv_message = world.send(cmd="session_csv", session=scope)
        assert same(csv_sum(csv_message), expected, 1e-5), (scope, csv_sum(csv_message), expected)
        row = listed[scope]
        # `maps` includes all maps removed on deletion; maps that cannot be summed are excluded from profit
        assert row["maps"] - row["unreadable"] == expected["maps"] and row["profit_divine"] == pytest.approx(expected["profit"], abs=1e-6)
        assert_best_and_biggest(world, scope, receipt)
        if scope == engine.session_id:
            state = engine.tracker.session_stats(NOW)
            assert same({"loot": state["gross_divine"], "cost": state["cost_divine"], "profit": state["loot_divine"],
                         "deaths": state["deaths"], "maps": state["runs"]}, expected)


def assert_same_rate(found: dict, expected: dict, where) -> None:
    """Rate fields in a message (totals, receipt, or state) checked against rate_oracle.py."""
    for key in ("rate_map", "rate_real"):
        assert (found[key] is None) == (expected[key] is None), (where, key, found[key], expected[key])
        assert found[key] is None or found[key] == pytest.approx(expected[key], rel=1e-9, abs=1e-9), (where, key)
    assert found["rate_map_seconds"] == pytest.approx(expected["seconds"]), where
    assert found["rate_real_seconds"] == pytest.approx(expected["real_seconds"]), where
    assert found["rate_level"] == expected["level"], where
    if "rate_divine" in found:
        assert found["rate_divine"] == pytest.approx(expected["profit"], abs=1e-9), where


def assert_same_confidence(found, expected) -> None:
    assert (found is None) == (expected is None)
    if expected is None:
        return
    for key in ("level", "maps"):
        assert found[key] == expected[key]
    assert {r["code"]: r["count"] for r in found["reasons"]} == {r["code"]: r["count"] for r in expected["reasons"]}
    for key in ("loot_divine", "firm_divine", "firm_share"):
        assert found[key] == pytest.approx(expected[key], abs=1e-6)


def assert_best_and_biggest(world: World, scope: int, receipt: dict) -> None:
    """Best map and largest drop in the receipt: from all maps, rather than only the latest 500."""
    runs, current = world.chosen(scope), world.engine.tracker.current
    waiting = current if world.engine.tracker.waiting else None
    ok = [run for run in runs if run is not waiting and not run.missing_segments and (run.ended_at or run is current)]
    if ok:
        assert receipt["best_map"]["profit_divine"] == pytest.approx(max(naive_sum([run])["profit"] for run in ok), abs=1e-6)
    drops = [stack.value for run in runs for key, stack in run.loot.items() if key not in run.excluded]
    if drops:
        assert receipt["top_drop"]["total"] == pytest.approx(max(drops), abs=1e-6)
    assert receipt["unpriced_items"] == sum(
        1 for run in runs for key, stack in run.loot.items() if key not in run.excluded and stack.unpriced)


# Review case and limit boundaries
@pytest.mark.parametrize("count,live", [*((count, live) for count in (499, 500, 501, 700) for live in ("none", "waiting", "open")),
                                        (2500, "none"), (2500, "waiting")])
def test_every_surface_shows_the_same_numbers(world, count, live):
    assert HISTORY_LIMIT == 500
    first, second = world.session("Antiga"), world.session("Atual")
    world.add(first, 30, newest=timedelta(days=3))
    world.add(second, count - (live != "none"), step=timedelta(minutes=17))
    world.activate(second)
    if live != "none":
        world.enter_map()
    if live == "open":
        world.return_with(5)
    assert len(world.chosen(second)) == count
    assert_same_everywhere(world, [first, second])


def test_review_case_700_maps_of_one_divine(world):
    """Before: UI, receipt loot, and CSV said 500; session list, receipt profit, and stats said 700."""
    session = world.session("700")

    def one_divine(number, started):
        run = plain_run(number, started)
        run.cost = None
        return run

    world.add(session, 700, one_divine)
    world.activate(session)
    message = world.history(session)
    assert len(message["runs"]) == 500 and message["total"] == 700
    assert screen(message) == {"loot": 700.0, "cost": 0.0, "profit": 700.0, "deaths": 700, "maps": 700}
    assert card(world.send(cmd="session_receipt", session=session)) == screen(message)
    assert csv_sum(world.send(cmd="session_csv", session=session)) == screen(message)
    assert _loot_rows(message) == {"divine": [700, 700.0, 0]}


def test_mixed_period_keeps_the_legacy_firm_share(world, monkeypatch):
    monkeypatch.setattr(history_cache, "HISTORY_LIMIT", 1)
    session = world.session("Mixed prices")
    stacks = (Stack(2, 1.0), stamped(1, 1.0, "ninja", low=0.95, high=1.05),
              stamped(1, 1.0, "ninja", range_unknown=True))

    def build(number, started):
        run = plain_run(number, started)
        run.loot = {"chaos": stacks[number - 1]}
        return run

    world.add(session, len(stacks), build)
    message = world.history(session)
    confidence = message["totals"]["confidence"]
    assert confidence["level"] == "approx"
    assert (confidence["loot_divine"], confidence["firm_divine"], confidence["firm_share"]) == (4.0, 3.0, 0.75)
    [older] = message["older"]["loot"]
    assert (older["total"], older["firm_divine"]) == (3.0, 3.0)
    assert all(quote["firm"] for quote in older["quotes"])


@pytest.mark.parametrize("cut", [0, 1])
def test_old_map_outside_the_list_can_be_the_best_one(world, cut):
    session = world.session("A")
    world.add(session, 1, lambda n, at: random_run(random.Random(3), n, at), newest=timedelta(days=20))
    best = world.maps[0][1]
    best.loot, best.excluded, best.missing_segments = {"divine": Stack(900, 1.0)}, [], 0
    world.engine.store.save(best, session)
    world.add(session, 499 + cut)
    world.activate(session)
    receipt = world.send(cmd="session_receipt", session=session)
    assert receipt["top_drop"]["quantity"] == 900 and receipt["best_map"]["started_at"] == best.started_at.isoformat()


# Differential test: fixed-seed random worlds and a short list, with corrections in between
def _random_world(world: World, rng: random.Random) -> list[int]:
    sessions = [world.session(f"S{index}") for index in range(rng.randint(1, 3))]
    for session in sessions:
        world.add(session, rng.randint(0, 30), lambda number, at: random_run(rng, number, at),
                  newest=timedelta(minutes=rng.randint(10, 4000)), step=timedelta(minutes=rng.choice((15, 300, 1900))))
        for _, run in [pair for pair in world.maps if pair[0] == session][:-1]:
            if rng.random() < 0.07:  # map without an end mid-session: the engine crashed with it open
                run.ended_at = None
                world.engine.store.save(run, session)
    world.activate(rng.choice(sessions))
    if rng.random() < 0.66:
        world.enter_map()
        if rng.random() < 0.6:
            world.return_with(rng.randint(0, 6))
    return sessions


def _correct_something(world: World, rng: random.Random) -> None:
    """A correction in any map, almost always outside the list. Totals follow saved data."""
    engine = world.engine
    owner, run = rng.choice(world.maps)
    key = {"started_at": run.started_at.isoformat(), "seed": run.seed}
    kind = rng.choice(("exclude", "restore", "cost", "cells", "dismiss", "prices"))
    if kind == "exclude" and run.loot:
        item = rng.choice(sorted(run.loot))
        world.send(cmd="loot_exclude", item_id=item, **key)
        run.excluded = [kept for kept in run.excluded if kept != item] + [item]
    elif kind == "restore" and run.excluded:
        item = rng.choice(run.excluded)
        world.send(cmd="loot_restore", item_id=item, **key)
        run.excluded = [kept for kept in run.excluded if kept != item]
    elif kind == "cost":
        world.send(cmd="run_cost", source="none", **key)
        run.cost = None
    elif kind == "cells":
        engine.quality.add_unknowns(1, (key["started_at"], run.seed), 1, [(0, 0, 1, "x.png")], 0)
        engine.stats.invalidate()  # in the engine, cells arrive on return with the map open: it is included on close
    elif kind == "dismiss":
        pending = [cell for cell in engine.quality.cells((key["started_at"], run.seed)) if cell["status"] == CellStatus.PENDING]
        if pending:
            world.send(cmd="cell_dismiss", id=pending[0]["id"], confirm=True)
    elif kind == "prices":
        engine.prices.version += 1


@pytest.mark.parametrize("seed", range(12))
def test_random_maps_match_the_naive_sum(world, monkeypatch, seed):
    rng = random.Random(seed)
    monkeypatch.setattr(history_cache, "HISTORY_LIMIT", rng.choice((1, 3, 8)))
    sessions = _random_world(world, rng)
    assert_same_everywhere(world, sessions)
    for _ in range(3 if world.maps else 0):
        for _ in range(rng.randint(1, 4)):
            _correct_something(world, rng)
        assert_same_everywhere(world, sessions)


@pytest.mark.parametrize("command", ["history", "session_receipt", "session_csv"])
def test_table_of_reads_is_not_scanned_for_every_map(world, command):
    """Each map's confidence asks for manually selected baselines, and the query reads all saved reads (with their
    inventories). Once per request, rather than per map, so the engine does not stall in the loop."""
    session = world.session("A")
    world.add(session, 520)
    world.activate(session)
    statements = []
    world.engine.store.db.set_trace_callback(lambda sql: statements.append(sql))
    world.send(cmd=command, session=session, **({"range": "all"} if command == "history" else {}))
    world.engine.store.db.set_trace_callback(None)
    assert sum("manual_read_id IS NOT NULL" in sql for sql in statements) <= 1
    assert len(statements) < 40, f"{len(statements)} consultas para 520 mapas"


def test_base_chosen_by_hand_is_seen_at_once(world):
    quality, session = world.engine.quality, world.session("A")
    world.add(session, 1)
    run = world.maps[0][1]
    read = quality.add_read(run.started_at, "volta", session, {})
    assert quality.manual_bases() == set()
    quality.db.execute("UPDATE inventory_reads SET run_started_at = ?, run_seed = ?, entry = 1", (run.started_at.isoformat(), run.seed))
    quality.set_manual_base(read, read, {}, None, lambda: True)
    assert quality.manual_bases() == {(run.started_at.isoformat(), run.seed)}
    quality.set_manual_base(read, None, None, read, lambda: True)
    assert quality.manual_bases() == set()


# The map in progress
def test_open_map_is_left_out_of_the_totals_and_sent_apart(world):
    session = world.session("A")
    world.add(session, 12)
    world.activate(session)
    message = world.history(session)
    assert message["totals"]["open"] is None and message["totals"]["known"] == 12
    run = world.enter_map(seconds_ago=90)
    totals = world.history(session)["totals"]
    assert (totals["runs"], totals["known"], totals["active"]) == (12, 13, session)
    assert (totals["open"]["started_at"], totals["open"]["seed"]) == (run.started_at.isoformat(), run.seed)
    assert totals["open"]["state"] == "waiting" and totals["open"]["seconds"] == 90.0
    world.return_with(5)
    totals = world.history(session)["totals"]
    assert totals["runs"] == 12 and totals["open"]["loot_divine"] == 5.0 and totals["open"]["state"] == "confirmed"
    world.engine.tracker.close_session(NOW)
    world.engine._persist()
    totals = world.history(session)["totals"]
    assert (totals["runs"], totals["open"], totals["known"]) == (13, None, 13), "fechou: agora está na soma"


def test_open_map_of_the_active_session_is_not_in_the_totals_of_another_one(world):
    first, second = world.session("A"), world.session("B")
    world.add(first, 3, newest=timedelta(days=2))
    world.add(second, 2)
    world.activate(second)
    world.enter_map()
    assert world.history(first)["totals"]["open"] is None and screen(world.history(first))["maps"] == 3
    everything = world.history("all")
    assert everything["totals"]["open"]["seed"] == 77 and everything["totals"]["runs"] == 5
    assert everything["totals"]["active"] == second


def test_map_that_started_before_the_period_is_out_even_while_open(world):
    """The period boundary uses the map start, as in stats. A map started before midnight counts for yesterday."""
    session = world.session("A")
    world.activate(session)
    world.enter_map(seconds_ago=24 * 3600)
    today, week = world.history(session, "today"), world.history(session, "week")
    assert (today["totals"]["open"], today["totals"]["runs"], today["total"]) == (None, 0, 0)
    assert today["totals"]["known"] == 1, "o número dele já é conhecido: a tela não o soma como mapa novo"
    assert week["totals"]["open"]["seed"] == 77 and week["total"] == 1


def test_open_map_row_in_the_list_and_in_the_csv_has_the_live_time(world):
    session = world.session("A")
    world.activate(session)
    world.enter_map(seconds_ago=90)
    assert world.engine.store.history()[0]["map_seconds"] == 0.0  # the database knows the time only on leaving the map
    assert world.history(session)["runs"][0]["seconds"] == 90.0
    assert ";1,5;" in world.send(cmd="session_csv", session=session)["text"]


@pytest.mark.parametrize("pause", [False, True])
def test_hideout_pause_is_the_one_of_the_session(world, pause):
    session = world.session("A")
    world.add(session, 4, lambda number, at: random_run(random.Random(number), number, at))
    world.activate(session)
    world.engine.stats.set_pause_hideout(pause)
    totals = world.history(session)["totals"]
    receipt = world.send(cmd="session_receipt", session=session)
    assert totals["rate_real"] == pytest.approx(receipt["rate_real"])
    assert totals["rate_map"] == pytest.approx(receipt["rate_map"])
    assert totals["session_seconds"] == pytest.approx(receipt["session_seconds"])


def test_period_is_cut_by_the_instant_not_by_the_text(world):
    """Map saved in another time zone (daylight saving, travel): 21:30 at -05:00 is 23:30 at -03:00 on the same day."""
    session, yesterday = world.session("A"), PERIODS["today"] - timedelta(minutes=30)
    offsets = {"BRT": BRT, "UTC": timezone.utc, "EST": timezone(timedelta(hours=-5)), "IST": timezone(timedelta(hours=5))}
    for number, zone in enumerate(offsets.values()):
        for started in (yesterday, yesterday + timedelta(hours=1)):
            run = plain_run(10 * number + started.hour, started.astimezone(zone))
            world.engine.store.save(run, session)
            world.maps.append((session, run))
    for active in (False, True):  # from the database and tracker
        if active:
            world.activate(session)
        for period in PERIODS:
            assert same(screen(world.history(session, period)), naive_sum(world.chosen(session, period))), (active, period)
        assert world.history(session, "today")["total"] == 4
        drops = world.send(cmd="map_drops", range="today", session=session, league="Runes of Aldur")["maps"]
        assert sum(entry["runs"] for entry in drops) == 4


# CSV: column sums equal the UI total
@pytest.mark.parametrize("value,text", [
    (0.0324, "0,0324"), (-0.5, "-0,500"), (0, "0,000"), (-1e-12, "0,000"), (1234.5, "1234,500"), (0.1234567891, "0,123456789"),
    (-0.0324, "-0,0324"), (700.0, "700,000"), (2 / 3, "0,666666667"),
])
def test_csv_values_keep_what_the_total_adds_up_to(value, text):
    from truediv.session_receipt import _money

    assert _money(value) == text
