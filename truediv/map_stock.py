"""Stock for N maps: how many maps the active strategy can cover with the inventory that was read.

Compares catalog items in the active profile (quantity per map) with the latest
complete inventory reading. Only reads data already held by the engine, without a fresh capture or keypress.

- Without a complete, fresh reading (partial reading, changed inventory, or map in progress),
  show no numbers (`maps` and `have` are None) so stale stock is not shown as current.
- Items outside the catalog (manually priced waystones and tablets) are not counted. They go into
  `unchecked`, never becoming "0".
- Inventory only. Stash contents are excluded.
"""

from datetime import UTC, datetime
import math

from truediv.contracts import Catalog
from truediv.runs import Inventory

_EPSILON = 1e-9  # 3 ÷ 1.5 must not turn into 1.999... maps.


def map_stock(profile: dict | None, catalog: Catalog, inventory: Inventory | None, fresh: bool,
              read_at: datetime | None) -> dict | None:
    """`state.map_stock`, or None without an active profile containing a catalog item to count."""
    if not profile:
        return None
    needs: dict[str, float] = {}
    unchecked: list[str] = []
    for component in profile.get("components", []):
        if component.get("invalid"):  # Invalid saved value (costs.stored_profile). Cannot check it.
            unchecked.append(str(component.get("label") or component.get("item_id") or "item"))
            continue
        quantity = float(component.get("quantity") or 0)
        if quantity <= 0:
            continue
        item_id = component.get("item_id") if component.get("kind") == "catalog" else None
        if item_id and catalog.get(item_id) is not None:
            needs[item_id] = needs.get(item_id, 0.0) + quantity
        else:
            unchecked.append(str(component.get("label") or item_id or "item"))
    if not needs:
        return None
    known = fresh and inventory is not None
    items = []
    for item_id, need in needs.items():
        have = inventory[item_id].quantity if known and item_id in inventory else 0
        items.append({"id": item_id, "name": catalog.get(item_id).name, "need": need,
                      "have": have if known else None,
                      "maps": math.floor(have / need + _EPSILON) if known else None})
    maps = min(item["maps"] for item in items) if known else None
    # Items that run out first: with 0 maps, those missing. Otherwise, those limiting the count.
    short = [item["name"] for item in items if known and item["maps"] == maps]
    return {
        "profile": profile.get("name"),
        "maps": maps,
        "short": short,
        "items": items,
        "unchecked": unchecked,
        "read_at": read_at.astimezone(UTC).isoformat() if known and read_at else None,
    }
