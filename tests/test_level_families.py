"""Same-icon "(Level N)" items in the currency reader (truediv/level_families.py; B1 of the 28/11 review).

Thaumaturgic Flux levels share an icon, and the reader chose an arbitrary level that changed with inventory
position. Here use identical synthetic icons and a Roman numeral drawn with I strokes in the corner."""
from pathlib import Path

import cv2
import numpy as np
from test_vision import FakeCatalog, _render_inventory, _save_rgba

from truediv.contracts import CatalogItem, GridRect
from truediv.dimmed import is_dimmed
from truediv.level_families import cheapest, level_of, pick
from truediv.vision import InventoryReader, VisionConfig

RECT = GridRect(left=0, top=0, width=630, height=262)  # ~52 px cells, as in a 1080p screenshot


def _flux_icon() -> np.ndarray:
    icon = np.zeros((64, 64, 4), np.uint8)
    cv2.circle(icon, (30, 28), 22, (210, 170, 140, 255), -1)
    cv2.circle(icon, (24, 22), 8, (250, 230, 200, 255), -1)
    cv2.ellipse(icon, (36, 36), (12, 6), 30, 0, 360, (120, 70, 40, 255), -1)
    return icon


def _other_icon() -> np.ndarray:
    icon = np.zeros((64, 64, 4), np.uint8)
    cv2.rectangle(icon, (12, 12), (52, 52), (55, 165, 65, 255), -1)
    cv2.line(icon, (14, 50), (50, 14), (160, 230, 150, 255), 5)
    return icon


def _catalog(tmp_path: Path, levels: dict[int, float]) -> tuple[FakeCatalog, np.ndarray]:
    """One item per level (same icon, different files and prices) and an item with different artwork."""
    icon = _flux_icon()
    items = [CatalogItem(f"flux-{n}", f"Synthetic Flux (Level {n})", "Expedition",
                         _save_rgba(tmp_path / f"flux-{n}.png", icon), price, price * 100)
             for n, price in levels.items()]
    items.append(CatalogItem("alchemy", "Orb of Alchemy", "Currency", _save_rgba(tmp_path / "alchemy.png", _other_icon()),
                             0.005, 0.5))
    return FakeCatalog(items), icon


def _cell_box(row: int, col: int) -> tuple[int, int, int, int]:
    xs = [RECT.left + round(i * RECT.width / RECT.cols) for i in range(RECT.cols + 1)]
    ys = [RECT.top + round(i * RECT.height / RECT.rows) for i in range(RECT.rows + 1)]
    return ys[row], ys[row + 1], xs[col], xs[col + 1]


def _draw_numeral(img: np.ndarray, row: int, col: int, strokes: int) -> None:
    """`strokes` white I strokes (3 px, 2 px spacing) touching the bottom right, as in test_roman."""
    y0, y1, x0, x1 = _cell_box(row, col)
    h, w = y1 - y0, x1 - x0
    top, bottom, right = y0 + round(h * 0.65), y0 + round(h * 0.87), x0 + round(w * 0.92)
    for k in range(strokes):
        img[top:bottom, right - k * 5 - 3:right - k * 5] = 255


def _inventory(icon: np.ndarray, numerals: dict[tuple[int, int], int]) -> np.ndarray:
    img = _render_inventory(RECT, {pos: (icon, None) for pos in numerals}, img_wh=(RECT.width, RECT.height))
    for (row, col), strokes in numerals.items():
        if strokes:
            _draw_numeral(img, row, col, strokes)
    return img


def _read(reader: InventoryReader, img: np.ndarray) -> dict[tuple[int, int], str | None]:
    return {(i.row, i.col): i.item_id for i in reader.read(img, RECT).items}


def test_level_is_read_from_the_numeral_in_any_position(tmp_path):
    # most expensive first in the catalog: order cannot decide (argmax previously picked the first tie)
    catalog, icon = _catalog(tmp_path, {3: 2.67, 2: 0.04})
    reader = InventoryReader(catalog, VisionConfig())
    first = _read(reader, _inventory(icon, {(0, 1): 2, (3, 9): 3}))
    assert first == {(0, 1): "flux-2", (3, 9): "flux-3"}
    swapped = _read(reader, _inventory(icon, {(0, 1): 3, (3, 9): 2, (2, 5): 2}))
    assert swapped == {(0, 1): "flux-3", (3, 9): "flux-2", (2, 5): "flux-2"}


def test_unreadable_numeral_takes_the_cheapest_level(tmp_path):
    catalog, icon = _catalog(tmp_path, {3: 2.67, 2: 0.04})
    result = InventoryReader(catalog, VisionConfig()).read(_inventory(icon, {(1, 4): 0, (4, 0): 0}), RECT)
    assert {i.item_id for i in result.items} == {"flux-2"}
    assert result.total_divine == 2 * 0.04  # err low, never high


def test_level_outside_the_catalog_is_left_for_the_money_reader(tmp_path):
    catalog, icon = _catalog(tmp_path, {3: 2.67, 2: 0.04})
    result = InventoryReader(catalog, VisionConfig()).read(_inventory(icon, {(2, 2): 1}), RECT)
    assert [i.item_id for i in result.items] == [None]
    assert result.unrecognized_cells == 1 and result.total_divine == 0.0


def test_a_single_level_in_the_catalog_still_needs_its_numeral(tmp_path):
    catalog, icon = _catalog(tmp_path, {2: 0.04})
    reader = InventoryReader(catalog, VisionConfig())
    assert _read(reader, _inventory(icon, {(0, 0): 2, (0, 3): 3})) == {(0, 0): "flux-2", (0, 3): None}


def test_dimmed_cell_picks_the_member_by_the_numeral(tmp_path):
    catalog, icon = _catalog(tmp_path, {3: 2.67, 2: 0.04})
    reader = InventoryReader(catalog, VisionConfig())
    img = _inventory(icon, {(1, 1): 2})
    y0, y1, x0, x1 = _cell_box(1, 1)
    cell = np.clip(img[y0:y1, x0:x1].astype(np.float32) * [0.17, 0.22, 0.25] + [20.0, 2.5, 3.0], 0, 255).astype(np.uint8)
    assert is_dimmed(cell)
    family = reader._tier_family["flux-2"]
    assert reader._family_member(family, cell).id == "flux-2"
    # no legible Roman numeral on the dim cell: cheapest
    blank = np.clip(_inventory(icon, {(1, 1): 0})[y0:y1, x0:x1].astype(np.float32) * [0.17, 0.22, 0.25]
                    + [20.0, 2.5, 3.0], 0, 255).astype(np.uint8)
    assert reader._family_member(family, blank).id == "flux-2"


def test_pick_rules():
    members = {12: "L12", 18: "L18", 20: "L20"}
    price = {"L12": 1.44, "L18": 0.0413, "L20": 2.67}.get
    assert pick(members, 20, price) == "L20"
    assert pick(members, None, price) == "L18"
    assert pick(members, 9, price) is None
    assert cheapest({15: "b", 12: "a"}, lambda _: 0.0) == "a"  # tie (unpriced): lowest level
    assert level_of("Thaumaturgic Flux (Level 17)") == 17
    assert level_of("Greater Chaos Orb") is None
