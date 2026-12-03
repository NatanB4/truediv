import pytest

from audit_stats_world import world as world
from test_rate_rule import add, priced
from test_rate_stats import _current
from truediv.costs import CostLine, RunCost


@pytest.mark.parametrize("units, entry, expected", [
    ((0.1, 0.2), 0.3, "above"),
    ((5e-7,), 0.0, "above"),
    ((0.0025,), 0.0, "multiple"),
])
def test_revelation_only_divides_by_a_median_that_displays_as_positive(world, units, entry, expected):
    session = world.session("A")
    for _ in range(5):
        add(world, session, {str(i): priced(1, unit) for i, unit in enumerate(units)},
            cost=RunCost("custom", [CostLine("Waystone", 1, entry)]))
    run = _current(world, session, {"a": priced()})

    comparison = world.engine._revelation(run, run.loot)["median"]

    assert (comparison["kind"], comparison["ratio"]) == (
        expected, None if expected == "above" else pytest.approx(400))
