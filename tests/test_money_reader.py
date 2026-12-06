import cv2
import numpy as np
import pytest

from types import SimpleNamespace

from truediv.money_reader import SCALE, Art, MoneyHit, MoneyReader, cell_region, money_arts


@pytest.mark.parametrize(("initial", "suggested"), [
    ("Splinter of Esh", "Kulemak's Invitation"),
    ("Preserved Rib", "Gnawed Rib"),
])
def test_art_veto_cannot_confirm_the_suggested_item(tmp_path, initial, suggested):
    first = Art(initial, True, "Currency", tmp_path / "initial.png")
    rival = Art(suggested, True, "Currency", tmp_path / "suggested.png")
    reader = MoneyReader([])
    reader.art_checks = SimpleNamespace(invitation=lambda *_: (rival, 0.9), invitation_confirmed=lambda *_: False,
                                        rival=lambda *_: (rival, 0.9))
    region = np.zeros((56, 56, 3), np.uint8)
    veto = reader._refine(MoneyHit(first, 0.8, 0.3), region)
    assert veto.identity_pending and veto.art == rival
    assert not reader.is_money_hit(veto)
    assert reader._refine(veto, region) is veto
    assert reader._prefer_bright(veto, MoneyHit(rival, 0.99, 0.1)) is veto
    assert reader.read_covered_waystone(veto, region, lambda: pytest.fail("Unexpected occlusion retry")) is veto


def test_emblem_fallback_only_suggests_a_guarded_identity(monkeypatch, tmp_path):
    first = Art("Splinter of Esh", True, "Breach", tmp_path / "initial.png")
    rival = Art("Kulemak's Invitation", True, "Fragments", tmp_path / "rival.png")
    reader = MoneyReader([])
    reader.twins = SimpleNamespace(resolve=lambda *_: rival)
    monkeypatch.setattr(reader, "_main_tie", lambda *_: True)
    suggestion = reader._refine(MoneyHit(first, 0.9, 0.3), np.zeros((56, 56, 3), np.uint8))
    assert suggestion.art == rival and not reader.is_money_hit(suggestion)


def _icon(seed):
    rng = np.random.default_rng(seed)
    rgb = cv2.GaussianBlur(rng.integers(0, 255, (47, 47, 3), dtype=np.uint8), (5, 5), 0)
    return np.dstack([rgb, np.full((47, 47), 255, np.uint8)])


def _grid_with(icon, row, col):
    """Grid with the 1x1 icon drawn as in the game (47 px × SCALE, centered)."""
    grid = np.full((262, 630, 3), (45, 16, 10), np.uint8)
    size = round(47 * SCALE)
    t = cv2.resize(icon[:, :, :3], (size, size), interpolation=cv2.INTER_AREA)
    cw, ch = 630 / 12, 262 / 5
    y0, x0 = round(row * ch + (ch - size) / 2), round(col * cw + (cw - size) / 2)
    grid[y0:y0 + size, x0:x0 + size] = t
    return grid


def _reader(tmp_path, icons_money, icons_other):
    arts = []
    for i, icon in enumerate(icons_money + icons_other):
        path = tmp_path / f"{i}.png"
        cv2.imwrite(str(path), icon)
        arts.append(Art(f"art{i}", i < len(icons_money), "Tablet" if i < len(icons_money) else "Ring", path))
    return MoneyReader(arts)


def test_money_art_is_read_as_money_and_equipment_is_not(tmp_path):
    money, ring = _icon(1), _icon(2)
    reader = _reader(tmp_path, [money, _icon(3)], [ring, _icon(4)])
    hit = reader.read(cell_region(_grid_with(money, 2, 5), 2, 5))
    assert reader.is_money_hit(hit) and hit.art.name == "art0"
    other = reader.read(cell_region(_grid_with(ring, 2, 5), 2, 5))
    assert not reader.is_money_hit(other)


