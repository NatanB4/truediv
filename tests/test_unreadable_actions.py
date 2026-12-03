from datetime import timedelta
import json

import pytest

from history_world import World, freeze, plain_run
from test_run_check import poison
from truediv.engine import Engine
from truediv.payloads import display_area
from truediv.quotes import SOURCE_NONE, stamped


@pytest.fixture
def world(tmp_path, monkeypatch):
    freeze(monkeypatch)
    log = tmp_path / "Client.txt"
    log.touch()
    emitted = []
    engine = Engine(log, tmp_path / "cache", tmp_path / "captures", tmp_path / "synthetic.db", emitted.append, offline=True)
    engine.emitted = emitted
    yield World(engine)
    engine.store.close()


def request(world, cmd, **fields):
    engine = world.engine
    start = len(engine.emitted)
    engine.commands.put({"cmd": cmd, **fields})
    engine._handle_commands()
    replies = engine.emitted[start:]
    json.dumps(replies, allow_nan=False)
    return next(reply for reply in replies if reply["type"] in (cmd, "error"))


def recorded(number, at):
    run = plain_run(number, at)
    run.cost = None
    run.loot = {"divine": stamped(3, 1.0, "ninja"), "chaos": stamped(8, 1.0, "ninja")}
    run.excluded = ["chaos"]
    return run


def test_drops_and_its_unreadable_list_share_session_period_and_league(world):
    session = world.session("Atual")
    other = world.session("Outra sessão")
    world.add(session, 4, recorded)
    world.add(session, 1, recorded, newest=timedelta(days=8))
    world.add(other, 1, recorded)
    partial, other_league, no_league, unfinished, old, other_session = [run for _, run in world.maps]
    for run, field, value in ((partial, "missing_segments", 1), (other_league, "league", "Forbidden Rites"),
                              (no_league, "league", None), (unfinished, "ended_at", None)):
        poison(world, run, field, value)
    for _, run in world.maps:
        poison(world, run, "loot_divine", 49)

    def dates(page):
        return {row["started_at"] for row in page["runs"]}

    for league, expected in (("Runes of Aldur", [partial, unfinished]), ("unknown", [no_league])):
        scope = {"session": session, "range": "week", "league": league}
        drops = request(world, "map_drops", **scope)
        page = request(world, "unreadable_runs", **scope)
        assert dates(page) == {run.started_at.isoformat() for run in expected}
        assert drops["outside"]["unreadable"] == len(page["runs"])
        assert drops["outside"]["partial"] == 0

    page = request(world, "unreadable_runs", session=session, range="all")
    assert dates(page) == {run.started_at.isoformat() for run in (partial, other_league, no_league, unfinished, old)}
    assert dates(request(world, "unreadable_runs", session=other)) == {other_session.started_at.isoformat()}


def test_repair_recounts_only_the_items_that_count_and_refreshes_the_active_session(world):
    session = world.session("Atual")
    world.add(session, 2, recorded)
    first, second = [run for _, run in world.maps]
    poison(world, first, "loot_divine", 49)
    poison(world, second, "map_seconds", -10)
    world.engine._continue(session)

    page = request(world, "unreadable_runs", session=session, range="all")
    mismatch, = [row for row in page["runs"] if row["can_repair"]]
    negative, = [row for row in page["runs"] if not row["can_repair"]]
    assert (mismatch["started_at"], mismatch["area"], mismatch["reason"]) == (
        first.started_at.isoformat(), display_area(first.area), "loot_mismatch")
    assert negative["reason"] == "negative_duration"
    assert request(world, "unreadable_repair", key=negative["key"])["type"] == "error"
    assert world.history(session)["totals"]["unreadable"] == 2

    assert request(world, "unreadable_repair", key=mismatch["key"])["type"] == "unreadable_repair"
    assert world.history(session)["totals"]["loot_divine"] == 3
    assert world.history(session)["totals"]["unreadable"] == 1
    assert world.engine.tracker.unreadable == 1
    assert [run.seed for run in world.engine.tracker.runs] == [first.seed]


def test_repair_of_an_old_open_map_does_not_make_it_the_map_in_progress(world):
    session = world.session("Atual")
    world.add(session, 2, recorded)
    _, victim = [run for _, run in world.maps]
    poison(world, victim, "ended_at", None)
    poison(world, victim, "loot_divine", 17)
    world.engine._continue(session)
    assert world.engine.tracker.current is None

    rows = request(world, "unreadable_runs", session=session, range="all")["runs"]
    assert request(world, "unreadable_repair", key=rows[0]["key"])["type"] == "unreadable_repair"
    assert world.engine.tracker.current is None
    assert [run.number for run in world.engine.tracker.runs] == [1, 2]
    totals = world.history(session)["totals"]
    assert totals["open"] is None and totals["coverage"]["partial"] == 1
    assert totals["loot_divine"] == 6 and totals["unreadable"] == 0


