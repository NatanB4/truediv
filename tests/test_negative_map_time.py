from audit_stats_world import world as world
from test_rate_rule import LEAGUE, add, priced


def test_negative_duration_is_excluded_from_rate_and_reported_in_coverage(world):
    session = world.session("A")
    add(world, session, {"a": priced()}, map_seconds=1200)
    bad = add(world, session, {"a": priced()})
    db = world.engine.store.db
    db.execute("UPDATE runs SET map_seconds = -600 WHERE seed = ?", (bad.seed,))
    db.commit()

    totals = world.history(session)["totals"]
    stats = world.send(cmd="stats", session=session, league=LEAGUE)["periods"]["all"]

    assert (totals["rate_map"], totals["rate_map_seconds"], totals["coverage"]["counted"], totals["unreadable"]) == (
        3, 1200, 1, 1)
    assert totals["confidence"]["level"] == "unknown"
    group, = stats["by_map"]
    assert (group["div_per_hour_map"], group["map_seconds"], group["runs"]) == (3, 1200, 1)
    assert db.execute("SELECT map_seconds, loot_divine FROM runs WHERE seed = ?", (bad.seed,)).fetchone() == (-600, 1)
