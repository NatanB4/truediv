import cv2
import numpy as np

from truediv.cell_cover import FLAT_STD, flat_cell, overlay_only, tinted_cell, tooltip_key

BLUE, RED, EMPTY, KEY = (45, 16, 10), (12, 12, 60), (5, 5, 5), (118, 160, 186)


def _cell(seed: int, contrast: float = 1.0) -> np.ndarray:
    """52x52 cell with a tinted background and textured artwork in the middle."""
    rng = np.random.default_rng(seed)
    art = cv2.GaussianBlur(rng.integers(0, 255, (36, 36, 3), dtype=np.uint8), (5, 5), 0).astype(np.float32)
    cell = np.full((52, 52, 3), BLUE, np.float32)
    cell[8:44, 8:44] = art
    return np.clip(cell * contrast, 0, 255).astype(np.uint8)


def _with_key(background) -> np.ndarray:
    """Cell overlaid with a tooltip's beige key (27x12 px)."""
    cell = np.full((52, 52, 3), background, np.uint8)
    cell[10:22, 14:41] = KEY
    cell[14:18, 18:37:4] = (40, 50, 60)  # dark lettering on the key
    return cell


def test_tinted_background_without_art_is_flat():
    assert flat_cell(np.full((52, 52, 3), BLUE, np.uint8))
    assert flat_cell(np.full((70, 70, 3), RED, np.uint8))  # red background, different resolution


def test_compression_noise_on_a_flat_cell_is_still_flat():
    rng = np.random.default_rng(3)
    noisy = np.full((52, 52, 3), BLUE, np.float32) + rng.normal(0, 2.0, (52, 52, 3))
    assert flat_cell(np.clip(noisy, 0, 255).astype(np.uint8))


def test_cell_with_art_is_not_flat_even_dimmed():
    assert not flat_cell(_cell(1))
    dimmed = _cell(1, contrast=0.5)  # item dimmed by the search filter: less contrast, still artwork
    assert float(dimmed[8:44, 8:44].std()) > FLAT_STD and not flat_cell(dimmed)


def test_art_only_in_the_border_does_not_count():
    """The cell frame (grid dividers, artwork spilling over from a neighbor) is excluded from the measurement."""
    cell = np.full((52, 52, 3), BLUE, np.uint8)
    cell[:3], cell[-3:], cell[:, :3], cell[:, -3:] = 200, 200, 200, 200
    assert flat_cell(cell)


def test_dark_cell_without_the_tinted_background_is_left_to_the_matching():
    """Item nearly obscured by a dark panel (no tinted background). There is little variation, but the artwork is there."""
    rng = np.random.default_rng(5)
    dark = np.clip(np.full((52, 52, 3), (6, 5, 5), np.float32) + rng.normal(0, 3.5, (52, 52, 3)), 0, 255).astype(np.uint8)
    assert not flat_cell(dark) and not flat_cell(np.full((52, 52, 3), EMPTY, np.uint8))


def test_tooltip_key_over_an_empty_cell_is_an_overlay():
    """Tooltip's "CTRL" key on an empty cell: it was read as Preserved Cranium."""
    empty = _with_key(EMPTY)
    assert tooltip_key(empty) and overlay_only(empty)
    cut = np.full((52, 52, 3), EMPTY, np.uint8)
    cut[30:42, :16] = KEY  # only the tip of the key is inside the cell
    assert overlay_only(cut)
    half = _with_key(EMPTY)
    half[:12] = (45, 56, 63)  # tooltip text covers both upper corners, leaving two empty-cell corners
    assert overlay_only(half)
    half[40:, :12] = (45, 56, 63)  # only one empty-cell corner is visible, so the cell cannot be called empty
    assert not overlay_only(half)


def test_key_over_an_occupied_cell_or_no_key_is_not_an_overlay():
    occupied = _with_key(BLUE)  # key over an item: the tinted background shows at the corners
    assert tooltip_key(occupied) and not overlay_only(occupied)
    assert not overlay_only(np.full((52, 52, 3), EMPTY, np.uint8))  # empty cell with nothing over it
    dim = (_cell(2).astype(np.float32) * 0.25).astype(np.uint8)  # item under a dark panel, with no key
    dim[:10], dim[-10:], dim[:, :10], dim[:, -10:] = 3, 3, 3, 3
    assert not tooltip_key(dim) and not overlay_only(dim)


def test_art_that_fills_the_cell_with_a_tan_frame_is_not_an_overlay():
    """Lineage gem (Uhtred's Exodus, Uul-Netol's Embrace): artwork fills the cell and covers the corners, with a
    key-sized beige frame. The corners are artwork (bright or colored) and show no empty-cell background."""
    gem = np.full((52, 52, 3), (32, 20, 28), np.uint8)
    gem[:26, 26:] = (37, 34, 41)
    gem[26:, 26:] = (32, 37, 61)
    gem[20:30, 12:40] = KEY
    assert tooltip_key(gem) and not overlay_only(gem)


def test_occupied_cell_shows_the_tinted_background_in_some_corner():
    """Covered item (split_pieces): the cell must show the occupied-cell background in a corner."""
    assert tinted_cell(_cell(1)) and tinted_cell(np.full((52, 52, 3), RED, np.uint8))
    boxed = _cell(1)
    boxed[:30] = (12, 12, 12)  # the tooltip box covers the upper half; the bottom corners still show the background
    assert tinted_cell(boxed)
    keys = np.full((52, 52, 3), (12, 12, 12), np.uint8)  # empty cell entirely under the box, with keys in the corners
    keys[4:16, 2:24], keys[36:48, 28:50] = KEY, KEY
    assert not tinted_cell(keys) and not tinted_cell(np.full((52, 52, 3), EMPTY, np.uint8))
