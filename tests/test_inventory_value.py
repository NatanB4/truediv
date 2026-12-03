import pytest

from audit_stats_world import world as world
from truediv.contracts import SnapshotResult
from truediv.quotes import SOURCE_NINJA, Stack, combined, stamped


@pytest.mark.parametrize(("inventory", "expected"), [
    (None, (None, False)),
    ({}, (0, False)),
    ({"divine": Stack(2, 1)}, (2, False)),
    ({"divine": Stack(2, 1), "rune": Stack(1, 0)}, (2, True)),
    ({"rune": Stack(1, 0)}, (None, True)),
])
def test_inventory_state_publishes_only_priced_value_and_indicates_missing_quotes(world, inventory, expected):
    engine = world.engine
    if inventory is None:
        engine.publish(force=True)
    else:
        engine._snapshot(SnapshotResult(), "passiva", {}, 0, inventory=inventory, pieces=[])

    state = next(message for message in reversed(engine.emitted) if message["type"] == "state")
    assert (state["inventory_value"], state.get("inventory_unpriced")) == expected


@pytest.mark.parametrize(("inventory", "subtotal"), [
    ({"rune": combined(stamped(2, 1, SOURCE_NINJA), stamped(1, None, SOURCE_NINJA))}, 2),
    ({"rune": stamped(1, 0, SOURCE_NINJA), "tablet": Stack(1, 0)}, 0),
])
def test_inventory_state_distinguishes_missing_lots_from_quoted_zero(world, inventory, subtotal):
    engine = world.engine
    engine.tracker.snapshot(inventory)
    engine.publish_memory()

    state = engine.emitted[-1]
    assert (state["inventory_value"], state["inventory_unpriced"]) == (subtotal, True)
