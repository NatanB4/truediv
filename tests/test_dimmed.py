"""Item dimmed by the inventory search filter (truediv/dimmed.py), in synthetic cells.

Synthetic dimming uses the adjustment measured in the measurement sample (dimmed cell vs. the same undimmed currency):
per-channel gain ~0.17/0.22/0.25 (B/G/R) and an added navy-blue background (~20/2.5/3)."""
from types import SimpleNamespace

import cv2
import numpy as np

from truediv.dimmed import brighten, dimmed_stack, is_dimmed, numeral, prefer_dimmed
from truediv.money_reader import SCALE, Art, MoneyReader, cell_region
from truediv.money_twins import OutsideTwins
from truediv.roman import read_level

GAIN = np.array([0.17, 0.22, 0.25], np.float32)
OFFSET = np.array([20.0, 2.5, 3.0], np.float32)


def _dim(img: np.ndarray) -> np.ndarray:
    return np.clip(img.astype(np.float32) * GAIN + OFFSET, 0, 255).astype(np.uint8)


def _numeral_cell(strokes: int) -> np.ndarray:
    """Textured dark artwork with `strokes` white I strokes touching the bottom right."""
    rng = np.random.default_rng(strokes)
    cell = cv2.GaussianBlur(rng.integers(30, 160, (52, 52, 3), dtype=np.uint8), (5, 5), 0)
    for k in range(strokes):
        x1 = 48 - k * 5
        cell[34:45, x1 - 3:x1] = 255
    return cell


def test_only_the_dimmed_cell_is_flagged():
    cell = _numeral_cell(3)
    assert not is_dimmed(cell)
    assert is_dimmed(_dim(cell))


def test_numeral_of_a_dimmed_cell_is_read_after_brightening():
    for strokes in (2, 3):
        dimmed = _dim(_numeral_cell(strokes))
        assert read_level(dimmed) is None  # the bright-cell reader does not read dimmed white
        assert numeral(dimmed, read_level) == strokes


def test_brighten_restores_the_art_contrast():
    cell = _numeral_cell(1)
    back = brighten(_dim(cell)).astype(np.float32)
    for ch in range(3):
        assert np.corrcoef(back[:, :, ch].ravel(), cell[:, :, ch].astype(np.float32).ravel())[0, 1] > 0.98
    assert back.max() >= 250


def _icon():
    """Artwork with large shapes, like icons (fine noise disappears in 24x24 screening after dimming)."""
    rng = np.random.default_rng(7)
    rgb = cv2.GaussianBlur(rng.integers(0, 255, (47, 47, 3), dtype=np.uint8).astype(np.float32), (0, 0), 3)
    rgb = cv2.normalize(rgb, None, 0, 255, cv2.NORM_MINMAX) * np.array([1.0, 0.6, 0.3], np.float32)  # blue orb
    return np.dstack([rgb.astype(np.uint8), np.full((47, 47), 255, np.uint8)])


def _grid(icon, row, col, strokes, dimmed):
    grid = np.full((262, 630, 3), (45, 16, 10), np.uint8)
    size = round(47 * SCALE)
    cw, ch = 630 / 12, 262 / 5
    y0, x0 = round(row * ch + (ch - size) / 2), round(col * cw + (cw - size) / 2)
    grid[y0:y0 + size, x0:x0 + size] = cv2.resize(icon[:, :, :3], (size, size), interpolation=cv2.INTER_AREA)
    cy, cx = round(row * ch), round(col * cw)
    for k in range(strokes):
        x1 = cx + 48 - k * 5
        grid[cy + 34:cy + 45, x1 - 3:x1] = 255
    if dimmed:
        y1, x1 = round((row + 1) * ch), round((col + 1) * cw)
        grid[cy:y1, cx:x1] = _dim(grid[cy:y1, cx:x1])
    return grid


