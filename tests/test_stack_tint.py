"""Golden artwork glint right after the count does not become a digit (Exalted Orb "20" read as 204)."""
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from truediv.stack_tint import MAX_WARM_TINT, warm_tint
from truediv.vision import InventoryReader

from test_vision import FakeCatalog

# Colors measured in the measurement screenshot: white count (R ~ B); bright glint with R - B ~ 30 and per-pixel
# saturation below digit_max_saturation (passes the white threshold).
WHITE = (232, 232, 232)
GOLD = (198, 222, 230)


def _glyph(digit: str) -> np.ndarray:
    with Image.open(Path(__file__).resolve().parents[1] / "data" / "digits" / f"{digit}.png") as asset:
        return np.array(asset.convert("L")) > 0


def _paint(cell: np.ndarray, digit: str, x: int, y: int, color) -> None:
    mask = _glyph(digit)
    cell[y : y + mask.shape[0], x : x + mask.shape[1]][mask] = color


def _exalted_twenty(third_color) -> np.ndarray:
    cell = np.zeros((52, 52, 3), np.uint8)
    _paint(cell, "2", 7, 5, WHITE)
    _paint(cell, "0", 14, 5, WHITE)
    _paint(cell, "4", 22, 3, third_color)  # bright spot aligned with the count, just after 0
    return cell


def test_gold_glare_after_the_number_is_not_a_digit() -> None:
    reader = InventoryReader(FakeCatalog([]))
    assert reader._read_stack(_exalted_twenty(GOLD), retry=True) == (20, True)


def test_white_third_digit_is_still_read() -> None:
    reader = InventoryReader(FakeCatalog([]))
    assert reader._read_stack(_exalted_twenty(WHITE), retry=True) == (204, True)


@pytest.mark.parametrize("color, gold", [(WHITE, False), (GOLD, True), ((240, 236, 228), False)])
def test_warm_tint_separates_white_from_gold(color, gold) -> None:
    cell = np.zeros((20, 20, 3), np.uint8)
    mask = np.zeros((20, 20), bool)
    mask[4:14, 5:10] = True
    cell[mask] = color
    assert warm_tint(cell, 0, 0, mask) == pytest.approx(color[2] - color[0])
    assert (warm_tint(cell, 0, 0, mask) >= MAX_WARM_TINT) is gold


def test_overlay_text_touching_the_top_border_does_not_swallow_a_digit() -> None:
    # Scroll of Wisdom "40" in the measurement sample: outside text at the top of the cell, touching 0 (read as 4).
    reader = InventoryReader(FakeCatalog([]))
    cell = np.zeros((52, 52, 3), np.uint8)
    _paint(cell, "4", 6, 4, WHITE)
    _paint(cell, "0", 14, 4, WHITE)
    cell[0:3, 3:30] = WHITE  # strip of text extending down from the row above
    cell[2:4, 16:19] = WHITE  # touching the top of 0
    assert reader._read_stack(cell, retry=True) == (40, True)


def test_max_digits_keeps_only_readings_that_fit() -> None:
    reader = InventoryReader(FakeCatalog([]))
    quantity, read = reader._read_stack(_exalted_twenty(WHITE), retry=True, max_digits=2)
    assert quantity < 100


def _ten(after) -> np.ndarray:
    """ White "10" (digits from data/digits) with one `after(cell)` stroke right after 0."""
    cell = np.zeros((52, 52, 3), np.uint8)
    _paint(cell, "1", 7, 5, WHITE)
    _paint(cell, "0", 13, 5, WHITE)
    after(cell)
    return cell


def test_teal_art_after_the_number_is_not_a_digit() -> None:
    # Tul's Catalyst in the measurement sample: blue-green artwork stem after "10" (read as 101).
    reader = InventoryReader(FakeCatalog([]))

    def teal(cell):
        cell[5:14, 22:25] = (230, 215, 180)  # R - B = -50, saturation 50 (passes the white threshold)

    assert reader._read_stack(_ten(teal), retry=True) == (10, True)


def test_hairline_after_the_number_is_not_a_one() -> None:
    # Thin artwork stem in Tul's Catalyst (70 px cell in the measurement sample): width / height 0.13, below that of
    # any "1" (>= 0.167); read as the "1" in "101".
    reader = InventoryReader(FakeCatalog([]))
    cell = np.zeros((70, 70, 3), np.uint8)
    _paint(cell, "1", 9, 6, WHITE)
    _paint(cell, "0", 15, 6, WHITE)
    cell[3:18, 24:26] = WHITE  # 2 x 15 px
    assert reader._read_stack(cell, retry=True) == (10, True)


