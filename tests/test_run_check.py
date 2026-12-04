"""Saved map that cannot be summed (truediv/run_check.py): unreadable money, identity, or map time. Unreadable
secondary fields that do not exclude a map from profit are in test_run_damage.py.

An `Infinity` in a map made `history.totals` return `null`, the screen show 0.00, and CSV fail. An unreadable start
date broke the session's `history`. Now one rule excludes the map from every sum, counts it, and logs it once,
while preserving the database as it was.
"""

from datetime import timedelta
import json
import logging
import math

import pytest

from history_world import (NOW, PERIODS, UNREADABLE, World, card, csv_rows, csv_sum, freeze, naive_sum, plain_run, same,
                           screen)
from test_engine_resilience import _engine
from test_period_totals import assert_same_everywhere
from truediv import coverage, run_check
from truediv.costs import price_profile
from truediv.map_median import median_comparison
from truediv.quotes import stamped
from truediv.run_check import sound
from truediv.runs import Stack
from truediv.session_receipt import _minutes, _money, csv_text
from truediv.stats import session_stats
from truediv.store import RunStore
from test_costs import FakeCatalog

NOT_UTF8 = bytearray(b'{"\xff\xfe\x80')  # saved as TEXT: SQLite stores it, and Python cannot even read it
BLOB = b"\xff\xfe"
# (column, saved value): each alone excludes the map from sums. `9e999` is how SQLite stores infinity.
POISON = [
    ("loot_divine", math.inf), ("loot_divine", -math.inf), ("loot_divine", 1e16), ("loot_divine", "abc"),
    ("loot_json", '{"divine": [1, Infinity]}'), ("loot_json", '{"divine": [1, NaN]}'), ("loot_json", '{"divine": [1e999, 1]}'),
    ("loot_json", '{"divine": [1e200, 1e200]}'), ("loot_json", '{"a": [40000000, 20000000], "b": [40000000, 20000000]}'),
    ("loot_json", '{"divine": [1, 1'), ("loot_json", '[1, 2]'), ("loot_json", '{"divine": 5}'), ("loot_json", '{"divine": [true, 1]}'),
    ("loot_json", ""), ("loot_json", "null"), ("loot_json", "[" * 100_000), ("loot_json", BLOB),
    ("map_seconds", math.inf), ("map_seconds", "dez"), ("map_seconds", BLOB),
    ("cost_json", '{"lines": [1'), ("cost_json", "[1, 2]"), ("cost_json", '{"lines": 5}'), ("cost_json", '{"lines": [5]}'),
    ("cost_json", "[" * 100_000), ("quotes_json", "{"), ("quotes_json", "[1]"), ("quotes_json", "[" * 100_000),
    ("started_at", "ontem à noite"), ("started_at", "2026-13-45T00:00:00-03:00"), ("started_at", ""),
    ("started_at", "9999-12-31T23:59:59-12:00"), ("ended_at", "9999-12-31T23:59:59-12:00"),  # no valid local time
    ("ended_at", "amanhã"), ("ended_at", BLOB),
    ("loot_json", b'{"divine": [1, 1]}'), ("cost_json", b"{}"), ("quotes_json", b"{}"), ("ended_at", b"2026-11-29T20:00:00-03:00"),
    ("loot_json", NOT_UTF8), ("cost_json", NOT_UTF8), ("quotes_json", NOT_UTF8), ("ended_at", NOT_UTF8), ("started_at", NOT_UTF8),
    ("loot_divine", NOT_UTF8), ("map_seconds", NOT_UTF8),
    # JSON that could be read after replacing bad bytes: the item and cost would differ from the saved ones
    ("loot_json", bytearray(b'{"divin\xff": [1, 1.0]}')), ("quotes_json", bytearray(b'{"divin\xff": []}')),
    ("cost_json", bytearray(b'{"lines": [{"label": "\xff", "quantity": 1, "unit_divine": 0.25}]}')),
]
IDS = [f"{index}-{column}={value!r}"[:40] for index, (column, value) in enumerate(POISON)]


@pytest.fixture
def world(tmp_path, monkeypatch):
    freeze(monkeypatch)
    built = World(_engine(tmp_path))
    yield built
    built.engine.store.close()