def test_money_reader_sees_the_numeral_of_a_dimmed_cell(tmp_path):
    icon = tmp_path / "orb.png"
    cv2.imwrite(str(icon), _icon())
    rng = np.random.default_rng(3)
    other = tmp_path / "ring.png"
    cv2.imwrite(str(other), np.dstack([rng.integers(0, 255, (47, 47, 3), dtype=np.uint8),
                                       np.full((47, 47), 255, np.uint8)]))
    reader = MoneyReader([Art("Orb of Testing", True, "Currency", icon),
                          Art("Perfect Orb of Testing", True, "Currency", icon),
                          Art("Ring", False, "Ring", other)])
    lit = reader.read(cell_region(_grid(_icon(), 2, 5, 3, dimmed=False), 2, 5))
    assert lit.art.name == "Perfect Orb of Testing"
    hit = reader.read(cell_region(_grid(_icon(), 2, 5, 3, dimmed=True), 2, 5))
    assert reader.is_money_hit(hit) and hit.art.name == "Perfect Orb of Testing"  # previously: the lowest member


def _item(name):
    return SimpleNamespace(id=name, name=name)


def test_prefer_dimmed_keeps_the_normal_reading_unless_the_family_agrees():
    base, greater, perfect, other = (_item(n) for n in ("Orb", "Greater Orb", "Perfect Orb", "Rune"))
    families = {i.id: {1: base, 2: greater, 3: perfect} for i in (base, greater, perfect)}
    # no normal read: use the second, with the member selected by the Roman numeral
    assert prefer_dimmed((None, 0.5), (base, 0.9), families, lambda family: family.get(3)) == (perfect, 0.9)
    # both in the family: the bright cell's Roman numeral selects the member
    assert prefer_dimmed((base, 0.8), (base, 0.9), families, lambda family: family.get(2)) == (greater, 0.8)
    # disagreement across families: use the higher score (Whetstone x Vaal Infuser in the measurement sample)
    assert prefer_dimmed((base, 0.9), (other, 0.8), families, lambda family: family.get(3)) == (base, 0.9)
    assert prefer_dimmed((other, 0.8), (base, 0.9), families, lambda family: family.get(3)) == (perfect, 0.9)
    # item with no family: keep the normal read
    assert prefer_dimmed((other, 0.8), (other, 0.9), families, lambda family: family.get(3)) == (other, 0.8)
    # tier outside the catalog family: no item (the monetary item reader decides)
    two = {i.id: {1: base, 3: perfect} for i in (base, perfect)}
    assert prefer_dimmed((None, 0.0), (base, 0.9), two, lambda family: family.get(2)) == (None, 0.0)


def test_dimmed_stack_reads_the_three_versions_and_caps_the_neutral_one():
    cell = _dim(_numeral_cell(1))
    calls = []

    def read(img, max_digits=None):
        calls.append((img, max_digits))
        return 1, False, 0.0

    assert dimmed_stack(cell, read, lambda *_: False) == 1
    assert np.array_equal(calls[0][0], cell)
    assert np.array_equal(calls[1][0], brighten(cell)) and np.array_equal(calls[2][0], brighten(cell, neutral=True))
    assert [m for _, m in calls] == [None, None, 2]  # the neutral view reads at most 2 digits ("30" read as 311)


def test_dimmed_stack_requires_agreement_or_a_validated_strong_read():
    cell = _dim(_numeral_cell(1))

    def read(normal, colour, neutral, *, validated=False):
        it = iter((normal, colour, neutral))
        return dimmed_stack(cell, lambda *_: next(it), lambda *_: validated)

    # Three plausible but different quantities cannot corroborate one another.
    assert read((44, True, 0.78), (911, True, 0.95), (49, True, 0.88), validated=True) is None
    # Armourer's Scrap in the measurement sample: the stem of "1" thickens at the dark cell's low cutoff and becomes 4
    assert read((4, True, 0.745), (1, True, 0.78), (1, True, 0.782)) == 1
    assert read((40, True, 0.95), (4, True, 0.80), (1, False, 0.0), validated=True) is None
    assert read((1, False, 0.0), (30, True, 0.94), (311, False, 0.0), validated=True) == 30
    assert read((1, False, 0.0), (30, True, 0.94), (311, False, 0.0)) is None
    assert read((1, False, 0.0), (30, True, 0.82), (311, False, 0.0), validated=True) is None
    assert read((7, False, 0.610), (1, False, 0.0), (1, False, 0.0)) is None
    # A single brightened version with "1" may have preserved only the digit's stem.
    assert read((4, False, 0.62), (1, False, 0.0), (1, True, 0.70)) is None
    assert read((4, False, 0.62), (1, True, 0.71), (1, True, 0.70)) == 1