def test_conversion_never_prices_an_unpriced_stack(world):
    session = world.session("Atual")

    def with_unpriced(number, at):
        run = recorded(number, at)
        run.loot["essence"] = stamped(9, None, SOURCE_NONE)
        return run

    world.add(session, 1, with_unpriced)
    victim = world.maps[-1][1]
    poison(world, victim, "loot_divine", 17)
    row, = request(world, "unreadable_runs", session=session, range="today")["runs"]
    assert request(world, "unreadable_repair", key=row["key"])["type"] == "unreadable_repair"
    run, = world.history(session)["runs"]
    essence, = [item for item in run["loot"] if item["id"] == "essence"]
    assert essence["unit"] is None and essence["unpriced"] == 9
    assert run["loot_divine"] == 3


@pytest.mark.parametrize("bad_key", ["start_bytes", "long_start", "seed_blob", "wide_seed"])
def test_delete_requires_confirmation_and_targets_only_one_map_even_with_a_damaged_key(world, bad_key):
    old = world.session("Outra")
    world.add(old, 1, recorded, newest=timedelta(days=3))
    active = world.session("Atual")
    world.add(active, 2, recorded)
    victim, other = [run for owner, run in world.maps if owner == active]
    poison(world, victim, "loot_json", '{"divine": [3, -1]}')
    poison(world, other, "map_seconds", -1)
    if bad_key == "start_bytes":
        poison(world, victim, "started_at", bytearray(b"broken\xff"))
    elif bad_key == "long_start":
        poison(world, victim, "started_at", "x" * 150_000)
    else:
        poison(world, victim, "seed", b"broken" if bad_key == "seed_blob" else 2**60 + 1)

    assert request(world, "unreadable_runs", session=old, range="all")["runs"] == []
    listed = request(world, "unreadable_runs", session=active, range="all")["runs"]
    item, = [row for row in listed if row["reason"] != "negative_duration"]
    assert item["reason"] == {"start_bytes": "invalid_date", "long_start": "invalid_date",
                              "seed_blob": "invalid_number", "wide_seed": "invalid_price"}[bad_key]
    assert len(item["key"]) < 128  # mesmo uma data corrompida grande cabe no comando do overlay
    assert request(world, "unreadable_preview", key=item["key"])["maps"] == 1
    for invalid in ({}, {"confirm": "true", "maps": 1}, {"confirm": True, "maps": 2}):
        assert request(world, "unreadable_delete", key=item["key"], **invalid)["type"] == "error"
    assert len(request(world, "unreadable_runs", session=active, range="all")["runs"]) == 2
    assert request(world, "unreadable_delete", key=item["key"], confirm=True, maps=1)["maps"] == 1
    assert request(world, "unreadable_delete", key=item["key"], confirm=True, maps=1)["type"] == "error"
    assert world.history(active)["totals"]["unreadable"] == 1
    assert world.history(old)["totals"]["loot_divine"] == 3


def test_failure_rolls_back_and_error_stays_generic(world):
    session = world.session("Atual")
    world.add(session, 1, recorded)
    victim = world.maps[-1][1]
    poison(world, victim, "loot_divine", 17)
    rows = request(world, "unreadable_runs", session=session, range="all")["runs"]
    key = rows[0]["key"]
    db = world.engine.store.db
    db.execute("""CREATE TRIGGER fail_map_delete AFTER DELETE ON runs BEGIN
                  SELECT RAISE(FAIL, 'detalhe interno'); END""")
    db.commit()
    failure = request(world, "unreadable_delete", key=key, confirm=True, maps=1)
    assert failure["type"] == "error" and "detalhe interno" not in failure["message"]
    assert not db.in_transaction
    assert request(world, "unreadable_runs", session=session, range="all")["runs"] == rows
    db.execute("DROP TRIGGER fail_map_delete")
    db.commit()
    assert request(world, "unreadable_repair", key=key)["type"] == "unreadable_repair"
    assert request(world, "unreadable_delete", key=key, confirm=True, maps=1)["type"] == "error"
    assert world.history(session)["totals"]["loot_divine"] == 3


def test_confirmation_for_an_old_key_cannot_delete_a_different_key_at_the_same_rowid(world):
    session = world.session("Atual")
    world.add(session, 1, recorded)
    victim = world.maps[-1][1]
    poison(world, victim, "loot_divine", 17)
    old, = request(world, "unreadable_runs", session=session, range="all")["runs"]
    assert request(world, "unreadable_preview", key=old["key"])["maps"] == 1
    poison(world, victim, "seed", victim.seed + 1)

    assert request(world, "unreadable_delete", key=old["key"], maps=1, confirm=True)["type"] == "error"
    new, = request(world, "unreadable_runs", session=session, range="all")["runs"]
    assert new["key"] != old["key"]
    assert request(world, "unreadable_delete", key=new["key"], maps=1, confirm=True)["maps"] == 1