def test_numbers_in_the_corners_do_not_change_the_reading(tmp_path):
    money = _icon(1)
    reader = _reader(tmp_path, [money], [_icon(2)])
    grid = _grid_with(money, 1, 1)
    cv2.putText(grid, "12", (round(52.5) + 4, round(52.4) + 16), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 2)
    assert reader.is_money_hit(reader.read(cell_region(grid, 1, 1)))


def test_catalog_keeps_app_currency_first_and_drops_duplicates(tmp_path):
    path = tmp_path / "a.png"
    cv2.imwrite(str(path), _icon(1))

    class _Item:
        def __init__(self, name, item_id):
            self.name, self.id, self.category, self.icon_path = name, item_id, "Currency", path

    arts = money_arts([_Item("Divine Orb", "divine"), _Item("Divine Orb", "divine-dup")],
                      extra=[Art("Divine Orb", True, "Currency", path), Art("Some Tablet", True, "Tablet", path)])
    assert [(a.name, a.item_id) for a in arts] == [("Divine Orb", "divine"), ("Some Tablet", None)]


def test_gem_art_is_measured_and_never_read_as_money(tmp_path):
    money, gem = _icon(1), _icon(7)
    arts = []
    for i, (icon, is_money, kind) in enumerate([(money, True, "Tablet"), (gem, False, "Gem"), (_icon(9), False, "Ring")]):
        path = tmp_path / f"{i}.png"
        cv2.imwrite(str(path), icon)
        arts.append(Art(f"art{i}", is_money, kind, path))
    reader = MoneyReader(arts)
    hit = reader.read(cell_region(_grid_with(gem, 0, 3), 0, 3))
    assert hit.gem > 0.75 and not reader.is_money_hit(hit)


def test_flat_tinted_cell_is_not_compared(tmp_path):
    """Flat part of a large item (only the occupied cell's blue background): the channel difference matched any
    bluish icon (Splinter of Esh with a 0.67 score in real screenshots)."""
    blue = _icon(5)
    blue[:, :, 0] = np.clip(blue[:, :, 0].astype(int) + 90, 0, 255)
    blue[:, :, 1:3] //= 3
    reader = _reader(tmp_path, [blue], [_icon(2)])
    empty_tinted = np.full((262, 630, 3), (45, 16, 10), np.uint8)
    assert reader.read(cell_region(empty_tinted, 2, 5)) is None
    assert reader.read_many([cell_region(empty_tinted, 0, 0), cell_region(_grid_with(blue, 2, 5), 2, 5)])[0] is None
    hit = reader.read(cell_region(_grid_with(blue, 2, 5), 2, 5))
    assert reader.is_money_hit(hit) and hit.art.name == "art0"


def test_empty_cell_under_a_tooltip_key_is_not_money(tmp_path, monkeypatch):
    """Tooltip's beige "CTRL" key over an empty cell: reject its weak monetary match (Preserved Cranium,
    0.69 in real screenshots). The same read in an occupied cell remains valid."""
    money = _icon(1)
    reader = _reader(tmp_path, [money], [_icon(2)])
    hit = MoneyHit(reader.arts[0], 0.68, 0.65)
    monkeypatch.setattr(reader, "_read_regions", lambda regions, coarse=None: [hit] * len(regions))
    empty = np.full((262, 630, 3), (5, 5, 5), np.uint8)
    empty[12:24, 16:43] = (118, 160, 186)  # the key in cell (0, 0)
    occupied = np.full((262, 630, 3), (45, 16, 10), np.uint8)  # item: artwork in the middle, tinted background at the corners
    occupied[11:41, 11:41] = money[8:38, 8:38, :3]
    occupied[12:24, 16:43] = (118, 160, 186)  # the same key over the item
    assert reader.read(cell_region(empty, 0, 0)) is None
    assert reader.read(cell_region(empty, 3, 3)) is hit  # empty cell without a key: the comparison applies
    assert reader.read(cell_region(occupied, 0, 0)) is hit
    hit = MoneyHit(reader.arts[0], 0.94, 0.47)  # strong read (beige-framed Lineage gem): rule does not apply
    assert reader.read(cell_region(empty, 0, 0)) is hit
