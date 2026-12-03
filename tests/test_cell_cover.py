import cv2
import numpy as np

from truediv.cell_cover import FLAT_STD, flat_cell, overlay_only, tinted_cell, tooltip_key

BLUE, RED, EMPTY, KEY = (45, 16, 10), (12, 12, 60), (5, 5, 5), (118, 160, 186)


def _cell(seed: int, contrast: float = 1.0) -> np.ndarray:
    """Célula 52x52 com fundo tingido e uma arte texturizada no meio."""
    rng = np.random.default_rng(seed)
    art = cv2.GaussianBlur(rng.integers(0, 255, (36, 36, 3), dtype=np.uint8), (5, 5), 0).astype(np.float32)
    cell = np.full((52, 52, 3), BLUE, np.float32)
    cell[8:44, 8:44] = art
    return np.clip(cell * contrast, 0, 255).astype(np.uint8)


def _with_key(background) -> np.ndarray:
    """Célula com a tecla bege de um tooltip (27x12 px) desenhada por cima."""
    cell = np.full((52, 52, 3), background, np.uint8)
    cell[10:22, 14:41] = KEY
    cell[14:18, 18:37:4] = (40, 50, 60)  # letras escuras da tecla
    return cell


def test_tinted_background_without_art_is_flat():
    assert flat_cell(np.full((52, 52, 3), BLUE, np.uint8))
    assert flat_cell(np.full((70, 70, 3), RED, np.uint8))  # fundo vermelho, outra resolução


def test_compression_noise_on_a_flat_cell_is_still_flat():
    rng = np.random.default_rng(3)
    noisy = np.full((52, 52, 3), BLUE, np.float32) + rng.normal(0, 2.0, (52, 52, 3))
    assert flat_cell(np.clip(noisy, 0, 255).astype(np.uint8))


def test_cell_with_art_is_not_flat_even_dimmed():
    assert not flat_cell(_cell(1))
    dimmed = _cell(1, contrast=0.5)  # item esmaecido pelo filtro de busca: menos contraste, ainda arte
    assert float(dimmed[8:44, 8:44].std()) > FLAT_STD and not flat_cell(dimmed)


def test_art_only_in_the_border_does_not_count():
    """A moldura da célula (divisórias da grade, arte do vizinho que invade) fica fora da medida."""
    cell = np.full((52, 52, 3), BLUE, np.uint8)
    cell[:3], cell[-3:], cell[:, :3], cell[:, -3:] = 200, 200, 200, 200
    assert flat_cell(cell)


def test_dark_cell_without_the_tinted_background_is_left_to_the_matching():
    """Item quase apagado sob um painel escuro (sem o fundo tingido): pouca variação, mas a arte está lá."""
    rng = np.random.default_rng(5)
    dark = np.clip(np.full((52, 52, 3), (6, 5, 5), np.float32) + rng.normal(0, 3.5, (52, 52, 3)), 0, 255).astype(np.uint8)
    assert not flat_cell(dark) and not flat_cell(np.full((52, 52, 3), EMPTY, np.uint8))


def test_tooltip_key_over_an_empty_cell_is_an_overlay():
    """Tecla "CTRL" do tooltip numa célula vazia: saía lida como Preserved Cranium."""
    empty = _with_key(EMPTY)
    assert tooltip_key(empty) and overlay_only(empty)
    cut = np.full((52, 52, 3), EMPTY, np.uint8)
    cut[30:42, :16] = KEY  # só a ponta da tecla dentro da célula
    assert overlay_only(cut)
    half = _with_key(EMPTY)
    half[:12] = (45, 56, 63)  # o texto do tooltip cobre os dois cantos de cima: sobram dois de célula vazia
    assert overlay_only(half)
    half[40:, :12] = (45, 56, 63)  # só um canto de célula vazia à vista: não dá para dizer que a célula é vazia
    assert not overlay_only(half)


def test_key_over_an_occupied_cell_or_no_key_is_not_an_overlay():
    occupied = _with_key(BLUE)  # tecla sobre um item: o fundo tingido aparece nos cantos
    assert tooltip_key(occupied) and not overlay_only(occupied)
    assert not overlay_only(np.full((52, 52, 3), EMPTY, np.uint8))  # célula vazia sem nada por cima
    dim = (_cell(2).astype(np.float32) * 0.25).astype(np.uint8)  # item sob um painel escuro: sem tecla
    dim[:10], dim[-10:], dim[:, :10], dim[:, -10:] = 3, 3, 3, 3
    assert not tooltip_key(dim) and not overlay_only(dim)


def test_art_that_fills_the_cell_with_a_tan_frame_is_not_an_overlay():
    """Gema Lineage (Uhtred's Exodus, Uul-Netol's Embrace): a arte enche a célula, cobre os cantos e tem uma
    moldura bege do tamanho de uma tecla. Os cantos são arte (claros ou com cor), não o fundo de célula vazia."""
    gem = np.full((52, 52, 3), (32, 20, 28), np.uint8)
    gem[:26, 26:] = (37, 34, 41)
    gem[26:, 26:] = (32, 37, 61)
    gem[20:30, 12:40] = KEY
    assert tooltip_key(gem) and not overlay_only(gem)


def test_occupied_cell_shows_the_tinted_background_in_some_corner():
    """Peça coberta (split_pieces): a célula precisa mostrar o fundo de célula ocupada num canto."""
    assert tinted_cell(_cell(1)) and tinted_cell(np.full((52, 52, 3), RED, np.uint8))
    boxed = _cell(1)
    boxed[:30] = (12, 12, 12)  # a caixa do tooltip cobre a metade de cima: os cantos de baixo ainda mostram o fundo
    assert tinted_cell(boxed)
    keys = np.full((52, 52, 3), (12, 12, 12), np.uint8)  # célula vazia toda debaixo da caixa, com teclas nos cantos
    keys[4:16, 2:24], keys[36:48, 28:50] = KEY, KEY
    assert not tinted_cell(keys) and not tinted_cell(np.full((52, 52, 3), EMPTY, np.uint8))