def test_short_stroke_below_the_line_is_not_a_digit() -> None:
    # Artificer's Orb "1" in the measurement sample: shorter (0.67 times the height of "1") and lower artwork stroke
    # after the "1" (read as 13).
    reader = InventoryReader(FakeCatalog([]))
    cell = np.zeros((52, 52, 3), np.uint8)
    _paint(cell, "1", 7, 5, WHITE)
    cell[7:13, 12:14] = WHITE
    assert reader._read_stack(cell, retry=True) == (1, True)


def _glyph_at(x: int, y: int, pixels: np.ndarray):
    from truediv.stack_glyphs import Glyph

    return Glyph(x, y, pixels.astype(np.uint8), pixels > 0)


def test_tall_unmatched_art_after_the_last_digit_is_dropped() -> None:
    # Exalted Orb "20" (measurement sample): bright artwork sticks after 0 in a glyph much taller than the count and
    # matches no digit. Without it, the read is 20 (previously the full read failed and only "2" remained).
    reader = InventoryReader(FakeCatalog([]))
    two, zero = (np.where(_glyph(d), 232, 0) for d in "20")
    rng = np.random.default_rng(3)
    art = np.where(rng.random((14, 11)) > 0.4, 220, 0)
    glyphs = [_glyph_at(5, 5, two), _glyph_at(12, 5, zero), _glyph_at(20, 3, art)]
    value, score = reader._match_digits(glyphs, 0.71, 0.0, {})
    assert value == 20 and score > 0
    short_art = art[:10]  # same height as the count: could be a misread digit, so reject the full read
    assert reader._match_digits([*glyphs[:2], _glyph_at(20, 5, short_art)], 0.71, 0.0, {}) == (1, 0.0)


def _bold(digit: str, factor: float) -> np.ndarray:
    """Template glyph widened and thickened, like the bold font in another client language."""
    import cv2

    mask = _glyph(digit).astype(np.uint8) * 255
    wide = cv2.resize(mask, (round(mask.shape[1] * factor), mask.shape[0]), interpolation=cv2.INTER_LINEAR)
    return cv2.dilate(wide, np.ones((1, 2), np.uint8)) > 127


def _bold_cell(number: str, factor: float = 1.5) -> np.ndarray:
    cell = np.zeros((52, 52, 3), np.uint8)
    x = 5
    for digit in number:
        mask = _bold(digit, factor)
        cell[5 : 5 + mask.shape[0], x : x + mask.shape[1]][mask] = WHITE
        x += mask.shape[1] + 2
    return cell


@pytest.mark.parametrize("number", ["49", "8", "23", "157"])
def test_wide_font_digits_are_read_after_narrowing_the_glyph(number, monkeypatch):
    """Client in another language (Thai in the measurement sample): bold digits with the same height and more width.
    A wide glyph that fails matching (or matches as a leading zero) is compared again at reduced width. Without retry,
    "49" and "8" came out as 1. "23" and "157" already read and still do."""
    cell = _bold_cell(number)
    assert InventoryReader(FakeCatalog([])).read_quantity(cell) == int(number)
    monkeypatch.setattr(InventoryReader, "_narrowed_match", lambda self, pixels, floor: None)
    before = InventoryReader(FakeCatalog([])).read_quantity(cell)
    assert before == (1 if number in ("49", "8") else int(number))


def test_wide_font_reread_is_skipped_without_a_wide_glyph_in_the_corner(monkeypatch):
    """Without the filter, every recognized cell without a count repeated the full corner read (+9.6 ms per native inventory
    in A/B). Reread only runs if cheap segmentation finds a wide, digit-height component."""
    reader = InventoryReader(FakeCatalog([]))
    calls = []
    read = reader._read_stack
    monkeypatch.setattr(reader, "_read_stack", lambda *a, **kw: (calls.append(kw), read(*a, **kw))[1])
    empty = np.zeros((52, 52, 3), np.uint8)
    thin = empty.copy()
    _paint(thin, "7", 5, 5, WHITE)  # normal-width count already resolved by normal reading
    assert reader._confirmed_quantity(empty, 1, False, 0.0, try_wide=True) == 1
    assert reader._confirmed_quantity(thin, 1, False, 0.0, try_wide=True) == 1
    assert calls == []  # neither reran the read
    assert reader._confirmed_quantity(_bold_cell("49"), 1, False, 0.0, try_wide=True) == 49
    assert len(calls) == 1 and calls[0].get("narrow") is True


def test_single_tentative_wide_read_stays_pending(monkeypatch):
    from itertools import islice

    reader = InventoryReader(FakeCatalog([]))
    wide_matches = reader._wide_matches
    monkeypatch.setattr(reader, "_wide_matches", lambda pixels, floor: islice(wide_matches(pixels, floor), 1))
    assert reader.read_quantity(_bold_cell("8")) is None
