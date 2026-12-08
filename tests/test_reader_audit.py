"""Reader decision checks with versioned icons and synthetic grids."""

from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np
import pytest
from test_split_pieces import _scan
from test_vision import FakeCatalog, _draw_shipped_stack, _render_inventory

from truediv.base_catalog import BaseCatalog
from truediv.catalog import LocalCatalog
from truediv.contracts import GridRect
from truediv.loot_diff import inventory_from
from truediv.money_reader import PAD, Art, MoneyHit, MoneyReader, cell_region
from truediv.roman import read_level
from truediv.segmenter import Footprint
from truediv.unknown_cells import unknown_cells
from truediv.vision import InventoryReader

ROOT = Path(__file__).resolve().parents[1]
GRID = GridRect(0, 0, 630, 262)
CELL = Footprint(3, 1, 1, 1)


def _base_art(name, kind, item_id=None):
    bases = BaseCatalog(ROOT / "seed/data/cache")
    item = next(i for i in bases.items.values() if i.name == name)
    return Art(name, item_id is not None, kind, bases.icon_path(item), item_id)


def _coins():
    return LocalCatalog(ROOT / "data/cache")


def _frame(placements):
    icons = {rc: (cv2.imread(str(path), cv2.IMREAD_UNCHANGED), None) for rc, path in placements.items()}
    return _render_inventory(GRID, icons, img_wh=(GRID.width, GRID.height), background=(45, 16, 10))


def _cell(frame, row, col):
    left, right = (round(x * GRID.width / GRID.cols) for x in (col, col + 1))
    top, bottom = (round(y * GRID.height / GRID.rows) for y in (row, row + 1))
    return frame[top:bottom, left:right]


def test_tier_numeral_does_not_turn_adjacent_equipment_into_waystone(monkeypatch):
    anchor = _base_art("Waystone (Tier 15)", "Waystone", "exchange:waystone-15")
    tier = _base_art("Waystone (Tier 1)", "Waystone", "exchange:waystone-1")
    ring = _base_art("Gold Ring", "Ring")
    money = MoneyReader([anchor, tier, ring])
    frame = _frame({(1, 3): anchor.path, (2, 3): ring.path})
    # One white stroke in the numeral's position. Real OCR reads it as tier I.
    cv2.line(_cell(frame, 2, 3), (49, 36), (49, 49), (255, 255, 255), 1)
    equipment = cell_region(frame, 2, 3)
    hit = money.read(equipment)
    if hit is None or money.is_money_hit(hit) or hit.other <= hit.score:
        pytest.fail("A arte da segunda célula precisa favorecer o equipamento.")
    if read_level(_cell(frame, 2, 3)) != 1:
        pytest.fail("O numeral sintético precisa ser lido como tier I.")
    assert read_level(_cell(frame, 1, 3)) is None
    anchor_hit = money.read(cell_region(frame, 1, 3))
    assert money.is_money_hit(anchor_hit) and anchor_hit.art == anchor

    _, extras, _, _ = _scan(monkeypatch, [], {}, frame, money_reader=money, currency_value=lambda _: 1.5)
    assert {key: stack.value_divine_unit for key, stack in extras.items()} == {anchor.item_id: 1.5}


def _synthetic_waystone_scene(folder, case):
    # 51 px template as used by the reader in the reference grid. Transparency shows the background.
    rng = np.random.default_rng(8481)
    pixels = rng.integers(64, 192, (6, 51, 51, 3), dtype=np.uint8)
    if case == "similar-monetary":
        pixels[2] = np.rint(0.7 * pixels[0] + 0.3 * pixels[2]).astype(np.uint8)
    alpha = np.zeros((51, 51), dtype=np.uint8)
    alpha[12:34, 15:36] = 255
    arts = []
    for i, (name, kind, monetary) in enumerate([
        ("Waystone (Tier 1)", "Waystone", True), ("Waystone (Tier 2)", "Waystone", True),
        ("Synthetic Orb", "Currency", True), ("Synthetic Shard", "Fragment", True),
        ("Synthetic Ring", "Ring", False), ("Synthetic Gem", "Gem", False),
    ]):
        path = folder / f"{i}.png"
        assert cv2.imwrite(str(path), np.dstack((pixels[i], alpha)))
        arts.append(Art(name, monetary, kind, path))
    money = MoneyReader(arts, refine=False)
    assert money.size == 51
    background = (18, 18, 18) if case == "neutral-background" else (45, 16, 10)
    region = np.full_like(pixels[0], background)
    region[alpha > 0] = pixels[0][alpha > 0]
    mask = np.zeros(alpha.shape, dtype=bool)
    mask[20:25, 15:36] = True
    if case == "raw-below-floor":
        mask[20:28, 15:36] = True  # the text inverts more artwork, while still leaving over half the template
    if case == "excessive-coverage":
        mask = alpha == 0
        mask[33:, 40:] = False  # leaves artwork and numeral visible despite cell coverage
        region[mask] //= 2
    elif case == "too-little-art":
        mask[12:34, 15:28] = True  # little cell coverage, lots of opaque template coverage
        region[mask] = np.rint((region[mask].astype(float) + 128) / 2).astype(np.uint8)
    else:
        region[mask] = 255 - region[mask]
    cell = region[PAD:-PAD, PAD:-PAD]
    cv2.line(region, (46, 33), (46, 45), (255, 255, 255), 2)
    assert read_level(cell) == 1
    if case == "no-mask":
        mask.fill(False)
    if case == "numeral-covered":
        mask[31:48, 43:50] = True
    return money, region, mask


