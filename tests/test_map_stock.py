from datetime import UTC, datetime
from pathlib import Path

from truediv.contracts import CatalogItem
from truediv.map_stock import map_stock
from truediv.runs import Stack

AT = datetime(2026, 11, 26, 9, 0, tzinfo=UTC)


class Catalog:
    def __init__(self):
        self._items = {
            "breach-tablet": CatalogItem("breach-tablet", "Breach Tablet", "Tablets", Path("x.png"), 0.05, 25.0),
            "crisis": CatalogItem("crisis", "Ancient Crisis Fragment", "Fragments", Path("x.png"), 0.8, 400.0),
        }

    def get(self, item_id):
        return self._items.get(item_id)


PROFILE = {
    "name": "Breach",
    "components": [
        {"kind": "catalog", "item_id": "breach-tablet", "quantity": 1},
        {"kind": "catalog", "item_id": "crisis", "quantity": 2},
        {"kind": "manual", "label": "Waystone T15", "price": 100, "unit": "ex", "quantity": 1},
    ],
}


def _inventory(**quantities):
    return {key: Stack(quantity, 0.1) for key, quantity in quantities.items()}


def test_maps_are_limited_by_the_item_that_runs_out_first():
    stock = map_stock(PROFILE, Catalog(), _inventory(**{"breach-tablet": 3, "crisis": 9}), True, AT)
    assert stock["maps"] == 3 and stock["short"] == ["Breach Tablet"]
    assert {i["id"]: (i["have"], i["need"], i["maps"]) for i in stock["items"]} == {
        "breach-tablet": (3, 1.0, 3), "crisis": (9, 2.0, 4)}
    assert stock["unchecked"] == ["Waystone T15"]  # outside the catalog: never becomes 0
    assert stock["profile"] == "Breach" and stock["read_at"] == AT.isoformat()


def test_missing_item_gives_zero_maps_and_names_it():
    stock = map_stock(PROFILE, Catalog(), _inventory(crisis=10), True, AT)
    assert stock["maps"] == 0 and stock["short"] == ["Breach Tablet"]
    assert next(i for i in stock["items"] if i["id"] == "breach-tablet")["have"] == 0


def test_empty_inventory_gives_zero_maps_for_every_item():
    stock = map_stock(PROFILE, Catalog(), {}, True, AT)
    assert stock["maps"] == 0 and stock["short"] == ["Breach Tablet", "Ancient Crisis Fragment"]


def test_partial_or_stale_read_shows_no_number():
    for inventory, fresh in ((_inventory(**{"breach-tablet": 3, "crisis": 9}), False), (None, True), (None, False)):
        stock = map_stock(PROFILE, Catalog(), inventory, fresh, AT)
        assert stock["maps"] is None and stock["short"] == [] and stock["read_at"] is None
        assert all(i["have"] is None and i["maps"] is None for i in stock["items"])


def test_fractional_quantities_do_not_lose_a_map_to_rounding():
    profile = {"name": "x", "components": [{"kind": "catalog", "item_id": "crisis", "quantity": 1.5}]}
    assert map_stock(profile, Catalog(), _inventory(crisis=3), True, AT)["maps"] == 2


def test_nothing_to_count_without_active_profile_or_catalog_items():
    assert map_stock(None, Catalog(), _inventory(crisis=3), True, AT) is None
    manual_only = {"name": "x", "components": [{"kind": "manual", "label": "Waystone", "price": 1, "unit": "div"}]}
    assert map_stock(manual_only, Catalog(), _inventory(crisis=3), True, AT) is None
    gone = {"name": "x", "components": [{"kind": "catalog", "item_id": "sumiu", "quantity": 1},
                                        {"kind": "catalog", "item_id": "crisis", "quantity": 0}]}
    assert map_stock(gone, Catalog(), _inventory(crisis=3), True, AT) is None  # zero does not count


def test_active_profile_feeds_the_stock(tmp_path):
    from truediv.cost_desk import CostDesk
    from truediv.runs import RunTracker
    from truediv.store import RunStore

    desk = CostDesk(RunStore(tmp_path / "runs.db"), Catalog())
    assert desk.active_profile() is None
    desk.handle("profile_save", {"profile": PROFILE}, RunTracker())
    profile_id = desk.store.profiles()[0]["id"]
    desk.handle("profile_activate", {"id": profile_id}, RunTracker())
    stock = map_stock(desk.active_profile(), desk.catalog, _inventory(**{"breach-tablet": 2, "crisis": 2}), True, AT)
    assert stock["profile"] == "Breach" and stock["maps"] == 1 and stock["short"] == ["Ancient Crisis Fragment"]


def test_demo_walks_through_every_stock_tone():
    from truediv.catalog import LocalCatalog
    from truediv.demo import PROFILE as DEMO_PROFILE, _demo_stock

    catalog = LocalCatalog(Path("data/cache"))
    maps = [_demo_stock(t, DEMO_PROFILE, catalog, AT)["maps"] for t in (6, 18, 28.5, 30)]
    assert maps == [3, 1, None, 0]  # green, amber, partial read without a number, pink
