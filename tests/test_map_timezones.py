from datetime import timedelta, timezone

from audit_stats_world import world as world
from history_world import NOW
from test_rate_rule import mapa, priced
from test_rate_stats import _current
from truediv.sessions import OPEN_RECENT_SETTING, OPEN_SETTING


def _pair(world, session, early_value=1, late_value=1):
    early = mapa({"a": priced(1, early_value)})(1, NOW - timedelta(minutes=32))
    elsewhere = timezone(timedelta(hours=-4))
    late = mapa({"a": priced(1, late_value)})(2, (NOW - timedelta(minutes=17)).astimezone(elsewhere))
    for run in (early, late):
        world.engine.store.save(run, session)
    return early, late


def test_history_keeps_the_latest_instant_at_the_page_cutoff(world, monkeypatch):
    monkeypatch.setattr("truediv.history_cache.HISTORY_LIMIT", 1)
    session = world.session("A")
    _, late = _pair(world, session)

    newest, = world.history(session)["runs"]

    assert (newest["started_at"], newest["seed"]) == (late.started_at.isoformat(), late.seed)


def test_reopening_uses_the_latest_activity_across_timezones(world):
    session = world.engine.session_id
    early, late = _pair(world, session)
    world.engine.store.set_setting(OPEN_SETTING, "ask")
    world.engine.store.set_setting(OPEN_RECENT_SETTING, "15")

    world.engine._open_sessions()

    assert world.engine.session_prompt is None
    assert world.engine.session_resumed["last_at"] == late.ended_at.isoformat()
    assert [run.seed for run in world.engine.tracker.runs] == [early.seed, late.seed]


def test_revelation_takes_the_most_recent_maps_across_timezones(world, monkeypatch):
    monkeypatch.setattr("truediv.map_median.RECENT_RUNS", 5)
    session = world.session("A")
    _pair(world, session, early_value=1, late_value=3)
    for number, value in enumerate((1, 1, 2, 3), start=3):
        run = mapa({"a": priced(1, value)})(number, NOW - timedelta(minutes=30 - number))
        world.engine.store.save(run, session)
    run = _current(world, session, {"a": priced(1, 5)})

    comparison = world.engine._revelation(run, run.loot)["median"]

    assert (comparison["median"], comparison["runs"]) == (2, 5)
