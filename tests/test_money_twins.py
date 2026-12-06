"""Twin outside the currency catalog (truediv/money_twins.py)."""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from truediv.money_catalog import OfficialMoneyCatalog
from truediv.money_reader import SCALE, Art, MoneyReader, cell_region
from truediv.money_twins import OutsideTwins
from truediv.pixel_cache import PixelLRU

PURPLE, RED = (230, 60, 170), (40, 40, 235)  # BGR


def _texture(seed):
    rng = np.random.default_rng(seed)
    return cv2.GaussianBlur(rng.random((47, 47)).astype(np.float32), (7, 7), 0)


def _icon(texture, bgr):
    """Same silhouette/lighting (texture) with another color: Omen of Dextral Annulment vs. Omen of Corruption."""
    t = (texture - texture.min()) / (np.ptp(texture) + 1e-6)
    rgb = np.clip(t[:, :, None] * np.array(bgr, np.float32), 0, 255).astype(np.uint8)
    return np.dstack([rgb, np.full((47, 47), 255, np.uint8)])


def _grid_with(icon, row, col):
    grid = np.full((262, 630, 3), (45, 16, 10), np.uint8)
    size = round(47 * SCALE)
    t = cv2.resize(icon, (size, size), interpolation=cv2.INTER_AREA)
    alpha = t[:, :, 3:4] / 255.0
    cw, ch = 630 / 12, 262 / 5
    y0, x0 = round(row * ch + (ch - size) / 2), round(col * cw + (cw - size) / 2)
    cell = grid[y0:y0 + size, x0:x0 + size]
    cell[:] = np.rint(t[:, :, :3] * alpha + cell * (1 - alpha))
    return grid


def _setup(tmp_path):
    shape, other = _texture(1), _texture(2)
    icons = {"Inside Omen": _icon(shape, PURPLE), "Outside Omen": _icon(shape, RED),
             "Outside Stranger": _icon(other, PURPLE)}
    arts = []
    for i, (name, icon) in enumerate(icons.items()):
        path = tmp_path / f"{i}.png"
        cv2.imwrite(str(path), icon)
        item_id = "inside-omen" if name == "Inside Omen" else f"exchange:{i}"  # ID without ':' = app catalog
        arts.append(Art(name, True, "Ritual", path, item_id))
    ring = tmp_path / "ring.png"
    cv2.imwrite(str(ring), _icon(_texture(3), (200, 200, 200)))
    arts.append(Art("Some Ring", False, "Ring", ring))
    return OutsideTwins(MoneyReader(arts)), icons


def test_only_same_silhouette_items_outside_the_catalog_are_twins(tmp_path):
    twins, _ = _setup(tmp_path)
    assert twins.outside == {"Inside Omen": ["Outside Omen"]}


def test_outside_twin_replaces_the_catalog_reading_only_when_it_wins(tmp_path):
    twins, icons = _setup(tmp_path)
    red = cell_region(_grid_with(icons["Outside Omen"], 4, 4), 4, 4)
    hit = twins.confirm(red, "Inside Omen")
    assert hit is not None and hit.art.name == "Outside Omen" and twins.reader.is_money_hit(hit)
    purple = cell_region(_grid_with(icons["Inside Omen"], 4, 4), 4, 4)
    assert twins.confirm(purple, "Inside Omen") is None  # without confirmation, keep the catalog read


def test_item_that_is_not_a_twin_never_replaces_the_catalog_reading(tmp_path):
    # removing block 3 handed the cell to MoneyReader, which chose any artwork (even an exact match,
    # as here); only a twin of the catalog read can replace it
    twins, icons = _setup(tmp_path)
    stranger = cell_region(_grid_with(icons["Outside Stranger"], 1, 1), 1, 1)
    assert twins.reader.read(stranger).art.name == "Outside Stranger"
    assert twins.confirm(stranger, "Inside Omen") is None


@pytest.fixture(scope="module")
def official_runes():
    cache = Path(__file__).resolve().parents[1] / "seed/data/cache"
    return {art.name: art for art in OfficialMoneyCatalog(cache).arts() if art.kind == "Runes"}


