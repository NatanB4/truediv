"""O que há numa célula 1x1 antes de aceitar uma leitura monetária dela: o fundo de célula ocupada, sem arte
(célula lisa), uma tecla de tooltip desenhada por cima de uma célula vazia, ou o fundo de célula ocupada à
vista num canto (o que a peça coberta por um tooltip precisa mostrar para ser relida, split_pieces.py).

Célula lisa. O NCC do leitor monetário junta os três canais num vetor só: uma célula ocupada e sem arte (só
o fundo azul tingido, igual em todos os pixels) ainda "casa" com qualquer ícone de cor dominante parecida,
porque a diferença entre os canais conta como desenho. O pedaço liso de um item grande que o contorno deixou
sozinho (o canto vazio de uma besta 2x4) saía lido como Splinter of Esh com nota 0,67. Fundo tingido sem
variação dentro de nenhum canal não tem arte: a célula não é comparada. Nos 1.284 prints de desenvolvimento
há 1.111 células assim; o NCC cru lê 368 delas como monetário (367 Splinter of Esh, 0,65–0,69).

Tecla de tooltip. A caixa "ALT Inspect / SHIFT Compare / CTRL Quick Move" aparece ao lado do item sob o
mouse, muitas vezes por cima de células vazias. A tecla bege tem cor e tamanho de arte de osso: a célula vazia
com a tecla saía lida como Preserved Cranium, Idol of Sirrius, Chaos Shard... Célula com a tecla, sem o fundo
tingido em nenhum canto e com o fundo de célula vazia (escuro e sem cor) em pelo menos dois é interface, não
item. Nos 1.284 prints de desenvolvimento a regra vale em 227 células; o NCC cru lê 35 delas como monetário
(0,60–0,72) e 9 chegavam à saída do leitor (1 em uma amostra e 8 em outra).
"""

import cv2
import numpy as np

# Fundo tingido de célula ocupada: escuro e saturado (azul ~45/16/10 nas capturas nativas, ~27/3/3 em JPEG;
# vermelho ~4/4/44; verde ~4/30/7; esmaecido pelo filtro de busca ~20/3/3). Arte e texto são mais claros ou
# sem cor dominante; a célula vazia e o que está sob um painel são cinza ou pretos.
TINT_GAP, TINT_MAX, TINT_RATIO = 10, 80, 0.6
# Desvio padrão do canal mais variado no miolo da célula de fundo tingido (grade de referência). Nos conjuntos
# de desenvolvimento (linha de base 270b958/207867e): as 5 células lisas lidas como Splinter of Esh ficam em
# 1,6–2,5 (amostras de medição); as leituras monetárias certas em célula de fundo tingido, em 7,6 ou mais
# (3.622 nas amostras de medição, mínimo 10,1; na amostra de medição, uma gema Lineage escura com 7,6). Sem o fundo
# tingido a regra não vale: uma runa quase apagada sob um painel escuro tem 4,2 e é lida certo (NCC 0,90).
FLAT_STD = 5.0
_MARGIN = 0.15  # moldura da célula (divisórias da grade) fora da medida
_RING = (0.06, 0.19)  # cantos: entre 6% e 19% do lado (3 a 10 px na célula de 52 px), como no read_quality
# Tecla de tooltip: retângulo bege (o mesmo corte de cor de unique_match.tooltip_mask) de 4 a 13 px de altura
# e pelo menos 12 de largura (a tecla inteira mede ~27x12; a célula pode cortar um pedaço).
KEY_HEIGHT, KEY_MIN_WIDTH, KEY_MIN_AREA = (4, 13), 12, 50
# Canto de célula vazia (ou sob um painel): escuro e sem cor. Nas 9 células vazias com tecla que chegavam à
# saída do leitor, os cantos livres ficam em 3–13 com até 2 de diferença entre canais; os cantos de arte das
# gemas Lineage, que enchem a célula e têm moldura bege (Uul-Netol's Embrace, Uhtred's Exodus), em 29 ou mais
# e com cor.
EMPTY_MAX, EMPTY_GAP, EMPTY_CORNERS = 18, 5, 2
# A regra da tecla só derruba leitura fraca: as 35 leituras cruas em célula vazia com tecla ficam em 0,60–0,72,
# e a arte de verdade com moldura bege lê bem acima (Uul-Netol's Embrace, 0,94). Leitura forte nem é conferida.
KEY_SCORE_MAX = 0.80


def background_hue(color: np.ndarray) -> np.ndarray:
    """Cor de fundo de célula ocupada em cada cor BGR (..., 3): 0 azul, 1 verde, 2 vermelho; −1 se não é."""
    order = np.sort(color, axis=-1)
    top, mid = order[..., 2], order[..., 1]
    ok = (top - mid >= TINT_GAP) & (top <= TINT_MAX) & (mid <= TINT_RATIO * top)
    return np.where(ok, np.argmax(color, axis=-1), -1)


def flat_cell(cell: np.ndarray) -> bool:
    """Célula ocupada sem arte: o miolo é só o fundo tingido, sem variação em nenhum canal."""
    h, w = cell.shape[:2]
    my, mx = round(h * _MARGIN), round(w * _MARGIN)
    core = np.ascontiguousarray(cell[my:h - my, mx:w - mx])
    if core.size == 0:
        return False
    mean, std = cv2.meanStdDev(core)
    return float(std.max()) < FLAT_STD and int(background_hue(mean.ravel())) >= 0


def _corners(cell: np.ndarray) -> np.ndarray:
    """Cor média BGR dos 4 cantos da célula (4, 3)."""
    h, w = cell.shape[:2]
    a, b = max(1, round(h * _RING[0])), max(3, round(h * _RING[1]))
    return np.stack([cell[ys, xs].reshape(-1, 3).mean(axis=0) for ys in (slice(a, b), slice(h - b, h - a))
                     for xs in (slice(a, b), slice(w - b, w - a))])


def _tinted(corners: np.ndarray) -> bool:
    return bool((background_hue(corners) >= 0).any())


def tinted_cell(cell: np.ndarray) -> bool:
    """Algum canto da célula mostra o fundo tingido de célula ocupada."""
    return _tinted(_corners(cell))


def tooltip_key(cell: np.ndarray) -> bool:
    """A célula tem uma tecla bege de tooltip (ALT, SHIFT, CTRL) desenhada por cima."""
    c = cell.astype(np.int16)
    b, g, r = c[:, :, 0], c[:, :, 1], c[:, :, 2]
    tan = (r > 120) & (r < 235) & (g > 95) & (b > 60) & (r - b > 30) & (r - b < 95) & (r > g) & (g > b)
    if int(tan.sum()) < KEY_MIN_AREA:
        return False
    _, _, stats, _ = cv2.connectedComponentsWithStats(tan.astype(np.uint8))
    return any(KEY_HEIGHT[0] <= s[3] <= KEY_HEIGHT[1] and s[2] >= KEY_MIN_WIDTH and s[4] >= KEY_MIN_AREA for s in stats[1:])


def overlay_only(cell: np.ndarray) -> bool:
    """Célula vazia com uma tecla de tooltip por cima: nenhum canto com o fundo de ocupada, pelo menos
    EMPTY_CORNERS cantos com o fundo de célula vazia, e a tecla."""
    corners = _corners(cell)
    if _tinted(corners):
        return False
    top = corners.max(axis=1)
    empty = (top <= EMPTY_MAX) & (top - corners.min(axis=1) <= EMPTY_GAP)
    return int(empty.sum()) >= EMPTY_CORNERS and tooltip_key(cell)
