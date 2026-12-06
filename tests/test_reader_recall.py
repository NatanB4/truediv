"""Recall regressions rendered from the offline catalog, without captured inventory cells."""

import os
from pathlib import Path

import cv2
import numpy as np
import pytest

from test_catalog_confusions import region, write_level, write_stack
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


def draw(art, *, width=51, gain=1.0, gray=False):
    icon = cv2.resize(_rgba(art.path), (width, width), interpolation=cv2.INTER_AREA)
    color = icon[:, :, :3]
    if gray:
        color = cv2.cvtColor(cv2.cvtColor(color, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
    alpha = icon[:, :, 3:] / 255 * gain
    cell = np.full((52, 52, 3), (29, 1, 1), np.uint8)
    offset = (52 - width) // 2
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


def test_twilight_key_emblem_survives_text_above_its_art(money):
    name = "Twilight Reliquary Key"
    cell = draw(money.by_name[name])
    cell[:13] = (19, 18, 15)
    cv2.putText(cell, "Key info", (0, 10), cv2.FONT_HERSHEY_SIMPLEX, 0.35, (200, 204, 210), 1, cv2.LINE_AA)
    check_money(money, cell, name)


@pytest.mark.parametrize("number", [8, 80, 88])
def test_exalted_stack_with_a_wide_eight(cache, money, number):
    def glyph(x, base):
        cv2.rectangle(cell, (x, 8), (x + 7, 17), (235,) * 3, 1)
        if base == "8":
            cell[13, x:x + 8] = (235,) * 3

    cell = draw(money.by_name["Exalted Orb"])
    for idx, digit in enumerate(str(number)):
        glyph(3 + idx * 10, digit)
    item, _, quantity = InventoryReader(LocalCatalog(cache))._read_occupied_cell(cell, False)
    assert item is not None and item.name == "Exalted Orb"
    if number == 8:
        assert quantity == number
    else:
        assert quantity is None or 1 <= quantity <= number