@pytest.mark.parametrize(("catalog_name", "outside_name"), [
    ("Greater Mind Rune", "Resolve Rune"),
    ("Greater Body Rune", "Lesser Body Rune"),
    ("Stone Rune", "Greater Stone Rune"),
])
def test_official_rune_outline_allows_fine_comparison(official_runes, catalog_name, outside_name):
    arts = [official_runes[catalog_name], official_runes[outside_name]]
    twins = OutsideTwins(MoneyReader(arts), {catalog_name})
    own, rival = [cv2.imread(str(art.path), cv2.IMREAD_UNCHANGED) for art in arts]
    region = cell_region(_grid_with(rival, 2, 3), 2, 3)
    hit = twins.confirm(region, catalog_name)
    assert hit is not None and hit.art.name == outside_name and twins.reader.is_money_hit(hit)
    assert twins.confirm(cell_region(_grid_with(own, 2, 3), 2, 3), catalog_name) is None


def test_outline_does_not_add_a_candidate_from_another_category(official_runes):
    own, rival = (official_runes[name] for name in ("Greater Mind Rune", "Resolve Rune"))
    twins = OutsideTwins(MoneyReader([own, replace(rival, kind="Currency")]), {own.name})
    assert rival.name not in twins.outside.get(own.name, ())


@pytest.mark.parametrize(("catalog_name", "outside_name"), [
    ("Perfect Ward Rune", "Lesser Ward Rune"),  # alpha 0.699, below 0.80 even within the same family
    ("Greater Mind Rune", "Lesser Glacial Rune"),  # alpha 0.908, but grayscale 0.640 between families
])
def test_rune_outline_excludes_insufficiently_similar_pairs(official_runes, catalog_name, outside_name):
    arts = [official_runes[catalog_name], official_runes[outside_name]]
    twins = OutsideTwins(MoneyReader(arts), {catalog_name})
    assert outside_name not in twins.outside.get(catalog_name, ())


def test_confirm_many_uses_only_catalog_reads_and_caches_by_pixels(tmp_path):
    from truediv.contracts import DetectedItem

    twins, icons = _setup(tmp_path)
    grid = _grid_with(icons["Outside Omen"], 2, 3)
    items = [DetectedItem(2, 3, None, "Inside Omen", None, 0.93, None, None, None),
             DetectedItem(0, 0, None, None, 1, 0.0, None, None, None)]
    cache = PixelLRU(16)
    first = twins.confirm_many(grid, items, cache)
    assert list(first) == [(2, 3)] and first[(2, 3)].art.name == "Outside Omen"
    twins.confirm = None  # second capture with the same pixels: from cache, no recomputation
    assert twins.confirm_many(grid, items, cache)[(2, 3)].art.name == "Outside Omen"


@pytest.mark.parametrize(("original", "candidate"), [
    ("Omen of Sinistral Annulment", "Omen of Dextral Alchemy"),
    ("Preserved Rib", "Gnawed Rib"),
])
def test_ncc_fallback_with_a_guarded_identity_only_suggests_a_name(tmp_path, original, candidate):
    own = Art(original, True, "Ritual", tmp_path / "original.png")
    rival = Art(candidate, True, "Ritual", tmp_path / "candidate.png")
    twins = OutsideTwins.__new__(OutsideTwins)
    twins.reader = SimpleNamespace(arts=[own, rival], art_checks=None, fine_scores=lambda *_: np.array([0.7, 0.9]))
    twins.rows, twins.outside = {original: [0], candidate: [1]}, {original: [candidate]}
    hit = twins.confirm(np.full((56, 56, 3), 200, np.uint8), original)
    assert hit is not None and hit.identity_pending and hit.art == rival


