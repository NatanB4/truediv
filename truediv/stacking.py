"""Non-stackable items: a stack count read in the corner does not multiply value. Quantity is always 1.

One list shared by the currency reader (unique_money), review labels, and the catalog:
- IDs checked against PoE2DB item pages (`catalog._NON_STACKABLE_IDS`, outside the currency catalog) and Crisis
  Fragments (`contracts.CRISIS_FRAGMENT_IDS`), by artwork ID (without the official artwork's "exchange:" prefix) or
  name (RePoE art comes without IDs: Raven's Reflection, Kulemak's Invitation, and so on).
- Entire types: tablets and waystones (project decision), Breachstones, reliquary keys, and Uncut and Lineage gems.
  In fully labeled development data (measurement samples), no cell of these types
  or IDs has a stack count (18 Lineage gems).
The RePoE base cache lacks stack sizes, and the class name proves nothing
(`PinnacleKeyStackable` refers to Crisis Fragments, which do not stack). Include only verified items. Official keys
outside the PoE2DB list (Olroth's, Xesht's, Ritualistic Reliquary Key, Fragments type) are excluded
until someone checks their item pages.
"""
from .catalog import _NON_STACKABLE_IDS
from .contracts import CRISIS_FRAGMENT_IDS
from .level_families import is_uncut_gem
from .money_reader import Art, exchange_id

SINGLE_IDS = _NON_STACKABLE_IDS | CRISIS_FRAGMENT_IDS
SINGLE_KINDS = frozenset({"Tablet", "Waystone", "Breachstone", "VaultKey", "LineageSupportGems", "UncutGems"})
_EXCHANGE = "exchange:"


def stacks(art: Art) -> bool:
    """Is this art for a stackable item? (False: quantity is 1 regardless of the number in the corner.)"""
    if art.kind in SINGLE_KINDS or is_uncut_gem(art.name):
        return False
    ids = {exchange_id(art.name).removeprefix(_EXCHANGE)}
    if art.item_id:
        ids.add(art.item_id.removeprefix(_EXCHANGE))
    return not ids & SINGLE_IDS
