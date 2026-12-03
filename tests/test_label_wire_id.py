"""F11: o recorte de único e de monetário extra rotulado é enviado, com o id no formato que o servidor aceita."""

import json

import cv2
import numpy as np
import pytest

from truediv import label_bridge, label_format
from truediv.label_bridge import sample, wire_id
from truediv.label_intake import LabelIntake

# Como as chaves saem do leitor e como o servidor conhece o item (id do feed e nome).
ITEMS = {"divine": ("exchange:divine", "Divine Orb"), "unique:Lioneye's Glare": ("unique:4711", "Lioneye's Glare"),
         "unique:Atziri's Step": ("unique:atziris-step-slink-boots", "Atziri's Step"),
         "tablet:Breach Precursor Tablet": ("tablet:99", "Breach Precursor Tablet"),
         "waystone:Waystone (Tier 15)": ("waystone:w15", "Waystone (Tier 15)"),
         "monetary:Uncut Skill Gem (Level 19)": ("monetary:x", "Uncut Skill Gem (Level 19)")}


@pytest.fixture
def crop(tmp_path):
    path = tmp_path / "1_2_3.png"
    cv2.imwrite(str(path), np.random.default_rng(1).integers(0, 255, (53, 53, 3), np.uint8))
    return path


@pytest.mark.parametrize("key", ITEMS)
def test_every_kind_of_labelled_item_fits_the_contract_and_the_server_knows_it(tmp_path, crop, key):
    found = sample(crop, key, 1, "2026-11-28T10:00:00+00:00", 262)
    assert found is not None and label_format.SLUG.match(found.item_id)  # antes: None, sem aviso nenhum
    (tmp_path / "catalog.json").write_text(
        json.dumps({"items": {item: {"name": name} for item, name in ITEMS.values()}}), encoding="utf-8")
    intake = LabelIntake(tmp_path, "sal")
    assert found.item_id in intake._known_slugs()
    intake.store.connection.close()


def test_currency_goes_as_before(crop):
    assert wire_id("divine") == "divine" and wire_id("faded-crisis-fragment") == "faded-crisis-fragment"
    assert sample(crop, "divine", 3, "2026-11-28T10:00:00+00:00", 262).quantity == 3


def test_different_items_do_not_collide(crop):
    ids = {sample(crop, key, 1, "2026-11-28T10:00:00+00:00", 262).label_id for key in ITEMS}
    assert len(ids) == len(ITEMS)


@pytest.mark.parametrize("key", ["", "unique:", "unique:???", "   "])
def test_key_without_a_usable_name_is_still_not_sent(crop, key):
    assert sample(crop, key, 1, "2026-11-28T10:00:00+00:00", 262) is None


def test_crop_that_does_not_open_is_not_sent(tmp_path):
    assert label_bridge.sample(tmp_path / "nao-existe.png", "divine", 1, "2026-11-28T10:00:00+00:00", 262) is None
