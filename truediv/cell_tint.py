"""Cor do fundo das células: divisa entre fundos de cores diferentes nunca fica dentro de um item.

O jogo pinta o fundo de todas as células de um item da mesma cor: azul (normal), vermelho (o personagem não
pode usar) ou verde (item sob o mouse). O classificador de divisas não usa essa pista (o treino, nas capturas
nativas, não tem item sob o mouse) e às vezes junta um item ao vizinho de outra cor: um Orb of Augmentation
embaixo de uma varinha 1x3 de fundo verde virava uma peça 1x4 e sumia (na amostra de medição, lote 03). A divisa com os dois
lados de cores diferentes é cortada antes do solver; sem essas divisas erradas, o solver também acerta itens
grandes vizinhos que antes saíam partidos (besta 2x4 e itens 2x3 na amostra de medição).

Corte: só conta fundo de verdade, escuro, saturado e liso nas duas faixas coladas à divisa (a arte escura e
colorida de um manto não é lisa; texto e caixas por cima não são saturados), e só nas divisas que o solver
poderia manter dentro de um item (logit >= segmenter.PRUNE).

Leitura fraca junto do corte. Na divisa cortada, o classificador dizia "mesmo item" e a cor diz que não. O que
o confundiu costuma estar por cima da célula vizinha do item sob o mouse (a caixa "ALT Inspect" dele), e cobre a
arte: a leitura do catálogo de moedas numa célula que toca um corte só vale com a nota de confiança das peças
relidas (split_pieces.COIN_MIN), como já valia quando a peça saía unida. Sem isso, um Lesser Jeweller's Orb meio
coberto pela tecla saía lido como Omen of Bartering (0,79) na amostra de medição.

Formas largas (relíquias 3x1 e 4x1): o solver só usa os retângulos de `EdgeLogits.wide`, os que têm as divisas
internas fortes e o fundo liso, da mesma cor, em pelo menos 3 dos 4 cantos. Debaixo de um painel de tooltip as
divisas também saem fortes, mas os cantos ali são pretos ou têm texto (nas 10 relíquias dos prints de
desenvolvimento a variação do fundo nos cantos fica em 5–30; nos 25 painéis, sem cor de fundo ou acima de 130).
"""

import numpy as np

from .cell_cover import background_hue
from .divider import DividerModel
from .grid_shapes import COLS, EDGES, ROWS, WIDE_SIZES, Edge, EdgeLogits, Footprint
from .segmenter import PRUNE, WIDE_MIN

HUE_FLAT = 12  # variação máxima do canal dominante na profundidade da faixa: o fundo é liso
SUPPORT = 4  # px da divisa, no mínimo, com fundo à vista dos dois lados
MISMATCH = 0.8  # fração desses px com cores diferentes para cortar
CUT = -20.0  # logit de divisa cortada pela cor (abaixo de segmenter.ART_HARD: nem a arte une)
CORNER_FLAT = 40  # variação máxima do fundo num canto do retângulo largo (relíquias: até 30; painéis: 130+)
CORNERS = 3  # cantos com o fundo à vista, de 4 (um pode estar sob a caixa do tooltip)
_A, _B = 3, 10  # px da faixa a partir da divisa, na grade de referência
_LENGTH = 44  # px conferidos ao longo de cada divisa (o meio dela; as pontas são os cantos das células)
_index: dict[tuple[int, int], tuple[np.ndarray, np.ndarray]] = {}  # (altura, largura) da grade -> índices


def _strip_index(shape: tuple[int, int]) -> tuple[np.ndarray, np.ndarray]:
    """Linhas e colunas dos pixels das duas faixas de cada divisa: (divisas, 2 lados, _LENGTH, profundidade)."""
    if shape not in _index:
        h, w = shape
        ch, cw = h / ROWS, w / COLS
        depth = np.arange(_A, _B)
        ys = np.empty((len(EDGES), 2, _LENGTH, len(depth)), np.intp)
        xs = np.empty_like(ys)
        for i, (kind, r, c) in enumerate(EDGES):
            if kind == "v":
                line, start = round((c + 1) * cw), round(r * ch) + (round((r + 1) * ch) - round(r * ch) - _LENGTH) // 2
                along, across = ys, xs
            else:
                line, start = round((r + 1) * ch), round(c * cw) + (round((c + 1) * cw) - round(c * cw) - _LENGTH) // 2
                along, across = xs, ys
            along[i] = (start + np.arange(_LENGTH))[None, :, None]
            across[i, 0] = (line - 1 - depth)[None, :]
            across[i, 1] = (line + depth)[None, :]
        _index[shape] = ys, xs
    return _index[shape]