def test_outside_twin_is_confirmed_on_the_brightened_dimmed_cell(tmp_path):
    """Out-of-catalog essence (green) with its catalog twin (blue-green). The blue dimming background pulls
    the raw cell toward the catalog entry (measurement sample: Haste read as Sorcery)."""
    rng = np.random.default_rng(1)
    texture = cv2.GaussianBlur(rng.random((47, 47)).astype(np.float32), (7, 7), 0)
    texture = (texture - texture.min()) / np.ptp(texture)
    arts = []
    for name, bgr, item_id in (("Inside Essence", (150, 140, 40), "inside"), ("Outside Essence", (40, 200, 40), "exchange:x")):
        path = tmp_path / f"{item_id.replace(':', '_')}.png"
        cv2.imwrite(str(path), np.dstack([(texture[:, :, None] * np.array(bgr, np.float32)).astype(np.uint8),
                                          np.full((47, 47), 255, np.uint8)]))
        arts.append(Art(name, True, "Essence", path, item_id))
    ring = tmp_path / "ring.png"
    cv2.imwrite(str(ring), np.dstack([rng.integers(0, 255, (47, 47, 3), dtype=np.uint8), np.full((47, 47), 255, np.uint8)]))
    twins = OutsideTwins(MoneyReader(arts + [Art("Ring", False, "Ring", ring)]))
    grid = np.full((262, 630, 3), (45, 16, 10), np.uint8)
    size, cw, ch = round(47 * SCALE), 630 / 12, 262 / 5
    y0, x0 = round(4 * ch + (ch - size) / 2), round(4 * cw + (cw - size) / 2)
    icon = cv2.imread(str(arts[1].path))
    grid[y0:y0 + size, x0:x0 + size] = cv2.resize(icon, (size, size), interpolation=cv2.INTER_AREA)
    cy, cx, y1, x1 = round(4 * ch), round(4 * cw), round(5 * ch), round(5 * cw)
    lighter = np.array([0.21, 0.36, 0.36], np.float32), np.array([29.0, 4.0, 4.0], np.float32)  # lighter dimming
    grid[cy:y1, cx:x1] = np.clip(grid[cy:y1, cx:x1] * lighter[0] + lighter[1], 0, 255).astype(np.uint8)
    hit = twins.confirm(cell_region(grid, 4, 4), "Inside Essence")
    assert hit is not None and hit.art.name == "Outside Essence"  # previously: None (the catalog item stayed selected)


class _NoCatalog:
    def items(self):
        return []


def _stub_reader(first, second, probe):
    """InventoryReader with no catalog and fixed first read, bright-cell read, and match probe."""
    from truediv.vision import InventoryReader

    reader = InventoryReader(_NoCatalog())
    calls = []

    def lit(cell, multicell):
        calls.append("lit")
        return first if len(calls) == 1 else second

    reader._read_lit_cell = lit
    reader._match_ranked = lambda cell, **kw: (calls.append("probe"), probe)[1]
    reader.read_quantity = lambda cell, **_: 7
    return reader, calls


def _dimmed_art():
    """Dimmed cell with high-contrast artwork (stripes), like a real icon."""
    cell = np.zeros((52, 52, 3), np.uint8)
    cell[:, ::6] = (200, 160, 120)
    cell[:, 1::6] = (200, 160, 120)
    out = _dim(cell)
    assert is_dimmed(out)
    return out


def test_confident_normal_reading_of_a_dimmed_cell_is_not_read_again():
    """Keep a confident identity without re-reading the icon. Its count still needs corroboration."""
    vaal, other = _item("Vaal Orb"), _item("Chaos Orb")
    reader, calls = _stub_reader((vaal, 0.93, 20), (other, 0.99, 1), (other, 0.99, []))
    reader.read_quantity = lambda cell, **_: 20
    assert reader._read_occupied_cell(_dimmed_art(), False) == (vaal, 0.93, 20)
    assert calls == ["lit"]


