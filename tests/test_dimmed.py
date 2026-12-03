"""Item esmaecido pelo filtro de busca do inventário (truediv/dimmed.py), em células sintéticas.

O esmaecimento sintético usa o ajuste medido na amostra de medição (célula esmaecida contra a mesma moeda sem
esmaecimento): ganho por canal ~0,17/0,22/0,25 (B/G/R) e fundo azul-marinho somado (~20/2,5/3)."""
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
    """Arte escura texturizada com `strokes` traços I brancos encostados embaixo à direita."""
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
        assert read_level(dimmed) is None  # o leitor de célula clara não lê o branco esmaecido
        assert numeral(dimmed, read_level) == strokes


def test_brighten_restores_the_art_contrast():
    cell = _numeral_cell(1)
    back = brighten(_dim(cell)).astype(np.float32)
    for ch in range(3):
        assert np.corrcoef(back[:, :, ch].ravel(), cell[:, :, ch].astype(np.float32).ravel())[0, 1] > 0.98
    assert back.max() >= 250


def _icon():
    """Arte com formas grandes, como os ícones (ruído fino some na triagem 24x24 depois do esmaecimento)."""
    rng = np.random.default_rng(7)
    rgb = cv2.GaussianBlur(rng.integers(0, 255, (47, 47, 3), dtype=np.uint8).astype(np.float32), (0, 0), 3)
    rgb = cv2.normalize(rgb, None, 0, 255, cv2.NORM_MINMAX) * np.array([1.0, 0.6, 0.3], np.float32)  # orbe azul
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
    assert reader.is_money_hit(hit) and hit.art.name == "Perfect Orb of Testing"  # antes: o membro mais baixo


def _item(name):
    return SimpleNamespace(id=name, name=name)


def test_prefer_dimmed_keeps_the_normal_reading_unless_the_family_agrees():
    base, greater, perfect, other = (_item(n) for n in ("Orb", "Greater Orb", "Perfect Orb", "Rune"))
    families = {i.id: {1: base, 2: greater, 3: perfect} for i in (base, greater, perfect)}
    # sem leitura normal: vale a segunda, com o membro do romano
    assert prefer_dimmed((None, 0.5), (base, 0.9), families, lambda family: family.get(3)) == (perfect, 0.9)
    # as duas na família: o romano da célula clara escolhe o membro
    assert prefer_dimmed((base, 0.8), (base, 0.9), families, lambda family: family.get(2)) == (greater, 0.8)
    # discordam fora da família: vale a de nota maior (Whetstone x Vaal Infuser na amostra de medição)
    assert prefer_dimmed((base, 0.9), (other, 0.8), families, lambda family: family.get(3)) == (base, 0.9)
    assert prefer_dimmed((other, 0.8), (base, 0.9), families, lambda family: family.get(3)) == (perfect, 0.9)
    # item sem família: fica a leitura normal
    assert prefer_dimmed((other, 0.8), (other, 0.9), families, lambda family: family.get(3)) == (other, 0.8)
    # tier fora da família do catálogo: nenhum item (o leitor monetário decide)
    two = {i.id: {1: base, 3: perfect} for i in (base, perfect)}
    assert prefer_dimmed((None, 0.0), (base, 0.9), two, lambda family: family.get(2)) == (None, 0.0)


def test_dimmed_stack_reads_the_three_versions_and_caps_the_neutral_one():
    cell = _dim(_numeral_cell(1))
    calls = []

    def read(img, max_digits=None):
        calls.append((img, max_digits))
        return 1, False, 0.0

    assert dimmed_stack(cell, read) == 1
    assert np.array_equal(calls[0][0], cell)
    assert np.array_equal(calls[1][0], brighten(cell)) and np.array_equal(calls[2][0], brighten(cell, neutral=True))
    assert [m for _, m in calls] == [None, None, 2]  # a neutra lê no máximo 2 dígitos ("30" lido 311)


def test_dimmed_stack_keeps_the_reading_with_the_best_score():
    cell = _dim(_numeral_cell(1))

    def reader(normal, colour, neutral):
        it = iter((normal, colour, neutral))
        return lambda img, max_digits=None: next(it)

    # na amostra de medição: a célula escura junta o 0 com a arte (29), a com cores perde o 0 (2), a neutra lê 20
    assert dimmed_stack(cell, reader((29, True, 0.667), (2, True, 0.874), (20, True, 0.901))) == 20
    # Armourer's Scrap na amostra de medição: a haste do "1" engorda no corte baixo da célula escura e vira 4
    assert dimmed_stack(cell, reader((4, True, 0.745), (1, True, 0.78), (1, True, 0.782))) == 1
    # leitura normal certa e mais forte: fica
    assert dimmed_stack(cell, reader((40, True, 0.95), (4, True, 0.80), (1, False, 0.0))) == 40
    # leitura sem nota suficiente não conta
    assert dimmed_stack(cell, reader((1, False, 0.0), (30, True, 0.868), (311, False, 0.0))) == 30
    assert dimmed_stack(cell, reader((7, False, 0.610), (1, False, 0.0), (1, False, 0.0))) is None
    # Uma única versão clareada com "1" pode ter preservado só a haste do número.
    assert dimmed_stack(cell, reader((4, False, 0.62), (1, False, 0.0), (1, True, 0.70))) is None
    assert dimmed_stack(cell, reader((4, False, 0.62), (1, True, 0.71), (1, True, 0.70))) == 1


