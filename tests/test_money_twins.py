"""Gêmeo de fora do catálogo de moedas (truediv/money_twins.py)."""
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
    """Mesma silhueta/luz (textura) com outra cor: o par Omen of Dextral Annulment x Omen of Corruption."""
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
        item_id = "inside-omen" if name == "Inside Omen" else f"exchange:{i}"  # id sem ':' = catálogo do app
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
    assert twins.confirm(purple, "Inside Omen") is None  # sem confirmação, fica a leitura do catálogo


def test_item_that_is_not_a_twin_never_replaces_the_catalog_reading(tmp_path):
    # o bloco 3 retirado entregava a célula ao MoneyReader, que escolhia qualquer arte (mesmo uma que
    # bate perfeito, como aqui); só um gêmeo da leitura do catálogo pode trocar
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
    ("Perfect Ward Rune", "Lesser Ward Rune"),  # alfa 0,699, abaixo de 0,80 mesmo na mesma família
    ("Greater Mind Rune", "Lesser Glacial Rune"),  # alfa 0,908, mas cinza 0,640 entre famílias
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
    twins.confirm = None  # 2ª captura com os mesmos pixels: sai do cache, sem recalcular
    assert twins.confirm_many(grid, items, cache)[(2, 3)].art.name == "Outside Omen"


def test_colour_confirms_a_twin_that_wins_by_a_small_lead(tmp_path, monkeypatch):
    """Na amostra de medição: Essence of Enhancement lida como Flames. O gêmeo vencia o NCC fino por 0,03–0,04 (abaixo de LEAD);
    com a cor da célula perto do ícone dele e longe do ícone lido, a folga menor (COLOR_LEAD) basta."""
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
    red = cell_region(_grid_with(_icon(_texture(1), RED), 2, 3), 2, 3)
    purple = cell_region(_grid_with(_icon(_texture(1), PURPLE), 2, 3), 2, 3)
    scores.update({0: 0.90, 1: 0.90 + (COLOR_LEAD + LEAD) / 2})
    assert twins.confirm(red, names[0]).art.name == names[1]  # folga pequena, a cor confirma
    assert twins.confirm(purple, names[0]) is None  # a mesma folga com a cor da leitura: fica o catálogo
    monkeypatch.setattr("truediv.money_twins.is_dimmed", lambda cell: True)  # esmaecida pelo filtro de busca
    assert twins.confirm(red, names[0]) is None  # célula esmaecida: a cor clareada não decide
    scores[1] = 0.90 + LEAD + 0.01
    assert twins.confirm(red, names[0]).art.name == names[1]  # com a folga inteira (LEAD), como antes
    monkeypatch.setattr("truediv.money_twins.is_dimmed", lambda cell: False)
    scores[1] = 0.90 + (COLOR_LEAD + LEAD) / 2
    liquid = [replace(a, name=n) for a, n in zip(arts, ("Liquid Inside", "Liquid Outside"))]
    twins.reader.arts, twins.rows = liquid, {"Liquid Inside": [0], "Liquid Outside": [1]}
    twins.outside = {"Liquid Inside": ["Liquid Outside"]}
    assert twins.confirm(red, "Liquid Inside") is None  # só entre essências (líquidos: liquid_color)
    twins.reader.arts, twins.rows, twins.outside = arts, {names[0]: [0], names[1]: [1]}, {names[0]: [names[1]]}
    scores[1] = 0.90 + COLOR_LEAD / 2
    assert twins.confirm(red, names[0]) is None  # folga abaixo de COLOR_LEAD: nem a cor troca
