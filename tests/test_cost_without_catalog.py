"""Strategy with an item missing from the catalog (catalog down or incomplete): the cost is unknown, not absent."""

from datetime import timedelta
import json

import pytest

from test_costs import FakeCatalog
from test_engine_capture import HIDEOUT, T0
from test_late_read import open_engine
from truediv.contracts import SnapshotResult
from truediv.costs import price_profile
from truediv.engine_catalog import EmptyCatalog
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.read_quality import Assessment, Quality
from truediv.runs import Stack

PROFILE = {"id": 1, "name": "Completa", "components": [
    {"kind": "catalog", "item_id": "chaos", "quantity": 4},
    {"kind": "manual", "label": "Waystone", "price": 0.5, "unit": "div", "quantity": 1},
    {"kind": "catalog", "item_id": "exalted", "quantity": 3}]}


@pytest.mark.parametrize(("catalog", "unpriced", "total"), [(EmptyCatalog(), ["chaos", "exalted"], 0.5),
                                                             (FakeCatalog(), ["chaos"], 0.506)])
def test_item_that_is_not_in_the_catalog_is_unpriced_and_never_left_out(catalog, unpriced, total):
    cost = price_profile(PROFILE, catalog)
    assert [line.item_id for line in cost.lines if line.unpriced] == unpriced and cost.unpriced == len(unpriced)
    assert len(cost.lines) == 3 and round(cost.total, 6) == total
    assert [line.quantity for line in cost.lines] == [4, 1, 3]
    assert all(line.unit_divine == 0 for line in cost.lines if line.unpriced)


def test_map_played_without_the_catalog_is_marked_and_is_never_firm(tmp_path, monkeypatch):
    monkeypatch.setattr("test_late_read.CACHE", tmp_path / "cache")  # does not exist: the engine starts without a catalog
    engine = open_engine(tmp_path)
    engine.store.db.execute("INSERT INTO cost_profiles (id, name, profile_json) VALUES (1, 'Completa', ?)",
                            (json.dumps({k: v for k, v in PROFILE.items() if k != "id"}),))
    engine.store.set_setting("active_profile", "1")
    profile, = engine.costs.profiles()
    assert (profile["cost"], profile["cost_unpriced"]) == (0.5, 2)
    engine._snapshot(SnapshotResult(), "passiva", {}, 1.0, None, Assessment(Quality.COMPLETE), inventory={"chaos": Stack(10, 0.1)})
    for at, area, seed in ((10, "MapPit", 7), (20, HIDEOUT, 1)):
        engine.tracker.feed(AreaGenerated(T0 + timedelta(minutes=at), area, seed))
        engine.tracker.feed(AreaLoaded(T0 + timedelta(minutes=at), area, seed))
    engine._snapshot(SnapshotResult(), "volta", {}, 1.0, None, Assessment(Quality.COMPLETE), inventory={"chaos": Stack(14, 0.1)})
    run = engine.tracker.runs[-1]
    assert run.cost.unpriced == 2 and run.cost_divine == 0.5
    sent = []
    engine.emit = sent.append
    engine.publish(force=True)
    shown = sent[-1]["current"]
    assert shown["cost_unpriced"] == 2 and "cost_unpriced" in [reason["code"] for reason in shown["confidence"]["reasons"]]
    assert shown["confidence"]["level"] != "firm"
    engine.store.close()