def poison(world: World, run, column: str, value) -> None:
    db = world.engine.store.db
    as_is = "CAST(? AS TEXT)" if isinstance(value, bytearray) else "?"
    db.execute(f"UPDATE runs SET {column} = {as_is} WHERE started_at = ? AND seed = ?",
               (value, run.started_at.isoformat(), run.seed))
    db.commit()
    world.engine.stats.invalidate()


def forget(world: World, run) -> None:
    """Exclude the corrupted map from the test oracle: nothing can count it."""
    world.maps = [(owner, kept) for owner, kept in world.maps if kept is not run]


def two_sessions(world: World) -> tuple[int, int]:
    first, second = world.session("Antiga"), world.session("Atual")
    world.add(first, 4, newest=timedelta(days=3))
    world.add(second, 6)
    return first, second


def valid(message: dict) -> dict:
    """The message as sent to the screen: no non-finite value, even replaced by null."""
    text = json.dumps(message, allow_nan=False, ensure_ascii=False)
    assert "Infinity" not in text and "NaN" not in text
    return message


def rows_in_db(world: World) -> list[tuple]:
    """Bytes of each column as stored in the database."""
    db = world.engine.store.db
    names = [row[1] for row in db.execute("PRAGMA table_info(runs)")]
    return db.execute(f"SELECT {', '.join(f'typeof({name}), CAST({name} AS BLOB)' for name in names)} FROM runs "
                      "ORDER BY started_at, seed").fetchall()


@pytest.mark.parametrize("excluded", [[], ["chaos"]], ids=["sem-exclusao", "com-exclusao"])
def test_history_marks_a_map_whose_saved_total_disagrees_with_its_items(world, excluded):
    session = world.session("Antiga")

    def build(number, at):
        run = plain_run(number, at)
        run.cost = None
        run.loot = {"divine": stamped(3, 1.0, "ninja")}
        if excluded:
            run.loot["chaos"] = stamped(2, 1.0, "ninja")
        run.excluded = excluded
        return run

    world.add(session, 1, build)
    # With or without exclusion, counted loot is 3 Div. An intact row keeps itself and the total firm.
    healthy = world.history(session)
    assert (healthy["runs"][0]["profit_divine"], healthy["runs"][0]["confidence"]["level"]) == (3, "firm")
    assert (healthy["totals"]["loot_divine"], healthy["totals"]["confidence"]["level"]) == (3, "firm")

    poison(world, world.maps[0][1], "loot_divine", 5)
    before = rows_in_db(world)
    history = world.history(session)
    totals = history["totals"]
    lines = [(row["profit_divine"], row["confidence"]["level"]) for row in history["runs"]]
    assert (lines, totals["loot_divine"], totals["confidence"]["level"], totals["unreadable"], totals["rate_map"]) == (
        [], 0, "unknown", 1, None)
    assert rows_in_db(world) == before


