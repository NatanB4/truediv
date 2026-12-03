"""Algarismo romano do canto (truediv/roman.py) em células sintéticas."""
import numpy as np

from truediv.roman import read_level

H = W = 52
TOP, BOTTOM = 34, 45  # linhas do numeral (~0,2 da célula, encostado embaixo à direita)


def _cell(strokes: int) -> np.ndarray:
    """Fundo azul-escuro com `strokes` traços I brancos (3 px, folga de 2 px) encostados à direita."""
    cell = np.zeros((H, W, 3), np.uint8)
    cell[:] = (60, 20, 10)
    right = 48
    for k in range(strokes):
        x1 = right - k * 5
        cell[TOP:BOTTOM, x1 - 3:x1] = 255
    return cell


def _with_bright_art(cell: np.ndarray, strokes: int) -> np.ndarray:
    """Brilho claro da arte (gema Uncut num print claro) descendo até tocar o topo do I da esquerda:
    um componente branco mais alto que o numeral, grudado nele."""
    cell = cell.copy()
    left = 48 - (strokes - 1) * 5 - 3
    cell[27:TOP, left - 6:left + 1] = 250  # bloco claro e neutro logo acima, tocando o topo do glifo
    cell[27:30, 20:left] = 250
    return cell


def test_reads_plain_numerals():
    assert read_level(_cell(2)) == 2
    assert read_level(_cell(3)) == 3


def test_bright_art_touching_the_numeral_does_not_change_the_level():
    # antes: o componente arte+glifo era o mais alto, os glifos de verdade saíam pelo filtro de altura
    # (sem leitura) ou o glifo grudado virava V/X (nível errado)
    assert read_level(_with_bright_art(_cell(3), 3)) == 3
    assert read_level(_with_bright_art(_cell(2), 2)) == 2


def test_dim_cell_has_no_reading():
    cell = _cell(3)
    cell[cell == 255] = 120
    assert read_level(cell) is None


def _glued_viii() -> np.ndarray:
    """VIII com o braço direito do V encostado no primeiro I (amostra de medição: lido como XII)."""
    cell = np.zeros((H, W, 3), np.uint8)
    cell[:] = (60, 20, 10)
    for k in range(3):  # os três I, 3 px de largura e 2 px de folga, encostados à direita
        x1 = 48 - k * 5
        cell[TOP:BOTTOM, x1 - 3:x1] = 255
    left = 48 - 2 * 5 - 3  # borda esquerda do primeiro I
    for y in range(TOP, BOTTOM):  # V de 11 px de largura que fecha na base, braço direito colado no I
        t = (y - TOP) / (BOTTOM - TOP - 1)
        a = round(left - 11 + 4.5 * t)
        b = round(left - 1 - 4.5 * t)
        cell[y, a:a + 2] = 255
        cell[y, b:b + 2] = 255
    return cell


def test_i_glued_to_a_v_is_split_off():
    assert read_level(_glued_viii()) == 8


def _xv_with_loose_foot() -> np.ndarray:
    """XV em que a ponta de baixo à esquerda do X saiu solta (um pixel separado do X), como na grade reduzida
    (amostra de medição: lido como V)."""
    cell = np.zeros((H, W, 3), np.uint8)
    cell[:] = (60, 20, 10)
    for y in range(TOP, BOTTOM):  # V à direita: dois braços que fecham na base
        t = (y - TOP) / (BOTTOM - TOP - 1)
        cell[y, round(38 + 4 * t):round(38 + 4 * t) + 2] = 255
        cell[y, round(48 - 4 * t):round(48 - 4 * t) + 2] = 255
    for y in range(TOP, BOTTOM - 2):  # X à esquerda, sem as duas últimas linhas do braço que desce para a esquerda
        t = (y - TOP) / (BOTTOM - TOP - 1)
        cell[y, round(28 + 7 * t):round(28 + 7 * t) + 2] = 255
    for y in range(TOP, BOTTOM):
        t = (y - TOP) / (BOTTOM - TOP - 1)
        cell[y, round(35 - 7 * t):round(35 - 7 * t) + 2] = 255
    cell[BOTTOM - 1, 36] = 255  # a ponta solta do braço que desce para a direita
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
    """XVIII em que o V perdeu a borda direita na grade reduzida: 5 px até o primeiro I (numa amostra de desenvolvimento: lido III)."""
    cell = np.zeros((H, W, 3), np.uint8)
    cell[:] = (60, 20, 10)
    for k in range(3):  # III encostado à direita
        x1 = 48 - k * 5
        cell[TOP:BOTTOM, x1 - 2:x1] = 255
    first_i = 48 - 2 * 5 - 2
    v_right = first_i - 5  # 5 px de folga
    for y in range(TOP, BOTTOM):
        t = (y - TOP) / (BOTTOM - TOP - 1)
        cell[y, round(v_right - 7 + 3 * t):round(v_right - 7 + 3 * t) + 2] = 255
        cell[y, round(v_right - 2 - 3 * t):round(v_right - 2 - 3 * t) + 2] = 255
    assert read_level(cell) == 8


def test_4k_cell_is_read_at_the_measured_scale():
    """Célula de 4K (~105 px): o III com o dobro do tamanho (traços de 6 px, folgas de 6 px). GAP_MAX é em px, e a
    folga partia o numeral (só o I da direita: nível 1; nas Greater/Perfect rotuladas de 4K, 0 de 111 certas)."""
    big = np.zeros((104, 104, 3), np.uint8)
    big[:] = (60, 20, 10)
    for k in range(3):
        x1 = 96 - k * 12
        big[68:90, x1 - 6:x1] = 255
    assert read_level(big) == 3