@pytest.mark.parametrize("rival_veto", [False, True])
def test_guarded_tentative_match_stays_pending_with_or_without_a_rival_veto(tmp_path, rival_veto):
    top = Art("Glacial Rune", True, "Runes", tmp_path / "top.png")
    tentative = Art("Lesser Inspiration Rune", True, "Runes", tmp_path / "tentative.png")
    suggestion = Art("Inspiration Rune", True, "Runes", tmp_path / "suggestion.png")
    twins = OutsideTwins.__new__(OutsideTwins)
    checks = SimpleNamespace(rival=lambda *_: (suggestion, 0.73) if rival_veto else None)
    twins.reader = SimpleNamespace(arts=[top, tentative], art_checks=checks, fine_scores=lambda *_: np.array([0.7, 0.9]))
    twins.rows, twins.outside = {top.name: [0], tentative.name: [1]}, {top.name: [tentative.name]}
    hit = twins.confirm(np.full((56, 56, 3), 200, np.uint8), top.name)
    assert hit is not None and hit.identity_pending
    assert hit.art == (suggestion if rival_veto else tentative)


def test_colour_confirms_a_twin_that_wins_by_a_small_lead(tmp_path, monkeypatch):
    """In the measurement sample, Essence of Enhancement was read as Flames. The twin won fine NCC by 0.03–0.04 (below
    LEAD). With the cell's color close to its icon and far from the read icon, the smaller margin (COLOR_LEAD) suffices."""
    from truediv.money_twins import COLOR_LEAD, LEAD

    paths = {}
    names = ("Essence of Inside", "Essence of Outside")
    for name, bgr in zip(names, (PURPLE, RED)):
        paths[name] = tmp_path / f"{name}.png"
        cv2.imwrite(str(paths[name]), _icon(_texture(1), bgr))
    arts = [Art(name, True, "Currency", path) for name, path in paths.items()]
    scores = {}
    twins = OutsideTwins.__new__(OutsideTwins)
    twins.reader = SimpleNamespace(arts=arts, fine_scores=lambda region, ks: np.array([scores[k] for k in ks]))
    twins.rows, twins.outside = {names[0]: [0], names[1]: [1]}, {names[0]: [names[1]]}
    twins._colors, twins._corner = {}, np.ones((48, 48), bool)
    twins._coarse_confirms = lambda *_: False  # Isolate the color evidence from the coarse art check.
    red = cell_region(_grid_with(_icon(_texture(1), RED), 2, 3), 2, 3)
    purple = cell_region(_grid_with(_icon(_texture(1), PURPLE), 2, 3), 2, 3)
    scores.update({0: 0.90, 1: 0.90 + (COLOR_LEAD + LEAD) / 2})
    assert twins.confirm(red, names[0]).art.name == names[1]  # small lead, color confirms it
    assert twins.confirm(purple, names[0]) is None  # same lead with the read item's color: keep the catalog item
    monkeypatch.setattr("truediv.money_twins.is_dimmed", lambda cell: True)  # dimmed by the search filter
    assert twins.confirm(red, names[0]) is None  # dimmed cell: brightened color does not decide
    scores[1] = 0.90 + LEAD + 0.01
    hit = twins.confirm(red, names[0])
    assert hit is not None and hit.art.name == names[1] and hit.identity_pending
    monkeypatch.setattr("truediv.money_twins.is_dimmed", lambda cell: False)
    scores[1] = 0.90 + (COLOR_LEAD + LEAD) / 2
    liquid = [replace(a, name=n) for a, n in zip(arts, ("Liquid Inside", "Liquid Outside"))]
    twins.reader.arts, twins.rows = liquid, {"Liquid Inside": [0], "Liquid Outside": [1]}
    twins.outside = {"Liquid Inside": ["Liquid Outside"]}
    assert twins.confirm(red, "Liquid Inside") is None  # only between essences (liquids: liquid_color)
    twins.reader.arts, twins.rows, twins.outside = arts, {names[0]: [0], names[1]: [1]}, {names[0]: [names[1]]}
    scores[1] = 0.90 + COLOR_LEAD / 2
    assert twins.confirm(red, names[0]) is None  # lead below COLOR_LEAD: color still cannot switch it