# All screens
@pytest.mark.parametrize("column,value", POISON, ids=IDS)
@pytest.mark.parametrize("where", ["ativa", "outra"])
def test_broken_map_is_out_of_every_surface_and_counted_everywhere(world, caplog, column, value, where):
    first, second = two_sessions(world)
    owner, victim = world.maps[7] if where == "ativa" else world.maps[1]
    caplog.set_level(logging.WARNING)
    poison(world, victim, column, value)
    before = rows_in_db(world)
    world.activate(second)  # as on app startup
    forget(world, victim)
    if where == "ativa" or (column, value) in POISON[::8]:
        assert_same_everywhere(world, [first, second])  # UI, receipt, CSV, sessions, stats, and overlay: sum the other maps
    for scope in (first, second):
        expected = naive_sum(world.chosen(scope))
        assert same(screen(world.history(scope)), expected)
        assert same(card(world.send(cmd="session_receipt", session=scope)), expected)
        assert same(csv_sum(world.send(cmd="session_csv", session=scope)), expected, 1e-5)
    assert len(world.engine.tracker.runs) == (5 if where == "ativa" else 6)
    dated = column != "started_at"  # no readable date means it belongs to no period
    future = column == "started_at" and str(value).startswith("9999")  # readable as an instant, but it has no local time
    for scope in (first, second, "all"):
        for period in PERIODS:
            message = valid(world.history(scope, period))
            inside = scope in (owner, "all") and (period == "all" or future or dated and victim.started_at >= PERIODS[period])
            assert message["totals"]["unreadable"] == int(inside), (scope, period)
    listed = {row["id"]: row for row in world.engine.sessions.list()}
    assert [listed[first]["unreadable"], listed[second]["unreadable"]] == [int(where == "outra"), int(where == "ativa")]
    assert sum(row["maps"] for row in listed[owner]["leagues"]) == listed[owner]["maps"] - 1
    assert world.engine.tracker.session_stats(NOW)["unreadable"] == int(where == "ativa")
    # total is below the true one: "?" with the reason in every set containing the map and nowhere else
    world.engine.publish(force=True)
    marks = [(world.engine.emitted[-1]["confidence"], where == "ativa")]
    marks += [(world.history(scope)["totals"]["confidence"], scope in (owner, "all")) for scope in (first, second, "all")]
    marks += [(world.send(cmd="session_receipt", session=scope)["confidence"], scope == owner) for scope in (first, second)]
    for mark, lost in marks:
        reasons = {reason["code"]: reason["count"] for reason in mark["reasons"]}
        assert (mark["level"], reasons.get("unreadable")) == (("unknown", 1) if lost else ("firm", None))
    for session in (first, second):
        receipt = valid(world.send(cmd="session_receipt", session=session))
        csv_message = valid(world.send(cmd="session_csv", session=session))
        assert receipt["unreadable"] == csv_message["unreadable"] == int(session == owner)
        broken = [row for row in csv_rows(csv_message) if row["Confiança"] == UNREADABLE]
        assert [(row["Mapa"], row["Lucro (div)"], row["Minutos no mapa"]) for row in broken] == [("Pit", "", "")] * int(session == owner)
    valid(world.send(cmd="stats", session="all"))
    valid(world.send(cmd="map_drops", range="all", session="all"))
    world.engine.publish(force=True)
    valid(world.engine.emitted[-1])
    assert median_comparison(world.engine.store, world.maps[-1][1])  # the median does not raise
    assert rows_in_db(world) == before, "nada foi regravado"
    lines = [record for record in caplog.records if "não dá para somar" in record.getMessage()]
    assert len(lines) == 1, "uma linha no log, por mais consultas que passem por ele"
    assert str(value)[:12] not in lines[0].getMessage() or len(str(value)) < 5, "sem o conteúdo gravado"


@pytest.mark.parametrize("column,value", [("loot_json", '{"divine": [1, Infinity]}'), ("loot_divine", math.inf), ("map_seconds", math.inf),
                                          ("started_at", "ontem")])
def test_row_broken_behind_the_engine_is_out_of_history_receipt_and_csv_too(world, column, value):
    """The row corrupted with the map already in the tracker. List and totals in the same request still cover the same maps."""
    first, second = two_sessions(world)
    world.activate(second)
    victim = world.maps[7][1]
    poison(world, victim, column, value)
    if column == "started_at":  # different key: the engine sees an extra saved map that cannot be summed
        world.engine.tracker.runs.remove(victim)
    forget(world, victim)
    expected = naive_sum(world.chosen(second))
    message = valid(world.history(second))
    assert message["totals"]["loot_divine"] == pytest.approx(expected["profit"]) and message["totals"]["unreadable"] == 1
    assert message["total"] == len(message["runs"]) == message["totals"]["runs"] == 5
    receipt = valid(world.send(cmd="session_receipt", session=second))
    assert (receipt["maps"], receipt["unreadable"]) == (5, 1) and receipt["profit_divine"] == pytest.approx(expected["profit"])
    listed = {row["id"]: row for row in world.engine.sessions.list()}[second]
    assert (listed["maps"], listed["unreadable"]) == (6, 1) and listed["profit_divine"] == pytest.approx(expected["profit"])


def test_open_map_with_a_broken_row_is_not_resumed_and_the_next_one_counts(world):
    _, second = two_sessions(world)
    world.activate(second)
    run = world.enter_map()
    poison(world, run, "loot_divine", math.inf)
    world.activate(second)
    forget(world, run)
    assert world.engine.tracker.current is None
    totals = valid(world.history(second))["totals"]
    assert (totals["open"], totals["unreadable"], totals["runs"]) == (None, 1, 6)


