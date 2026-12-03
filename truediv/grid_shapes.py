"""Formas da grade 12x5 do inventário: tamanhos válidos, divisas e retângulos."""

from dataclasses import dataclass

COLS, ROWS = 12, 5
SIZES = [(1, 1), (2, 1), (1, 2), (1, 3), (2, 2), (2, 3), (1, 4), (2, 4)]  # largura x altura
# Formas largas: só as relíquias do Sekhema as têm (Tapestry Relic 3x1 e Incense Relic 4x1 no RePoE, e os
# únicos delas). Raras: o solver só as usa com todas as divisas internas fortes (segmenter.WIDE_MIN) e com o
# fundo liso da mesma cor nos cantos do retângulo (EdgeLogits.wide). Com as divisas mais fracas, o retângulo com o
# fundo nos cantos ainda entra na união pela arte (EdgeLogits.wide_art); as hipóteses de recorte não as usam.
WIDE_SIZES = [(3, 1), (4, 1)]

Edge = tuple[str, int, int]  # 'v' separa (r,c) de (r,c+1); 'h' separa (r,c) de (r+1,c)

EDGES: list[Edge] = [("v", r, c) for r in range(ROWS) for c in range(COLS - 1)] + \
    [("h", r, c) for r in range(ROWS - 1) for c in range(COLS)]


@dataclass(frozen=True)
class Footprint:
    col: int
    row: int
    width: int
    height: int


class EdgeLogits(dict):
    """Logits das divisas (Edge -> float) com o que a cor do fundo diz (cell_tint.py): as divisas cortadas por
    separarem fundos de cores diferentes (`cut`) e os retângulos largos que o solver pode usar (`wide`), os que
    mostram o fundo liso de célula ocupada, da mesma cor, nos cantos. Um dict comum não tem nenhum: sem essa
    evidência o solver só usa as formas de SIZES."""

    wide: frozenset = frozenset()
    wide_art: frozenset = frozenset()  # largos de divisas fracas com o fundo nos cantos: só com a arte confirmando
    cut: frozenset = frozenset()