def _hues(samples: np.ndarray) -> np.ndarray:
    """Cor do fundo liso de cada amostra (..., profundidade, 3) de pixels BGR; −1 onde não há."""
    hue = background_hue(samples.mean(axis=-2))
    spread = samples.max(axis=-2) - samples.min(axis=-2)
    flat = np.take_along_axis(spread, np.maximum(hue, 0)[..., None], axis=-1)[..., 0] <= HUE_FLAT
    return np.where(flat, hue, -1)


def _wide_ok(grid: np.ndarray, row: int, col: int, width: int) -> bool:
    """O retângulo largo mostra o fundo liso, da mesma cor, em pelo menos CORNERS dos 4 cantos."""
    h, w = grid.shape[:2]
    y0, y1 = round(row * h / ROWS), round((row + 1) * h / ROWS)
    x0, x1 = round(col * w / COLS), round((col + width) * w / COLS)
    seen = []
    for ys in (slice(y0 + _A, y0 + _B), slice(y1 - _B, y1 - _A)):
        for xs in (slice(x0 + _A, x0 + _B), slice(x1 - _B, x1 - _A)):
            patch = grid[ys, xs].reshape(-1, 3).astype(np.int16)
            hue = int(background_hue(patch.mean(axis=0)))
            if hue >= 0 and int(patch[:, hue].max() - patch[:, hue].min()) <= CORNER_FLAT:
                seen.append(hue)
    return bool(seen) and max(seen.count(hue) for hue in set(seen)) >= CORNERS


def hue_cuts(grid: np.ndarray, busy: np.ndarray, logits: dict[Edge, float]) -> EdgeLogits:
    """Os logits com as divisas entre fundos de cores diferentes cortadas (grid: a grade de referência); em
    .cut, essas divisas, e em .wide, os retângulos largos de divisas fortes com o fundo à vista nos cantos."""
    out = EdgeLogits(logits)
    rows = [i for i, (kind, r, c) in enumerate(EDGES)
            if logits[(kind, r, c)] >= PRUNE and busy[r, c] and busy[(r, c + 1) if kind == "v" else (r + 1, c)]]
    if not rows:
        return out
    ys, xs = _strip_index(grid.shape[:2])
    hues = _hues(grid[ys[rows], xs[rows]].astype(np.int16))  # (divisas, 2 lados, _LENGTH)
    both = (hues[:, 0] >= 0) & (hues[:, 1] >= 0)
    differ = (both & (hues[:, 0] != hues[:, 1])).sum(axis=1)
    support = both.sum(axis=1)
    out.cut = frozenset(EDGES[rows[k]] for k in np.flatnonzero((support >= SUPPORT) & (differ >= MISMATCH * support)))
    out.update(dict.fromkeys(out.cut, CUT))
    strong = {(r, c) for kind, r, c in (EDGES[i] for i in rows) if kind == "v" and out[(kind, r, c)] >= WIDE_MIN}
    out.wide = frozenset(
        Footprint(c, r, width, 1) for r, c in sorted(strong) for width, _ in WIDE_SIZES
        if all((r, c + d) in strong for d in range(width - 1)) and _wide_ok(grid, r, c, width))
    # Relíquia larga com alguma divisa interna abaixo de WIDE_MIN (amostra de medição: The Last Flame 4x1, divisas 5,1, 4,1 e 4,0,
    # saía 2x1 + 2x1): o retângulo com o fundo nos cantos vira candidato à união pela arte (merge_candidates).
    joined = {(r, c) for kind, r, c in (EDGES[i] for i in rows) if kind == "v" and out[(kind, r, c)] >= PRUNE}
    out.wide_art = frozenset(
        Footprint(c, r, width, 1) for r, c in sorted(joined) for width, _ in WIDE_SIZES
        if all((r, c + d) in joined for d in range(width - 1)) and Footprint(c, r, width, 1) not in out.wide
        and _wide_ok(grid, r, c, width))
    return out


def weak_reads_at_cuts(items, logits: dict[Edge, float], minimum: float) -> set[tuple[int, int]]:
    """Células lidas pelo catálogo de moedas (`items`) com nota abaixo de `minimum` que tocam uma divisa cortada
    pela cor."""
    cells = {rc for kind, r, c in getattr(logits, "cut", ()) for rc in ((r, c), (r, c + 1) if kind == "v" else (r + 1, c))}
    return {(i.row, i.col) for i in items if i.art_read and i.confidence < minimum and (i.row, i.col) in cells}


class TintDivider(DividerModel):
    """O classificador de divisas com o corte pela cor do fundo: o que o leitor de itens usa."""

    def predict(self, grid: np.ndarray) -> tuple[np.ndarray, dict[Edge, float]]:
        busy, logits = super().predict(grid)
        return busy, hue_cuts(grid, busy, logits)
