import cv2
import numpy as np

from truediv.money_reader import SCALE, Art, MoneyHit, MoneyReader, cell_region, money_arts


def _icon(seed):
    rng = np.random.default_rng(seed)
    rgb = cv2.GaussianBlur(rng.integers(0, 255, (47, 47, 3), dtype=np.uint8), (5, 5), 0)
    return np.dstack([rgb, np.full((47, 47), 255, np.uint8)])


def _grid_with(icon, row, col):
    """Grade com o ícone 1x1 desenhado como no jogo (47 px × SCALE, centralizado)."""
    grid = np.full((262, 630, 3), (45, 16, 10), np.uint8)
    size = round(47 * SCALE)
    t = cv2.resize(icon[:, :, :3], (size, size), interpolation=cv2.INTER_AREA)
    cw, ch = 630 / 12, 262 / 5
    y0, x0 = round(row * ch + (ch - size) / 2), round(col * cw + (cw - size) / 2)
    grid[y0:y0 + size, x0:x0 + size] = t
    return grid


def _reader(tmp_path, icons_money, icons_other):
    arts = []
    for i, icon in enumerate(icons_money + icons_other):
        path = tmp_path / f"{i}.png"
        cv2.imwrite(str(path), icon)
        arts.append(Art(f"art{i}", i < len(icons_money), "Tablet" if i < len(icons_money) else "Ring", path))
    return MoneyReader(arts)


def test_money_art_is_read_as_money_and_equipment_is_not(tmp_path):
    money, ring = _icon(1), _icon(2)
    reader = _reader(tmp_path, [money, _icon(3)], [ring, _icon(4)])
    hit = reader.read(cell_region(_grid_with(money, 2, 5), 2, 5))
    assert reader.is_money_hit(hit) and hit.art.name == "art0"
    other = reader.read(cell_region(_grid_with(ring, 2, 5), 2, 5))
    assert not reader.is_money_hit(other)


def test_numbers_in_the_corners_do_not_change_the_reading(tmp_path):
    money = _icon(1)
    reader = _reader(tmp_path, [money], [_icon(2)])
    grid = _grid_with(money, 1, 1)
    cv2.putText(grid, "12", (round(52.5) + 4, round(52.4) + 16), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 2)
    assert reader.is_money_hit(reader.read(cell_region(grid, 1, 1)))


def test_catalog_keeps_app_currency_first_and_drops_duplicates(tmp_path):
    path = tmp_path / "a.png"
    cv2.imwrite(str(path), _icon(1))

    class _Item:
        def __init__(self, name, item_id):
            self.name, self.id, self.category, self.icon_path = name, item_id, "Currency", path

    arts = money_arts([_Item("Divine Orb", "divine"), _Item("Divine Orb", "divine-dup")],
                      extra=[Art("Divine Orb", True, "Currency", path), Art("Some Tablet", True, "Tablet", path)])
    assert [(a.name, a.item_id) for a in arts] == [("Divine Orb", "divine"), ("Some Tablet", None)]


def test_gem_art_is_measured_and_never_read_as_money(tmp_path):
    money, gem = _icon(1), _icon(7)
    arts = []
    for i, (icon, is_money, kind) in enumerate([(money, True, "Tablet"), (gem, False, "Gem"), (_icon(9), False, "Ring")]):
        path = tmp_path / f"{i}.png"
        cv2.imwrite(str(path), icon)
        arts.append(Art(f"art{i}", is_money, kind, path))
    reader = MoneyReader(arts)
    hit = reader.read(cell_region(_grid_with(gem, 0, 3), 0, 3))
    assert hit.gem > 0.75 and not reader.is_money_hit(hit)


def test_flat_tinted_cell_is_not_compared(tmp_path):
    """Pedaço liso de um item grande (só o fundo azul da célula ocupada): a diferença entre os canais
    casava com qualquer ícone azulado (Splinter of Esh com nota 0,67 nos prints reais)."""
    blue = _icon(5)
    blue[:, :, 0] = np.clip(blue[:, :, 0].astype(int) + 90, 0, 255)
    blue[:, :, 1:3] //= 3
    reader = _reader(tmp_path, [blue], [_icon(2)])
    empty_tinted = np.full((262, 630, 3), (45, 16, 10), np.uint8)
    assert reader.read(cell_region(empty_tinted, 2, 5)) is None
    assert reader.read_many([cell_region(empty_tinted, 0, 0), cell_region(_grid_with(blue, 2, 5), 2, 5)])[0] is None
    hit = reader.read(cell_region(_grid_with(blue, 2, 5), 2, 5))
    assert reader.is_money_hit(hit) and hit.art.name == "art0"


def test_empty_cell_under_a_tooltip_key_is_not_money(tmp_path, monkeypatch):
    """Tecla bege "CTRL" do tooltip sobre uma célula vazia: a leitura monetária fraca dela (Preserved Cranium,
    0,69 nos prints reais) não vale; a mesma leitura numa célula ocupada continua valendo."""
    money = _icon(1)
    reader = _reader(tmp_path, [money], [_icon(2)])
    hit = MoneyHit(reader.arts[0], 0.68, 0.65)
    monkeypatch.setattr(reader, "_read_regions", lambda regions, coarse=None: [hit] * len(regions))
    empty = np.full((262, 630, 3), (5, 5, 5), np.uint8)
    empty[12:24, 16:43] = (118, 160, 186)  # a tecla, na célula (0, 0)
    occupied = np.full((262, 630, 3), (45, 16, 10), np.uint8)  # item: arte no meio, fundo tingido nos cantos
    occupied[11:41, 11:41] = money[8:38, 8:38, :3]
    occupied[12:24, 16:43] = (118, 160, 186)  # a mesma tecla por cima do item
    assert reader.read(cell_region(empty, 0, 0)) is None
    assert reader.read(cell_region(empty, 3, 3)) is hit  # célula vazia sem tecla: vale a comparação
    assert reader.read(cell_region(occupied, 0, 0)) is hit
    hit = MoneyHit(reader.arts[0], 0.94, 0.47)  # leitura forte (gema Lineage de moldura bege): a regra não age
    assert reader.read(cell_region(empty, 0, 0)) is hit
