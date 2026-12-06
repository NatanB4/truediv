from unittest.mock import patch

import numpy as np
import pytest
from test_catalog_confusions import arts as arts
from test_catalog_confusions import cache as cache
from test_catalog_confusions import render, write_stack

from truediv.catalog import LocalCatalog
from truediv.contracts import GridRect
from truediv.stack_counter import corroborate_counter
from truediv.vision import InventoryReader


def test_crowded_counter_cannot_keep_the_original_without_evidence():
    cell = np.full((52, 52, 3), 200, dtype=np.uint8)
    observations = iter(((14, False, 0.76), (14, False, 0.77)))
    assert corroborate_counter(cell, 14, lambda _: next(observations), crowded=True) is None


def test_single_isolated_stack_below_strong_agreement_stays_pending():
    cell = np.full((52, 52, 3), 200, dtype=np.uint8)
    observations = iter(((40, True, 0.81), (1, False, 0.0)))
    assert corroborate_counter(cell, None, lambda _: next(observations)) is None


@pytest.mark.parametrize("crowded", [False, True])
@pytest.mark.parametrize(("original", "other", "expected"), [
    (99, (99, False, 0.80), None),
    (99, (14, True, 0.72), 14),
    (14, (99, False, 0.80), 14),
    (None, (99, False, 0.80), 14),
])
def test_replacing_an_original_count_requires_two_isolated_votes(original, other, expected, crowded):
    cell = np.full((52, 52, 3), 200, dtype=np.uint8)
    observations = iter(((14, True, 0.86), other))
    assert corroborate_counter(cell, original, lambda _: next(observations), crowded=crowded) == expected


@pytest.mark.parametrize("dimmed", [False, True])
def test_confident_divine_counter_only_uses_one_ocr_call(cache, arts, dimmed):
    cell = render(arts["Divine Orb"])
    write_stack(cell, "20", intensity=220, top=5, cap_height=9)
    if dimmed:
        cell = (cell * .36 + np.array([20, 3, 3])).astype(np.uint8)
    frame = np.zeros((262, 630, 3), np.uint8)
    frame[:52, :52] = cell
    reader = InventoryReader(LocalCatalog(cache))
    with patch.object(reader, "_read_stack", wraps=reader._read_stack) as ocr:
        (item,) = reader.read_positions(frame, GridRect(0, 0, 630, 262), [(0, 0)]).items
    assert item.item_id == "divine" and item.quantity == 20
    assert ocr.call_count == 1
