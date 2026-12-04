"""Non-stackable items read by the monetary reader get quantity 1 (truediv/stacking.py; R2 of the 28/11 review).

Previously the guard applied only to labels. The corner count (a phantom "4" in An Audience with the King artwork came
within 0.021 of the floor) multiplied the value of tablets, waystones, keys, invitations, fates, and Breachstones."""
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from truediv.grid_shapes import Footprint
from truediv.money_reader import Art, MoneyHit, MoneyPrices, MoneyReader
from truediv.stacking import stacks
from truediv.unique_money import MoneyCells, money_key

ICON = Path("x.png")
SINGLE = [
    Art("Breach Tablet", True, "Tablet", ICON, "tablet:breach"),
    Art("Waystone (Tier 15)", True, "Waystone", ICON),
    Art("Chayula's Breachstone", True, "Breachstone", ICON),
    Art("Olroth's Reliquary Key", True, "VaultKey", ICON),
    Art("Kulemak's Invitation", True, "Fragments", ICON, "exchange:kulemaks-invitation"),  # official, trade ID
    Art("Raven's Reflection", True, "MapFragment", ICON),  # from RePoE with no ID: use the name
    Art("Ancient Crisis Fragment", True, "Fragments", ICON, "ancient-crisis-fragment"),  # app catalog
    Art("Deadly Fate", True, "MapFragment", ICON),
    Art("Bhatair's Vengeance", True, "LineageSupportGems", ICON, "exchange:bhatairs-vengeance"),
]
STACKED = [
    Art("Chaos Orb", True, "Currency", ICON, "chaos"),
    Art("Simulacrum Splinter", True, "Delirium", ICON, "exchange:simulacrum-splinter"),
    Art("Breach Splinter", True, "Breach", ICON),
]


def test_only_confirmed_kinds_and_ids_are_single():
    assert [stacks(a) for a in SINGLE] == [False] * len(SINGLE)
    assert [stacks(a) for a in STACKED] == [True] * len(STACKED)


class Cells(MoneyCells):
    def __init__(self) -> None:
        self.money = MoneyReader([])
        self._money_arts = {}
        self.currency_value = lambda key: None
        self.money_prices = MoneyPrices({})
        self.prices = SimpleNamespace(value=lambda piece: 0.0)


def test_corner_number_of_a_single_item_does_not_multiply_it():
    arts = SINGLE + STACKED
    decided = [(SimpleNamespace(footprint=Footprint(col, 0, 1, 1), named=False), False, MoneyHit(art, 0.9, 0.1))
               for col, art in enumerate(arts)]
    asked = []

    def read_quantity(row: int, col: int) -> int:
        asked.append(col)
        return 4  # phantom "4" in the corner

    cells = Cells()
    cells._inventory(decided, read_quantity)
    quantity = {key: q for _, key, q in cells.last_value_items}
    assert [quantity[money_key(a)] for a in SINGLE] == [1] * len(SINGLE)
    assert [quantity[money_key(a)] for a in STACKED] == [4] * len(STACKED)
    assert sorted(asked) == list(range(len(SINGLE), len(arts)))  # the non-stackable item's corner is never read


def test_the_quantity_prefetch_skips_single_items():
    cells = Cells()
    grid = np.zeros((262, 630, 3), np.uint8)
    hits = {Footprint(0, 0, 1, 1): MoneyHit(SINGLE[0], 0.9, 0.1), Footprint(1, 0, 1, 1): MoneyHit(STACKED[0], 0.9, 0.1)}
    cells._money_many = lambda grid, cells: [hits[f] for f in cells]
    _, quantities = cells._read_money(grid, list(hits), lambda row, col: 7)
    assert quantities == {(0, 1): 7}
