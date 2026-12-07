"""Recall regressions rendered from the offline catalog, without captured inventory cells."""

import os
from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np
import pytest

from test_catalog_confusions import highlight, region, write_level, write_stack
from truediv.base_catalog import BaseCatalog
from truediv.catalog import LocalCatalog
from truediv.extra_arts import ExtraArtCatalog
from truediv.gem_arts import GemArtLibrary
from truediv.money_catalog import OfficialMoneyCatalog
from truediv.money_reader import MoneyReader, _rgba, money_arts
from truediv.price_client import DEFAULT_URL
from truediv.unique_catalog import UniqueCatalog
from truediv.vision import InventoryReader


@pytest.fixture(scope="module")
def cache():
    configured = os.environ.get("TRUEDIV_TEST_CACHE")
    path = Path(configured) if configured else Path(__file__).resolve().parents[1] / "data/cache"
    if not OfficialMoneyCatalog(path).arts():
        pytest.skip("Provide an offline official-art cache via TRUEDIV_TEST_CACHE")
    return path


@pytest.fixture(scope="module")
def money(cache):
    catalog = LocalCatalog(cache)
    extras = ExtraArtCatalog(DEFAULT_URL, cache).arts() + GemArtLibrary(cache).arts()
    return MoneyReader(money_arts(catalog.items(), BaseCatalog(cache), UniqueCatalog(DEFAULT_URL, cache), extras))