def test_weak_normal_reading_of_a_dimmed_cell_gives_way_to_a_better_bright_reading():
    """Low score (Whetstone read as Vaal Infuser at 0.861): the bright cell reads a different item with a higher score."""
    infuser, whetstone = _item("Vaal Blacksmith's Infuser"), _item("Blacksmith's Whetstone")
    reader, calls = _stub_reader((infuser, 0.861, 1), (whetstone, 0.933, 1), (whetstone, 0.933, []))
    assert reader._read_occupied_cell(_dimmed_art(), False) == (whetstone, 0.933, 7)
    # bright cell confirms the weak read: keep the first without a full read
    reader, calls = _stub_reader((infuser, 0.84, 3), (infuser, 0.95, 1), (infuser, 0.95, []))
    reader.read_quantity = lambda cell, **_: 3
    assert reader._read_occupied_cell(_dimmed_art(), False) == (infuser, 0.84, 3)
    assert calls == ["lit", "probe"]


def test_stacked_bright_reading_below_the_unstacked_minimum_is_kept():
    """Dimmed Scroll of Wisdom, stack 26 (measurement sample): the bright cell reads 0.825, below 0.83, but with a two-digit
    stack. With no two-digit stack, the weak read is still rejected (the 0.77 false positive came from a "1")."""
    scroll = _item("Scroll of Wisdom")
    reader, _ = _stub_reader((None, 0.70, 1), (scroll, 0.825, 26), (scroll, 0.825, []))
    assert reader._read_occupied_cell(_dimmed_art(), False) == (scroll, 0.825, 7)
    reader, _ = _stub_reader((None, 0.70, 1), (scroll, 0.80, 1), (scroll, 0.80, []))
    assert reader._read_occupied_cell(_dimmed_art(), False)[0] is None


def test_dimmed_unique_piece_is_judged_on_the_brightened_view_when_the_dark_one_fails():
    """Dimmed 2x3 Temporalis (measurement sample): the second evidence (ensemble) rejects the dark artwork.
    The bright view is computed only in that case and decides the result."""
    from types import SimpleNamespace

    from truediv.pixel_cache import PixelLRU
    from truediv.segmenter import Footprint
    from truediv.unique_art import UniqueArt
    from truediv.unique_ensemble import FUSED_MIN

    grid = np.full((262, 630, 3), (45, 16, 10), np.uint8)
    crop = grid[0:157, 0:105].copy()
    crop[:, ::6] = (200, 160, 120)
    grid[0:157, 0:105] = _dim(crop)
    embedded = []
    ensemble = SimpleNamespace(  # high score only for a bright crop
        fused=lambda sims, img, size: 1.0 if img.max() > 120 else FUSED_MIN - 1,
        similarities=lambda feats: feats)
    fake = SimpleNamespace(ensemble=ensemble, shortlists=lambda g, fs: None, _crop=UniqueArt._crop, _filled={},
                           _fused_cache=PixelLRU(8), _ens=lambda f: np.zeros(3),
                           embedder=SimpleNamespace(embed=lambda imgs: (embedded.append(1), np.zeros((1, 3)))[1]))
    assert UniqueArt.fused(fake, grid, Footprint(0, 0, 2, 3)) == 1.0
    assert embedded == [1]
    lit = np.full((262, 630, 3), 200, np.uint8)
    lit[:, ::3] = 250
    assert UniqueArt.fused(fake, lit, Footprint(0, 0, 2, 3)) == 1.0 and embedded == [1]  # accepted in the normal view: no extra CNN