def test_number_that_breaks_in_memory_is_out_of_the_sums(world):
    """Defense: the tracker map also follows the rule, and live state does not become null."""
    _, second = two_sessions(world)
    world.activate(second)
    victim = world.engine.tracker.runs[2]
    victim.map_seconds = math.inf
    state = valid(world.engine.tracker.session_stats(NOW))
    assert (state["runs"], state["unreadable"]) == (5, 1)
    assert valid(session_stats(world.engine.tracker, NOW, False))["seconds_map"] == pytest.approx(5 * 240.0)
    run = world.enter_map()
    run.map_seconds = math.inf
    totals = valid(world.history(second)["totals"])
    assert (totals["open"], totals["runs"], totals["unreadable"]) == (None, 5, 2)


@pytest.mark.parametrize("returned", [False, True], ids=["volta-pendente", "volta-firme"])
def test_active_session_list_keeps_readable_open_map_without_an_unreadable_count(world, returned):
    session = world.engine.session_id
    run = world.enter_map()
    if returned:
        run.league_confirmed = True
        world.return_with(2)
    history = world.history(session)
    open_map = history["totals"]["open"]
    assert open_map["state"] == ("confirmed" if returned else "waiting")
    if returned:
        assert open_map["confidence"]["level"] == "firm"
    listed = world.send(cmd="sessions")["sessions"][0]
    assert listed["id"] == session
    assert listed["maps"] == 1 and listed["unreadable"] == 0
    assert listed["profit_divine"] == screen(history)["profit"] == (1.875 if returned else -0.125)


def test_active_session_list_uses_the_same_readable_maps_as_history(world):
    session = world.engine.session_id
    world.add(session, 2)
    world.activate(session)
    world.engine.tracker.runs[0].map_seconds = math.inf
    history = world.history(session)
    listed = world.send(cmd="sessions")["sessions"][0]
    assert listed["id"] == session and listed["maps"] == 2
    assert listed["unreadable"] == history["totals"]["unreadable"] == 1
    assert listed["profit_divine"] == screen(history)["profit"] == 1 - 0.0324


def test_active_session_list_matches_screen_rounding_after_a_read_return(world):
    def closed_map(number, started):
        run = plain_run(number, started)
        run.cost = None
        run.loot = {"divine": Stack(1, (0.01, 0.27)[number - 1])}
        return run

    session = world.engine.session_id
    world.add(session, 2, build=closed_map)
    world.activate(session)
    world.enter_map().league_confirmed = True
    world.return_with(2)
    history = world.history(session)
    listed = world.send(cmd="sessions")["sessions"][0]
    assert listed["maps"] == 3 and listed["unreadable"] == 0
    assert format(screen(history)["profit"], ".2f") == "2.16"
    assert listed["profit_divine"] == screen(history)["profit"]


def test_broken_start_date_does_not_take_the_scope_down(world):
    """Previously, `history`, session receipt, and CSV failed completely over one date, and the app did not open in that session."""
    first, second = two_sessions(world)
    poison(world, world.maps[2][1], "started_at", "xx/yy/zzzz")
    poison(world, world.maps[8][1], "started_at", "xx/yy/zzzz")
    for scope, others in ((first, 3), (second, 5), ("all", 8)):
        for period in ("all", "month"):
            message = world.history(scope, period)
            assert (message["total"], message["totals"]["runs"]) == (others, others)
    world.activate(second)
    assert world.history(second)["total"] == 5
    poison(world, world.maps[7][1], "ended_at", "zzzz")  # text order: after any real date
    assert world.engine._last_activity(second) == world.maps[-1][1].ended_at


def test_app_opens_on_a_database_with_a_broken_map_and_the_session_can_be_deleted(world, tmp_path):
    _, second = two_sessions(world)
    world.activate(second)
    poison(world, world.maps[8][1], "started_at", "ontem")
    poison(world, world.maps[9][1], "loot_divine", math.inf)
    world.engine.store.close()
    reopened = World(_engine(tmp_path))
    try:
        assert reopened.engine.session_id == second and len(reopened.engine.tracker.runs) == 4
        assert reopened.history(second)["totals"]["unreadable"] == 2
        (tmp_path / "live").mkdir()
        for suffix in ("5009", "5010"):  # captures with the map seeds: an unreadable date cannot block deletion
            (tmp_path / "live" / f"20261129T220000_000000Z_{suffix}.png").write_bytes(b"x")
        reopened.engine.commands.put({"cmd": "session_delete", "id": second, "confirm": True, "protected": True,
                                      "mark": reopened.engine._forget_preview(second)["mark"]})
        assert reopened.engine._handle_commands() is False
        assert not [m for m in reopened.engine.emitted if m["type"] == "error"]
        assert reopened.engine.store.db.execute("SELECT COUNT(*) FROM runs WHERE session_id = ?", (second,)).fetchone() == (0,)
    finally:
        reopened.engine.store.close()