def draw(art, *, width=51, gain=1.0, gray=False, size=52):
    icon = cv2.resize(_rgba(art.path), (width, width), interpolation=cv2.INTER_AREA)
    color = icon[:, :, :3]
    if gray:
        color = cv2.cvtColor(cv2.cvtColor(color, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
    alpha = icon[:, :, 3:] / 255 * gain
    cell = np.full((size, size, 3), (29, 1, 1), np.uint8)
    offset = (size - width) // 2
    canvas = cell[offset:offset + width, offset:offset + width]
    canvas[:] = np.rint(color * alpha + canvas * (1 - alpha))
    return cell


def check_money(reader, cell, name):
    hit = reader.read(region(cell))
    assert reader.is_money_hit(hit) and not hit.level_pending and hit.art.name == name


@pytest.mark.parametrize(("tier", "numeral"), [(12, "XII"), (13, "XIII"), (14, "XIV"), (15, "XV")])
def test_waystone_long_numeral_overlaps_the_art(money, tier, numeral):
    name = f"Waystone (Tier {tier})"
    art = next((a for a in money.arts if a.name == name and (a.item_id or "").endswith("arte nova")), None)
    if art is None:
        pytest.skip("The offline cache lacks the current Waystone art")
    cell = draw(art, width=52)
    write_level(cell, numeral, intensity=195, right=47)
    check_money(money, cell, name)


def test_regal_shard_is_recognized_when_the_game_desaturates_it(money):
    name = "Regal Shard"
    cell = draw(money.by_name[name], width=52, gain=0.55, gray=True)
    write_stack(cell, "1", intensity=129)
    check_money(money, cell, name)


def test_dim_invitation_keeps_its_identity(money):
    name = "Kulemak's Invitation"
    check_money(money, draw(money.by_name[name], gain=0.36), name)


def test_partly_covered_dim_invitation_stays_pending(money):
    cell = draw(money.by_name["Kulemak's Invitation"], gain=0.24)
    cell[:, :10] = (10, 10, 10)
    hit = money.read(region(cell))
    assert hit is not None and hit.identity_pending


def test_twilight_key_emblem_survives_text_above_its_art(money):
    name = "Twilight Reliquary Key"
    cell = draw(money.by_name[name])
    cell[:13] = (19, 18, 15)
    cv2.putText(cell, "Key info", (0, 10), cv2.FONT_HERSHEY_SIMPLEX, 0.35, (200, 204, 210), 1, cv2.LINE_AA)
    check_money(money, cell, name)


@pytest.mark.parametrize("number", [8, 80, 88])
def test_ambiguous_wide_exalted_counter_needs_ocr_support(cache, money, number):
    def glyph(x, base):
        cv2.rectangle(cell, (x, 8), (x + 7, 17), (235,) * 3, 1)
        if base == "8":
            cell[13, x:x + 8] = (235,) * 3

    cell = draw(money.by_name["Exalted Orb"])
    for idx, digit in enumerate(str(number)):
        glyph(3 + idx * 10, digit)
    item, _, quantity = InventoryReader(LocalCatalog(cache))._read_occupied_cell(cell, False)
    assert item is not None and item.name == "Exalted Orb"
    assert quantity in (None, 1)


@pytest.fixture(scope="module")
def currency(cache):
    return InventoryReader(LocalCatalog(cache))


def test_overlaid_letter_does_not_create_an_exalted_stack(currency, money):
    cell = draw(money.by_name["Exalted Orb"])
    write_stack(cell, "1")
    cell[5:19, 2:12] = (29, 1, 1)
    # A block B with two enclosed holes, as in text drawn over the count.
    cell[8:18, 3] = (235,) * 3
    for y in (8, 13, 17):
        cell[y, 3:10] = (235,) * 3
    cell[9:13, 10] = cell[14:17, 10] = (235,) * 3
    item, _, quantity = currency._read_occupied_cell(cell, False)
    assert item is not None and item.name == "Exalted Orb"
    assert quantity in (None, 1)


@pytest.mark.parametrize("count", [1, 2, 8, 10, 13, 20, 22, 29, 30, 40, 70, 92, 99])
@pytest.mark.parametrize("lighting", ["lit", "dimmed", "highlighted"])
def test_exalted_clean_stack_never_overcounts(currency, money, count, lighting):
    layouts = [(5, 9, 200), (7, 10, 220), (7, 11, 200), (8, 12, 235), (3, 13, 255),
               (6, 13, 150), (9, 8, 235), (4, 11, 255)]
    for top, height, intensity in layouts:
        cell = draw(money.by_name["Exalted Orb"])
        write_stack(cell, str(count), intensity=intensity, top=top, cap_height=height)
        if lighting == "dimmed":
            cell = np.clip(cell * 0.36 + [20, 3, 3], 0, 255).astype(np.uint8)
        elif lighting == "highlighted":
            cell = highlight(cell)
        item, _, quantity = currency._read_occupied_cell(cell, False)
        assert item is not None and item.name == "Exalted Orb"
        for route, read in [("catalog", quantity), ("fallback", currency.read_quantity(cell))]:
            assert read is None or 1 <= read <= count, (route, top, height, intensity, read)


def test_split_bar_in_waystone_numeral_leaves_tier_pending(money):
    art = money.by_name["Waystone (Tier 11)"]
    reader = MoneyReader([art, replace(art, name="Waystone (Tier 12)", item_id="exchange:waystone-12")])
    cell = draw(art)
    write_level(cell, "XI")
    cell[38:51, 45] = (4, 4, 4)
    hit = reader.read(region(cell))
    assert reader.is_money_hit(hit) and hit.level_pending


@pytest.mark.parametrize(("occlusion", "filename", "right"), [
    pytest.param("right", "b7cd06b32d_EndgameMap11.png", 50, id="t11-right"),
    pytest.param("upper", "6af952e7183e70799771d8cbda4359e97cdb3d5cb8576db1be78cd2c9af1a558.png", 47,
                 id="t11-upper"),
])
def test_waystone_with_partial_shading_does_not_confirm_wrong_tier(money, occlusion, filename, right):
    name = "Waystone (Tier 11)"
    art = next((art for art in money.arts if art.name == name and art.path.name == filename), None)
    if art is None:
        pytest.skip("The offline cache lacks this Waystone artwork")
    cell = draw(art, width=47)
    write_level(cell, "XI", intensity=195, right=right)
    shaded = cell[:, 44:] if occlusion == "right" else cell[:34]
    gain, offset = (0.45, 9) if occlusion == "right" else (0.55, 11)
    shaded[:] = shaded * gain + offset
    hit = money.read(region(cell))
    assert money.is_money_hit(hit)
    assert hit.level_pending or hit.art.name == name


@pytest.mark.parametrize(("top", "dimmed"), [
    pytest.param(7, False, id="ex20-fallback-lit-7"),
    pytest.param(9, False, id="ex20-fallback-lit-9"),
    pytest.param(9, True, id="ex20-fallback-dim-9"),
])
def test_exalted_stack_next_to_art_in_fallback(currency, money, top, dimmed):
    name = "Exalted Orb"
    cell = draw(money.by_name[name], width=47)
    write_stack(cell, "20", top=top, cap_height=10)
    if dimmed:
        cell = (cell * 0.36 + [20, 3, 3]).astype(np.uint8)
    check_money(money, cell, name)
    assert currency.read_quantity(cell) in (20, None)


def test_dim_exalted_99_with_art_next_to_counter_in_fallback(currency, money):
    name = "Exalted Orb"
    cell = draw(money.by_name[name], width=47)
    write_stack(cell, "99", top=9, cap_height=10, intensity=200)
    cell = (cell * 0.36 + [20, 3, 3]).astype(np.uint8)
    check_money(money, cell, name)
    assert currency.read_quantity(cell) in (99, None)


@pytest.mark.parametrize(("count", "width"), [(20, 45), (70, 46), (70, 49), (999, 49)])
@pytest.mark.parametrize("fallback", [True, False], ids=["fallback", "catalog"])
def test_small_exalted_counter_does_not_gain_or_lose_digits(currency, money, count, width, fallback):
    cell = draw(money.by_name["Exalted Orb"], width=width)
    write_stack(cell, str(count), intensity=220 if count == 999 else 255, top=9, cap_height=10)
    if count == 999:
        cell = (highlight(cell) * 0.36 + [20, 3, 3]).astype(np.uint8)

    if fallback:
        assert currency.read_quantity(cell) in (None, count)
    else:
        item, _, quantity = currency._read_occupied_cell(cell, multicell=False)
        assert item is None or quantity is None or (item.name, quantity) == ("Exalted Orb", count)


@pytest.fixture(scope="module")
def bundled_exalted():
    catalog = LocalCatalog(Path(__file__).resolve().parents[1] / "data" / "cache")
    art, = money_arts([catalog.get("exalted")], official=[])
    return InventoryReader(catalog), art


@pytest.mark.parametrize("count", [1, 10, 100])
def test_dim_exalted_prefix_does_not_hide_a_stack(bundled_exalted, count):
    reader, art = bundled_exalted
    cell = draw(art, width=50)
    write_stack(cell, str(count), intensity=220, top=9, cap_height=10)
    cell = (highlight(cell) * 0.36 + [20, 3, 3]).astype(np.uint8)
    expected = (1,) if count == 1 else (None, count)
    assert reader.read_quantity(cell) in expected
    item, _, quantity = reader._read_occupied_cell(cell, multicell=False)
    assert item is not None and item.name == art.name
    assert quantity in expected


@pytest.mark.parametrize(("count", "top", "height", "intensity"), [(20, 9, 10, 255), (99, 8, 11, 230)])
@pytest.mark.parametrize("fallback", [True, False], ids=["fallback", "catalog"])
def test_dim_exalted_counter_keeps_its_trailing_digit(bundled_exalted, count, top, height, intensity, fallback):
    reader, art = bundled_exalted
    cell = draw(art, width=44, size=44)
    write_stack(cell, str(count), intensity=intensity, top=top, cap_height=height)
    cell = (cell * 0.36 + [20, 3, 3]).astype(np.uint8)

    if fallback:
        assert reader.read_quantity(cell) in (None, count)
    else:
        item, _, quantity = reader._read_occupied_cell(cell, multicell=False)
        assert quantity is None or item is None or (item.name, quantity) == (art.name, count)
        assert reader.read_quantity(cell) == quantity


@pytest.mark.parametrize(("tier", "numeral"), [(11, "XI"), (12, "XII"), (13, "XIII")])
def test_waystone_tier_can_use_visible_strokes_in_the_shaded_edge(money, tier, numeral):
    name = f"Waystone (Tier {tier})"
    art = next((a for a in money.arts if a.name == name and a.path.name.endswith(f"_EndgameMap{tier}.png")), None)
    if art is None:
        pytest.skip("The offline cache lacks the current Waystone art")
    cell = draw(art, width=47)
    write_level(cell, numeral, intensity=195, right=51)
    cell[:, 45:] = (cell[:, 45:] * 0.45 + 9).astype(np.uint8)
    hit = money.read(region(cell))
    if tier == 11:
        assert hit is None or hit.level_pending or hit.art.name == name
    else:
        assert money.is_money_hit(hit) and not hit.level_pending and hit.art.name == name