@pytest.mark.parametrize(("case", "accepted"), [
    ("text", True), ("no-mask", False), ("numeral-covered", False), ("similar-monetary", False),
    ("raw-below-floor", False), ("neutral-background", False), ("excessive-coverage", False),
    ("too-little-art", False),
])
def test_waystone_rechecks_only_visible_art_and_numeral(tmp_path, case, accepted):
    money, region, mask = _synthetic_waystone_scene(tmp_path, case)
    rival, shard, ring, gem = money.fine_scores(region, [2, 3, 4, 5])
    initial = MoneyHit(money.arts[2 if rival >= shard else 3], float(max(rival, shard)), float(max(ring, gem)))
    assert not money.is_money_hit(initial)

    recovered = money.read_covered_waystone(initial, region, lambda: mask)

    if accepted:
        assert money.is_money_hit(recovered) and recovered.art.name == "Waystone (Tier 1)"
    else:
        assert recovered is initial


def test_near_tie_with_equipment_does_not_add_a_monetary_item(monkeypatch):
    coin = _coins().get("chaos")
    art = Art(coin.name, True, coin.category, coin.icon_path, coin.id)
    ring = _base_art("Gold Ring", "Ring")
    money = MoneyReader([art, ring])
    frame = _frame({(1, 3): ring.path})
    monkeypatch.setattr(money, "_read_regions", lambda regions, coarse=None: [MoneyHit(art, 0.610, 0.609)] * len(regions))

    _, extras, _, reader = _scan(
        monkeypatch, [], {}, frame, footprint=CELL, money_reader=money,
        read_quantity=lambda r, c: 1, currency_value=lambda _: 1.5,
    )
    assert extras == {}
    assert reader.last_other_pieces == ((CELL, False),)


def test_weak_art_and_weak_stack_do_not_confirm_a_catalog_coin(monkeypatch):
    coin = replace(_coins().get("chaos"), value_divine=1.5)
    frame = _frame({(1, 3): coin.icon_path})
    _draw_shipped_stack(_cell(frame, 1, 3), "2")  # glyph in the artwork, no real stack
    reader = InventoryReader(FakeCatalog([coin]))
    monkeypatch.setattr(reader, "_match_ranked", lambda cell: (coin, 0.78, [0]))
    monkeypatch.setattr(reader, "_match_digits", lambda *args, **kwargs: (2, 0.610))

    result, _, _, _ = _scan(
        monkeypatch, lambda cells: reader.read_positions(frame, GRID, cells), {}, frame, footprint=CELL,
    )
    assert result.unrecognized_cells == 1 and result.items[0].item_id is None


@pytest.mark.parametrize("agree,quantity", [(False, None), (True, 2)])
def test_confident_catalog_coin_needs_corroboration_for_a_weak_single_digit(monkeypatch, agree, quantity):
    coin = replace(_coins().get("chaos"), value_divine=1.5)
    frame = _frame({(1, 3): coin.icon_path})
    _draw_shipped_stack(_cell(frame, 1, 3), "2")
    reader = InventoryReader(FakeCatalog([coin]))
    monkeypatch.setattr(reader, "_match_ranked", lambda *_args, **_kwargs: (coin, 0.98, [0]))

    def match(glyphs, floor, penalty, cache, narrow=False):
        for glyph in glyphs:
            cache[glyph.pixels.shape, glyph.pixels.tobytes()] = (2, 0.72, 2 if agree else 7, 0.77)
        return 2, 0.620

    monkeypatch.setattr(reader, "_match_digits", match)
    result, extras, _, _ = _scan(
        monkeypatch, lambda cells: reader.read_positions(frame, GRID, cells), {}, frame, footprint=CELL,
    )
    item, = result.items
    assert (item.name, item.quantity) == (coin.name, quantity) and extras == {}
    if quantity is None:
        cell, = unknown_cells(frame, result)
        assert cell.quantity is None
        assert cell.pending_item_id == coin.id
        assert item.item_id == coin.id
        assert item.value_divine_unit is item.value_divine_total is item.value_exalted_total is None
        assert result.unrecognized_cells == 1 and result.total_divine == 0.0 and inventory_from(result) == {}
    else:
        assert inventory_from(result)[coin.id].quantity == 2 and result.total_divine == 3.0


def test_weak_stack_glyph_goes_to_review_without_value_from_money_reader(monkeypatch):
    coin = _coins().get("chaos")
    art = Art(coin.name, True, coin.category, coin.icon_path, coin.id)
    money = MoneyReader([art])
    frame = _frame({(1, 3): coin.icon_path})
    _draw_shipped_stack(_cell(frame, 1, 3), "2")  # glyph in the artwork, no real stack
    reader = InventoryReader(FakeCatalog([]))
    monkeypatch.setattr(reader, "_match_digits", lambda *args, **kwargs: (2, 0.610))
    monkeypatch.setattr(money, "_read_regions", lambda regions, coarse=None: [MoneyHit(art, 0.92, 0.4)] * len(regions))

    result, extras, _, _ = _scan(
        monkeypatch, [], {}, frame, footprint=CELL, money_reader=money,
        read_quantity=lambda r, c: reader.read_quantity(_cell(frame, r, c)), currency_value=lambda _: 1.5,
    )
    assert extras == {} and result.unrecognized_cells == 1
    item, = result.items
    assert (item.item_id, item.name, item.quantity, item.value_divine_total) == (coin.id, coin.name, None, None)
    cell, = unknown_cells(frame, result)
    assert (cell.row, cell.col, cell.quantity) == (1, 3, None)
    assert cell.pending_item_id == coin.id