def test_outside_twin_is_confirmed_on_the_brightened_dimmed_cell(tmp_path):
    """Essência de fora do catálogo (verde) com a gêmea do catálogo (azul-esverdeada): o fundo azul do
    esmaecimento puxa a célula crua para a do catálogo (amostra de medição: Haste lida como Sorcery)."""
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
    lighter = np.array([0.21, 0.36, 0.36], np.float32), np.array([29.0, 4.0, 4.0], np.float32)  # esmaecimento mais claro
    grid[cy:y1, cx:x1] = np.clip(grid[cy:y1, cx:x1] * lighter[0] + lighter[1], 0, 255).astype(np.uint8)
    hit = twins.confirm(cell_region(grid, 4, 4), "Inside Essence")
    assert hit is not None and hit.art.name == "Outside Essence"  # antes: None (ficava a do catálogo)


class _NoCatalog:
    def items(self):
        return []


def _stub_reader(first, second, probe):
    """InventoryReader sem catálogo com a 1ª leitura, a da célula clara e a sondagem do casamento fixas."""
    from truediv.vision import InventoryReader

    reader = InventoryReader(_NoCatalog())
    calls = []

    def lit(cell, multicell):
        calls.append("lit")
        return first if len(calls) == 1 else second

    reader._read_lit_cell = lit
    reader._match_ranked = lambda cell, **kw: (calls.append("probe"), probe)[1]
    reader.read_quantity = lambda cell: 7
    return reader, calls


def _dimmed_art():
    """Célula esmaecida com arte de contraste alto (listras), como um ícone de verdade."""
    cell = np.zeros((52, 52, 3), np.uint8)
    cell[:, ::6] = (200, 160, 120)
    cell[:, 1::6] = (200, 160, 120)
    out = _dim(cell)
    assert is_dimmed(out)
    return out


def test_confident_normal_reading_of_a_dimmed_cell_is_not_read_again():
    """Leitura fora de família com nota >= DIM_RECHECK_BELOW fica como está, com a pilha dela (r2 relia toda célula
    esmaecida: Vaal Orb 20 virava 2 e custava ~25 ms nos prints esmaecidos)."""
    vaal, other = _item("Vaal Orb"), _item("Chaos Orb")
    reader, calls = _stub_reader((vaal, 0.93, 20), (other, 0.99, 1), (other, 0.99, []))
    assert reader._read_occupied_cell(_dimmed_art(), False) == (vaal, 0.93, 20)
    assert calls == ["lit"]


def test_weak_normal_reading_of_a_dimmed_cell_gives_way_to_a_better_bright_reading():
    """Nota baixa (Whetstone lida como Vaal Infuser a 0,861): a célula clara lê outro item com nota maior."""
    infuser, whetstone = _item("Vaal Blacksmith's Infuser"), _item("Blacksmith's Whetstone")
    reader, calls = _stub_reader((infuser, 0.861, 1), (whetstone, 0.933, 1), (whetstone, 0.933, []))
    assert reader._read_occupied_cell(_dimmed_art(), False) == (whetstone, 0.933, 7)
    # a célula clara confirma a leitura fraca: fica a primeira, sem a leitura completa
    reader, calls = _stub_reader((infuser, 0.84, 3), (infuser, 0.95, 1), (infuser, 0.95, []))
    assert reader._read_occupied_cell(_dimmed_art(), False) == (infuser, 0.84, 3)
    assert calls == ["lit", "probe"]


def test_stacked_bright_reading_below_the_unstacked_minimum_is_kept():
    """Scroll of Wisdom esmaecido de pilha 26 (amostra de medição): a célula clara lê 0,825, abaixo de 0,83, mas com 2 dígitos
    na pilha; sem pilha de 2 dígitos a leitura fraca continua recusada (o falso de 0,77 vinha de um "1")."""
    scroll = _item("Scroll of Wisdom")
    reader, _ = _stub_reader((None, 0.70, 1), (scroll, 0.825, 26), (scroll, 0.825, []))
    assert reader._read_occupied_cell(_dimmed_art(), False) == (scroll, 0.825, 7)
    reader, _ = _stub_reader((None, 0.70, 1), (scroll, 0.80, 1), (scroll, 0.80, []))
    assert reader._read_occupied_cell(_dimmed_art(), False)[0] is None