def test_maps_of_before_the_sessions_open_even_with_a_broken_one(tmp_path):
    store = RunStore(tmp_path / "truediv.db")
    for number in range(3):
        store.save(plain_run(number, NOW.replace(microsecond=0) - timedelta(hours=number + 1)))
    store.db.execute("UPDATE runs SET started_at = 'ontem' WHERE seed = 5001")
    store.db.commit()
    store.close()
    engine = _engine(tmp_path)
    assert len(engine.tracker.runs) == 2 and engine.history.runs(None)
    figures = coverage.stored_figures(engine.store.db)
    assert coverage.totals(row for rows in figures.values() for row in rows)["unreadable"] == 1
    engine.store.close()


@pytest.mark.parametrize("cost", ['{"total": 1e999, "lines": [{"label": "x", "quantity": 1, "unit_divine": 1e999}]}',
                                  '{"total": Infinity, "lines": [{"label": "x", "quantity": 1, "unit_divine": Infinity}]}',
                                  '{"total": 7, "lines": [{"label": "x", "quantity": 2, "unit_divine": 0.25}]}'])
def test_cost_has_one_reading_in_every_surface(world, cost):
    """Session list summed the saved `total`, while other screens summed lines. Cost comes from readable lines
    (invalid = unpriced, C2), and the map still counts."""
    first, second = two_sessions(world)
    poison(world, world.maps[8][1], "cost_json", cost)
    world.activate(second)
    expected = 6.0 - 5 * 0.0324 - (0.5 if '0.25' in cost else 0.0)
    row = {r["id"]: r for r in world.engine.sessions.list()}[second]
    receipt = valid(world.send(cmd="session_receipt", session=second))
    totals = valid(world.history(second))["totals"]
    csv_message = valid(world.send(cmd="session_csv", session=second))
    for found in (row["profit_divine"], receipt["profit_divine"], totals["loot_divine"],
                  sum(float(line["Lucro (div)"].replace(",", ".")) for line in csv_rows(csv_message))):
        assert found == pytest.approx(expected, abs=1e-6)
    assert row["unreadable"] == receipt["unreadable"] == totals["unreadable"] == 0


def test_command_about_a_broken_map_is_a_plain_not_found(world):
    _, second = two_sessions(world)
    poison(world, world.maps[1][1], "loot_json", '{"divine": [1, 1')
    run = world.maps[1][1]
    world.engine.commands.put({"cmd": "run_cost", "source": "none", "started_at": run.started_at.isoformat(), "seed": run.seed})
    world.engine.emitted.clear()
    world.engine._handle_commands()
    assert [m["message"] for m in world.engine.emitted if m["type"] == "error"] == ["Mapa não encontrado."]


# Entry: a non-finite price never gets saved
@pytest.mark.parametrize("unit", [math.inf, -math.inf, math.nan])
def test_price_that_is_not_finite_is_no_price(unit):
    stack = stamped(3, unit, "ninja", "2026-11-30T00:00:00+00:00", 400.0)
    assert (stack.value, stack.unpriced, stack.lots[0].unit, stack.lots[0].source) == (0, 3, None, "none")


def test_cost_never_takes_an_infinite_cache_quote():
    profile = {"id": 1, "name": "T15", "components": [
        {"kind": "manual", "label": "Waystone", "price": 2.0, "unit": "div", "quantity": 1, "item_id": "waystone:15"}]}
    assert price_profile(profile, FakeCatalog(), lambda key: ("Waystone", math.inf)).total == 2.0
    assert price_profile(profile, FakeCatalog(), lambda key: ("Waystone", 3.0)).total == 3.0


@pytest.mark.parametrize("price,total", [(99_999_999.0, 99_999_999.0), (100_000_000.0, 100_000_000.0), (100_000_001.0, 2.0), (1e300, 2.0)])
def test_cache_quote_above_the_ceiling_is_no_quote(price, total):
    profile = {"id": 1, "name": "T15", "components": [
        {"kind": "manual", "label": "Waystone", "price": 2.0, "unit": "div", "quantity": 1, "item_id": "waystone:15"}]}
    assert price_profile(profile, FakeCatalog(), lambda key: ("Waystone", price)).total == total


