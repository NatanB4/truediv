import pytest

from client_log_fixture import HIDEOUT, MAP, OTHER_MAP
from test_relog_returns import LOGIN, engine_log as log_fixture, poll, read
from test_return_view import coin, frame
from truediv.contracts import SnapshotResult
from truediv.read_quality import Assessment, Quality

engine_log = log_fixture


@pytest.mark.parametrize("new_base", [False, True], ids=["no-base", "with-base"])
def test_other_map_explains_its_baseline_and_keeps_the_abandoned_return_in_the_bell(engine_log, new_base):
    log, _, open_engine = engine_log
    with open_engine() as engine:
        read(engine, 10)
        log.visit(MAP)
        log.append(LOGIN)
        log.visit(HIDEOUT)
        poll(engine)
        previous = engine.tracker.current
        read(engine, 15)
        engine.tracker.inventory_moved()
        if new_base:
            read(engine, 12)

        log.visit(OTHER_MAP)
        poll(engine)

        visible = engine._visible_capture(log.at)
        assert visible["phase"] == "map"
        assert (visible["base_at"] is not None) is new_base
        assert visible["reason"] == ("relog_abandoned" if new_base else "no_base")
        notice, = engine._notices_state()["items"]
        assert (notice["phase"], notice["reason"], notice["run"]["seed"]) == ("failed", "relog_abandoned", previous.seed)


@pytest.mark.parametrize("invalidation", ["second-login", "moved-before-read"])
def test_abandoning_an_unconfirmable_return_does_not_suggest_reentering(engine_log, invalidation):
    log, _, open_engine = engine_log
    with open_engine() as engine:
        read(engine, 10)
        log.visit(MAP)
        log.append(LOGIN)
        log.visit(HIDEOUT)
        poll(engine)
        previous = engine.tracker.current
        if invalidation == "moved-before-read":
            engine.tracker.inventory_moved()
        read(engine, 15)
        if invalidation == "second-login":
            log.append(LOGIN)
            poll(engine)

        log.visit(OTHER_MAP)
        poll(engine)

        notice, = engine._notices_state()["items"]
        assert (notice["phase"], notice["reason"], notice["run"]["seed"]) == ("failed", "return_unproven", previous.seed)


@pytest.mark.parametrize("partial", [False, True], ids=["complete", "tooltip"])
def test_held_read_without_a_baseline_explains_why_the_return_is_unconfirmed(engine_log, partial):
    log, _, open_engine = engine_log
    with open_engine() as engine:
        log.visit(MAP)
        log.append(LOGIN)
        log.visit(HIDEOUT)
        poll(engine)
        if partial:
            covered = frozenset({(0, 0)})
            engine._snapshot(SnapshotResult([coin(2, 0, "chaos", 15)]), "volta", {}, 0,
                             frame(items=[(2, 0)], overlay=covered),
                             Assessment(Quality.PARTIAL, unreadable=covered, tooltip=covered))
        else:
            read(engine, 15)

        visible = engine._visible_capture(log.at)
        assert (visible["phase"], visible["reason"], visible["return_pending"]) == ("pending", "return_unproven", True)
        assert visible.get("missing_base") == "no_base"