def test_dimmed_piece_below_the_unique_minimum_is_rescored_on_the_bright_region():
    """Dimmed 2x3 Temporalis/Hyrri's Ire (in a development sample): NCC 0.65 on dark artwork, and the same candidates
    in the bright region. A piece already passing NCC is not recomputed."""
    from types import SimpleNamespace

    from truediv.segmenter import Footprint
    from truediv.unique_art import UniqueArt

    grid = np.full((262, 630, 3), (45, 16, 10), np.uint8)
    crop = grid[0:157, 0:105].copy()
    crop[:, ::6] = (200, 160, 120)
    grid[0:157, 0:105] = _dim(crop)
    matcher = SimpleNamespace(cal=SimpleNamespace(pad=4), region=lambda g, f: g,
                              ncc=lambda region, k: 0.9 if region[0:157, 0:105].max() > 120 else 0.6)
    fake = SimpleNamespace(matcher=matcher, _crop=UniqueArt._crop)
    f = Footprint(0, 0, 2, 3)
    assert UniqueArt._dimmed_scores(fake, grid, f, [(0.65, 7), (0.6, 3)]) == [(0.9, 7), (0.9, 3)]
    assert UniqueArt._dimmed_scores(fake, grid, f, [(0.99, 7)]) == [(0.99, 7)]  # already passes unique NCC: keep it


def test_grey_matcher_finds_the_colourless_item_the_colour_ncc_misses(tmp_path):
    """In the measurement sample, The Adorned and Ryslatha's Coil are rendered in gray. Color NCC against the colored icon
    drops. GreyMatcher (gray icon) finds the correct artwork among items of that size with coarse screening and fine NCC."""
    import cv2

    from truediv.unique_match import ArtMatcher, GreyMatcher, Region

    rng = np.random.default_rng(3)
    files = []
    for k in range(6):
        shade = cv2.GaussianBlur(rng.random((47, 47)).astype(np.float32), (9, 9), 0)
        shade = (shade - shade.min()) / np.ptp(shade)
        tint = cv2.GaussianBlur(rng.random((47, 47, 3)).astype(np.float32), (9, 9), 0)
        tint = (tint - tint.min()) / np.ptp(tint)  # color varying independently of light: disappears from the gray item
        rgba = np.dstack([255 * (0.4 * shade[:, :, None] + 0.6 * tint), np.full((47, 47), 255)]).astype(np.uint8)
        files.append(tmp_path / f"{k}.png")
        cv2.imwrite(str(files[-1]), rgba)
    matcher = ArtMatcher(files, np.ones((6, 2), int))
    grey = GreyMatcher(matcher)
    drawn = cv2.cvtColor(matcher._template(4)[0], cv2.COLOR_BGR2GRAY)  # how the game draws it: light only
    pixels = cv2.copyMakeBorder(cv2.cvtColor(drawn, cv2.COLOR_GRAY2BGR), 2, 2, 2, 2, cv2.BORDER_CONSTANT, value=(12, 12, 12))
    region = Region(pixels, np.zeros(pixels.shape[:2], bool))
    assert 4 in grey.shortlist(region, np.arange(6), 2)
    assert grey.ncc(region, 4) > 0.99 > 0.9 > matcher.ncc(Region(pixels, region.blocked), 4)
    assert max(grey.ncc(region, k) for k in range(6) if k != 4) < 0.6


def test_dark_piece_under_a_tooltip_is_measured_outside_the_tooltip():
    """In the measurement sample, Atziri's Disdain is dark and gray over the red unmet-requirement background, with
    the ALT/SHIFT box over it. `is_dimmed` rejects it (bright box pixels and red background). `is_dark` and
    `grey_art` measure only the visible part."""
    from truediv.dimmed import grey_art, is_dark, is_dimmed

    rng = np.random.default_rng(5)
    cell = np.zeros((104, 104, 3), np.uint8)
    cell[:] = (24, 25, 51)  # dark red background
    art = rng.integers(60, 120, (80, 80)).astype(np.uint8)
    cell[12:92, 12:92] = art[:, :, None]  # gray artwork
    covered = np.zeros((104, 104), bool)
    covered[40:60, :] = True
    boxed = cell.copy()
    boxed[40:60, :] = (150, 200, 220)  # bright tooltip box
    assert not is_dimmed(boxed)  # the bright box pixels hide the dark piece
    visible = boxed.copy()
    visible[covered] = np.median(boxed[~covered], axis=0)
    assert is_dark(visible)
    assert grey_art(boxed, ~covered)
    coloured = boxed.copy()
    coloured[12:92, 12:92] = (art[:, :, None] * np.array([0.2, 0.6, 1.0])).astype(np.uint8)
    assert not grey_art(coloured, ~covered)  # colored artwork: this is a different item from the colorless one
