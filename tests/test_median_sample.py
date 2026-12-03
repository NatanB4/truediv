import pytest

from audit_stats_world import world as world
from test_rate_rule import add, priced
from test_rate_stats import _current


@pytest.mark.parametrize("estimated_base", [False, True])
def test_revelation_counts_and_marks_only_the_non_jackpot_sample(world, estimated_base):
    session = world.session("A")
    for profit in (2, 3, 4, 5, 6):
        add(world, session, {"a": priced(1, profit)}, league_confirmed=not (estimated_base and profit == 4))
    add(world, session, {"a": priced(1, 60)}, league_confirmed=estimated_base)
    run = _current(world, session, {"a": priced(1, 8)})

    comparison = world.engine._revelation(run, run.loot)["median"]

    assert (comparison["median"], comparison["runs"], comparison["median_confidence"]) == (
        4, 5, "approx" if estimated_base else "firm")