def test_dimmed_unique_piece_is_judged_on_the_brightened_view_when_the_dark_one_fails():
    """Temporalis 2x3 esmaecido (amostra de medição): a 2ª evidência (ensemble) recusa a arte escura; a vista clara só é
    calculada nesse caso e decide."""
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
    ensemble = SimpleNamespace(  # nota alta só para recorte claro
        fused=lambda sims, img, size: 1.0 if img.max() > 120 else FUSED_MIN - 1,
        similarities=lambda feats: feats)
    fake = SimpleNamespace(ensemble=ensemble, shortlists=lambda g, fs: None, _crop=UniqueArt._crop, _filled={},
                           _fused_cache=PixelLRU(8), _ens=lambda f: np.zeros(3),
                           embedder=SimpleNamespace(embed=lambda imgs: (embedded.append(1), np.zeros((1, 3)))[1]))
    assert UniqueArt.fused(fake, grid, Footprint(0, 0, 2, 3)) == 1.0
    assert embedded == [1]
    lit = np.full((262, 630, 3), 200, np.uint8)
    lit[:, ::3] = 250
    assert UniqueArt.fused(fake, lit, Footprint(0, 0, 2, 3)) == 1.0 and embedded == [1]  # aceito na vista normal: sem CNN extra


def test_dimmed_piece_below_the_unique_minimum_is_rescored_on_the_bright_region():
    """Temporalis/Hyrri's Ire 2x3 esmaecidos (numa amostra de desenvolvimento): NCC 0,65 na arte escura; as mesmas candidatas na
    região clara. Peça que já passa no NCC não é recalculada."""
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
    assert UniqueArt._dimmed_scores(fake, grid, f, [(0.99, 7)]) == [(0.99, 7)]  # já passa no NCC de único: fica


def test_grey_matcher_finds_the_colourless_item_the_colour_ncc_misses(tmp_path):
    """Na amostra de medição: The Adorned e Ryslatha's Coil desenhados em cinza. O NCC em cor contra o ícone colorido cai; o
    GreyMatcher (ícone em cinza) acha a arte certa entre as do tamanho, pela triagem grossa e pelo NCC fino."""
    import cv2

    from truediv.unique_match import ArtMatcher, GreyMatcher, Region

    rng = np.random.default_rng(3)
    files = []
    for k in range(6):
        shade = cv2.GaussianBlur(rng.random((47, 47)).astype(np.float32), (9, 9), 0)
        shade = (shade - shade.min()) / np.ptp(shade)
        tint = cv2.GaussianBlur(rng.random((47, 47, 3)).astype(np.float32), (9, 9), 0)
        tint = (tint - tint.min()) / np.ptp(tint)  # cor que não acompanha a luz: some no item em cinza
        rgba = np.dstack([255 * (0.4 * shade[:, :, None] + 0.6 * tint), np.full((47, 47), 255)]).astype(np.uint8)
        files.append(tmp_path / f"{k}.png")
        cv2.imwrite(str(files[-1]), rgba)
    matcher = ArtMatcher(files, np.ones((6, 2), int))
    grey = GreyMatcher(matcher)
    drawn = cv2.cvtColor(matcher._template(4)[0], cv2.COLOR_BGR2GRAY)  # como o jogo desenha: só a luz
    pixels = cv2.copyMakeBorder(cv2.cvtColor(drawn, cv2.COLOR_GRAY2BGR), 2, 2, 2, 2, cv2.BORDER_CONSTANT, value=(12, 12, 12))
    region = Region(pixels, np.zeros(pixels.shape[:2], bool))
    assert 4 in grey.shortlist(region, np.arange(6), 2)
    assert grey.ncc(region, 4) > 0.99 > 0.9 > matcher.ncc(Region(pixels, region.blocked), 4)
    assert max(grey.ncc(region, k) for k in range(6) if k != 4) < 0.6


def test_dark_piece_under_a_tooltip_is_measured_outside_the_tooltip():
    """Na amostra de medição: Atziri's Disdain escuro e em cinza, sobre o fundo vermelho de requisito não cumprido e com a caixa
    ALT/SHIFT por cima. `is_dimmed` recusa (pixels claros da caixa e fundo vermelho); `is_dark` e `grey_art`
    medem só a parte visível."""
    from truediv.dimmed import grey_art, is_dark, is_dimmed

    rng = np.random.default_rng(5)
    cell = np.zeros((104, 104, 3), np.uint8)
    cell[:] = (24, 25, 51)  # fundo vermelho escuro
    art = rng.integers(60, 120, (80, 80)).astype(np.uint8)
    cell[12:92, 12:92] = art[:, :, None]  # arte em cinza
    covered = np.zeros((104, 104), bool)
    covered[40:60, :] = True
    boxed = cell.copy()
    boxed[40:60, :] = (150, 200, 220)  # caixa clara do tooltip
    assert not is_dimmed(boxed)  # os pixels claros da caixa escondem a peça escura
    visible = boxed.copy()
    visible[covered] = np.median(boxed[~covered], axis=0)
    assert is_dark(visible)
    assert grey_art(boxed, ~covered)
    coloured = boxed.copy()
    coloured[12:92, 12:92] = (art[:, :, None] * np.array([0.2, 0.6, 1.0])).astype(np.uint8)
    assert not grey_art(coloured, ~covered)  # arte com cor: não é o item sem cor
