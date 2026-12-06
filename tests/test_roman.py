"""Roman numeral in the corner (truediv/roman.py) in synthetic cells."""
import numpy as np

from truediv.roman import read_level

H = W = 52
TOP, BOTTOM = 34, 45  # numeral rows (~0.2 of the cell, flush bottom right)


def _cell(strokes: int) -> np.ndarray:
    """Dark-blue background with `strokes` white I strokes (3 px, 2 px spacing) flush right."""
    cell = np.zeros((H, W, 3), np.uint8)
    cell[:] = (60, 20, 10)
    right = 48
    for k in range(strokes):
        x1 = right - k * 5
        cell[TOP:BOTTOM, x1 - 3:x1] = 255
    return cell


def _with_bright_art(cell: np.ndarray, strokes: int) -> np.ndarray:
    """Bright patch of artwork (Uncut gem in a bright screenshot) extending down to the top of the left I:
    a white component taller than the numeral, attached to it."""
    cell = cell.copy()
    left = 48 - (strokes - 1) * 5 - 3
    cell[27:TOP, left - 6:left + 1] = 250  # bright neutral block immediately above, touching the glyph's top
    cell[27:30, 20:left] = 250
    return cell


def test_reads_plain_numerals():
    assert read_level(_cell(2)) == 2
    assert read_level(_cell(3)) == 3


def test_strict_read_withholds_a_valid_numeral_when_the_masks_disagree():
    cell = np.roll(_cell(1), -8, axis=1)
    # A pale highlight joins the ink and looks like the left side of a V.
    cell[TOP:BOTTOM - 2, 34:37] = 180
    assert read_level(cell) == 5
    assert read_level(cell, strict=True) is None


def test_bright_art_touching_the_numeral_does_not_change_the_level():
    # previously: artwork plus glyph formed the tallest component, so real glyphs failed the height filter
    # (no read) or the attached glyph became V/X (wrong level)
    assert read_level(_with_bright_art(_cell(3), 3)) == 3
    assert read_level(_with_bright_art(_cell(2), 2)) == 2


def test_dim_cell_has_no_reading():
    cell = _cell(3)
    cell[cell == 255] = 120
    assert read_level(cell) is None


def _glued_viii() -> np.ndarray:
    """VIII with the right arm of V touching the first I (measurement sample: read as XII)."""
    cell = np.zeros((H, W, 3), np.uint8)
    cell[:] = (60, 20, 10)
    for k in range(3):  # three I strokes, 3 px wide with 2 px spacing, flush right
        x1 = 48 - k * 5
        cell[TOP:BOTTOM, x1 - 3:x1] = 255
    left = 48 - 2 * 5 - 3  # first I's left edge
    for y in range(TOP, BOTTOM):  # 11 px wide V joining at the bottom, with its right arm touching I
        t = (y - TOP) / (BOTTOM - TOP - 1)
        a = round(left - 11 + 4.5 * t)
        b = round(left - 1 - 4.5 * t)
        cell[y, a:a + 2] = 255
        cell[y, b:b + 2] = 255
    return cell


def test_i_glued_to_a_v_is_split_off():
    assert read_level(_glued_viii()) == 8


def _xv_with_loose_foot() -> np.ndarray:
    """XV with the X's bottom-left tip detached (one pixel away from X), as in the downscaled grid
    (measurement sample: read as V)."""
    cell = np.zeros((H, W, 3), np.uint8)
    cell[:] = (60, 20, 10)
    for y in range(TOP, BOTTOM):  # V on the right: two arms joining at the bottom
        t = (y - TOP) / (BOTTOM - TOP - 1)
        cell[y, round(38 + 4 * t):round(38 + 4 * t) + 2] = 255
        cell[y, round(48 - 4 * t):round(48 - 4 * t) + 2] = 255
    for y in range(TOP, BOTTOM - 2):  # X on the left, without the bottom two rows of the arm extending down-left
        t = (y - TOP) / (BOTTOM - TOP - 1)
        cell[y, round(28 + 7 * t):round(28 + 7 * t) + 2] = 255
    for y in range(TOP, BOTTOM):
        t = (y - TOP) / (BOTTOM - TOP - 1)
        cell[y, round(35 - 7 * t):round(35 - 7 * t) + 2] = 255
    cell[BOTTOM - 1, 36] = 255  # detached tip of the arm extending down-right
    cell[BOTTOM - 2, 36] = 0
    cell[BOTTOM - 3, 35:37] = 0
    return cell


def test_loose_foot_of_an_x_still_makes_an_x():
    assert read_level(_xv_with_loose_foot()) == 15


def test_dimmed_cell_is_read_with_the_relative_cut_when_asked():
    cell = _cell(3)
    cell[cell == 255] = 120
    assert read_level(cell) is None
    assert read_level(cell, dimmed=True) == 3


def test_numeral_with_a_five_pixel_gap_is_read_whole():
    """XVIII whose V lost its right edge in the downscaled grid: 5 px to the first I (development sample: read as III)."""
    cell = np.zeros((H, W, 3), np.uint8)
    cell[:] = (60, 20, 10)
    for k in range(3):  # III flush right
        x1 = 48 - k * 5
        cell[TOP:BOTTOM, x1 - 2:x1] = 255
    first_i = 48 - 2 * 5 - 2
    v_right = first_i - 5  # 5 px gap
    for y in range(TOP, BOTTOM):
        t = (y - TOP) / (BOTTOM - TOP - 1)
        cell[y, round(v_right - 7 + 3 * t):round(v_right - 7 + 3 * t) + 2] = 255
        cell[y, round(v_right - 2 - 3 * t):round(v_right - 2 - 3 * t) + 2] = 255
    assert read_level(cell) == 8


def test_4k_cell_is_read_at_the_measured_scale():
    """4K cell (~105 px): III at double size (6 px strokes and gaps). GAP_MAX is in px, and the gap split the numeral
    (just the right I, level 1; among labeled 4K Greater/Perfect items, 0 of 111 correct)."""
    big = np.zeros((104, 104, 3), np.uint8)
    big[:] = (60, 20, 10)
    for k in range(3):
        x1 = 96 - k * 12
        big[68:90, x1 - 6:x1] = 255
    assert read_level(big) == 3