# CSV: one bad value never breaks the file
@pytest.mark.parametrize("value", [math.inf, -math.inf, math.nan, None, "x", 1e300, True])
def test_csv_money_never_raises(value):
    assert _money(value) == "" and _minutes(value) == ""
    row = {"started_at": "ontem", "name": "Pit", "entries": 1, "deaths": 0, "seconds": value, "loot_divine": value,
           "cost_divine": value, "profit_divine": value}
    assert csv_text([row]).splitlines()[1].startswith(";;Pit;1;0;;;;;")


# The rule
@pytest.mark.parametrize("value,good", [(0, True), (1.5, True), (-3, True), (1e15, True), (1.0000001e15, False), (math.inf, False),
                                        (math.nan, False), (None, False), (True, False), ("1", False), (10 ** 400, False)])
def test_sound(value, good):
    assert sound(value) is good and sound(1, value) is good and sound(value, 1) is good


def test_verdict_is_redone_when_the_row_changes_and_only_then(monkeypatch, world, caplog):
    two_sessions(world)
    calls = []
    real = run_check.problem
    monkeypatch.setattr(run_check, "problem", lambda row: calls.append(row["seed"]) or real(row))
    run = world.maps[3][1]
    world.history("all")
    assert len(calls) == 10, "cada mapa uma vez"
    world.history("all")
    assert len(calls) == 10
    calls.clear()
    poison(world, run, "loot_divine", math.inf)
    assert world.history("all")["totals"]["unreadable"] == 1
    poison(world, run, "loot_divine", -math.inf)
    assert world.history("all")["totals"]["unreadable"] == 1
    poison(world, run, "loot_divine", 1.0)
    assert world.history("all")["totals"]["unreadable"] == 0, "corrigido no banco, o mapa volta sozinho"
    assert calls == [run.seed] * 3
    assert sum("não dá para somar" in record.getMessage() for record in caplog.records) == 1, "um aviso por mapa"


# Session deletion: manual-baseline cache does not report deleted reads
def test_deleting_a_session_drops_the_cached_manual_bases_and_counts(world):
    quality, (first, second) = world.engine.quality, two_sessions(world)
    world.activate(second)
    run = world.maps[0][1]
    key = (run.started_at.isoformat(), run.seed)
    read = quality.add_read(run.started_at, "volta", first, {})
    quality.db.execute("UPDATE inventory_reads SET run_started_at = ?, run_seed = ?, entry = 1 WHERE id = ?", (*key, read))
    quality.set_manual_base(read, read, {}, None, lambda: True)
    quality.add_unknowns(read, key, 1, [(0, 0, 1, "x.png")])
    assert quality.manual_bases() == {key} and key in quality.counts()
    version = quality.version
    world.engine._forget_session(first)
    assert quality.manual_bases() == set() and key not in quality.counts() and quality.version > version


# Period boundary: the exact instant at midnight
def test_map_that_starts_exactly_at_midnight_is_of_today_in_the_active_session(world):
    """`run.started_at <= floor` would exclude a map starting exactly at midnight (tracker)."""
    midnight = PERIODS["today"]
    session = world.session("A")
    for number, started in enumerate((midnight - timedelta(microseconds=1), midnight, midnight + timedelta(microseconds=1))):
        run = plain_run(number, started)
        world.engine.store.save(run, session)
        world.maps.append((session, run))
    for active in (False, True):  # from the database and tracker
        if active:
            world.activate(session)
        message = world.history(session, "today")
        shown = message["totals"]["runs"] + (message["totals"]["open"] is not None)
        assert (message["total"], shown) == (2, 2), active
        assert same({"maps": shown}, {"maps": len(world.chosen(session, "today"))})
        assert world.history(session, "all")["total"] == 3


def test_open_map_that_starts_exactly_at_midnight_is_of_today(world):
    world.activate(world.session("A"))
    run = world.enter_map(seconds_ago=(NOW - PERIODS["today"]).total_seconds())
    assert run.started_at == PERIODS["today"]
    message = world.history(world.engine.session_id, "today")
    assert message["total"] == 1 and message["totals"]["open"]["seed"] == run.seed
