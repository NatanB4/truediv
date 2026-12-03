"""Contorno dos itens na grade 12x5: classificador de divisas + solver global.

Para cada uma das 103 divisas entre células vizinhas, ~30 pistas baratas de pixel
(cor, gradientes, linha central, continuidade da arte) entram numa regressão
logística que dá a chance de as duas células serem do mesmo item. O solver escolhe
a divisão da grade inteira em retângulos dos tamanhos válidos que melhor explica
todas as divisas de uma vez (soma dos logits das divisas internas).

Medido no gabarito nativo (11 inventários, cada um testado com o modelo treinado
nos outros): 10/11 inventários 100% certos, 99,2% dos retângulos, ~100 ms.
Treino: python -m truediv.segmenter train (pistas e regressão em divider.py)
"""

import cv2
import numpy as np

from .divider import (BAND, IMAGES, LABELS, MARGIN, MODEL_PATH, ROOT, ArtScores, DividerModel, Logistic,
                      _cell_features, _ColorSums, _edge_features, edge_label, features, load_dataset, main,
                      owner_grid, train)
from .grid_shapes import COLS, EDGES, ROWS, SIZES, WIDE_SIZES, Edge, Footprint

# Nomes que o resto do projeto importa daqui (o classificador de divisas mora em divider.py).
__all__ = ["BAND", "COLS", "EDGES", "IMAGES", "LABELS", "MARGIN", "MODEL_PATH", "ROOT", "ROWS", "SIZES",
           "ArtScores", "DividerModel", "Edge", "Footprint", "Logistic", "features", "main", "merge_candidates",
           "neighbor_candidates", "neighbor_details", "reference_grid", "solve", "_cell_features", "_ColorSums", "_edge_features",
           "edge_label", "load_dataset", "owner_grid", "train"]

PRUNE = -3.0  # divisa com logit abaixo disso nunca fica dentro de um item
# Contorno guiado pela arte (opcional): a união de peças que o solver partiu volta a
# ser um item se a arte de um único daquele tamanho confirmar (NCC >= art_min).
ART_CUT = -2.0  # alguma divisa cortada entre as peças precisa estar acima disso
ART_HARD = -12.0  # nenhuma divisa interna abaixo disso, nem com a arte confirmando
ART_BONUS = 30.0
# Hipóteses vizinhas (neighbor_candidates): uma peça que não deu único pode estar juntando
# itens. As divisas que o solver juntou por erro ficam abaixo de 6 (máx. 5.7 nos prints da
# metade A e nos sintéticos); as internas de verdade têm mediana 6.8.
SPLIT_MAX = 6.0
# A divisa verdadeira é a mais fraca da peça: a hipótese só corta divisas até SPLIT_GAP acima
# da divisa interna mais fraca de cada peça, e recorta no máximo 2 peças (aceitas nos dados de
# desenvolvimento: folga até 1.8, sempre 1 ou 2 peças; metade dos candidatos sai sem a CNN).
SPLIT_GAP, SPLIT_PIECES = 2.0, 2
# Forma larga (grid_shapes.WIDE_SIZES): todas as divisas internas precisam dizer "mesmo item" com folga, a
# mesma fronteira de SPLIT_MAX (as juntadas por erro ficam abaixo de 6), e o retângulo precisa mostrar o fundo
# liso da mesma cor nos cantos (EdgeLogits.wide: debaixo de um painel de tooltip as divisas também saem
# fortes, e sem essa conferência 25 fileiras de células cobertas viravam peças largas nos prints de
# desenvolvimento). Sem a forma, o tapete 3x1 saía 2x1 + 1x1 e a ponta 1x1 era lida como monetário (Idol of
# Sirrius nas amostras de medição). Nas 10 relíquias dos prints de desenvolvimento as divisas internas medem
# 6,6–14,6.
WIDE_MIN = SPLIT_MAX
# Orçamento da busca exata por região. Prints de baixa qualidade (JPG da web) deixam
# dezenas de divisas em dúvida e a busca explodia (até 48 s). Acima do orçamento, a
# região é refeita com a poda 1 ponto mais exigente, até caber. As capturas nativas
# do gabarito ficam bem abaixo dele, então o resultado delas não muda.
MAX_STATES = 20_000  # o gabarito nativo precisa de até 16 mil
RETRY_STATES = 3_000  # depois da 1ª falha a região já é atípica: refaz rápido, apertando a poda
BIG_REGION = 32  # região maior que isso já é atípica (a maior do gabarito nativo tem 30 células)
PRUNE_LIMIT = 12.0  # acima disso cada célula vira um item 1x1 (sempre cabe)


class _TooManyStates(Exception):
    pass


_WIDE = frozenset(WIDE_SIZES)
_SOLVER_SIZES = SIZES + WIDE_SIZES

# Grade de referência: o contorno (BAND/MARGIN em px), as escalas do NCC, a cabeça e os
# limites foram calibrados na grade de 630x262 (inventário em 1080p).
REFERENCE_SIZE = (630, 262)


def reference_grid(grid: np.ndarray) -> np.ndarray:
    """A grade no tamanho de referência (INTER_AREA ao reduzir; 1440p, 4K, ultrawide...)."""
    if (grid.shape[1], grid.shape[0]) == REFERENCE_SIZE:
        return grid
    shrink = grid.shape[1] > REFERENCE_SIZE[0]
    return cv2.resize(grid, REFERENCE_SIZE, interpolation=cv2.INTER_AREA if shrink else cv2.INTER_LINEAR)


# ---------------------------------------------------------------- solver global

def _inner(f: Footprint) -> list[Edge]:
    return [("v", rr, cc) for rr in range(f.row, f.row + f.height) for cc in range(f.col, f.col + f.width - 1)] +            [("h", rr, cc) for rr in range(f.row, f.row + f.height - 1) for cc in range(f.col, f.col + f.width)]


def merge_candidates(logit: dict[Edge, float], pieces: list[Footprint]) -> list[Footprint]:
    """Retângulos de tamanho válido que são exatamente a união de 2+ peças, com alguma
    divisa cortada acima de ART_CUT e nenhuma divisa interna abaixo de ART_HARD. Dos largos, só os de
    EdgeLogits.wide_art (fundo liso nos cantos)."""
    owner = {(r, c): i for i, f in enumerate(pieces)
             for r in range(f.row, f.row + f.height) for c in range(f.col, f.col + f.width)}
    shapes = [Footprint(c, r, w, h) for r in range(ROWS) for c in range(COLS) for w, h in SIZES
              if w * h > 1 and r + h <= ROWS and c + w <= COLS]
    out = []
    for f in shapes + sorted(getattr(logit, "wide_art", ()), key=lambda f: (f.row, f.col, f.width)):
        cells = _cells(f)
        if not all(x in owner for x in cells):
            continue
        inside = {owner[x] for x in cells}
        if len(inside) < 2 or sum(pieces[i].width * pieces[i].height for i in inside) != f.width * f.height:
            continue
        edges = _inner(f)
        if min(logit[e] for e in edges) < ART_HARD:
            continue
        cut = [logit[e] for e in edges if owner[(e[1], e[2])] != owner[_other(e)]]
        if max(cut) >= ART_CUT:
            out.append(f)
    return out


def _boundary(f: Footprint) -> list[tuple[Edge, tuple[int, int], tuple[int, int]]]:
    """Divisas na borda do retângulo, com a célula de dentro e a de fora."""
    out = []
    for rr in range(f.row, f.row + f.height):
        if f.col > 0:
            out.append((("v", rr, f.col - 1), (rr, f.col), (rr, f.col - 1)))
        if f.col + f.width < COLS:
            out.append((("v", rr, f.col + f.width - 1), (rr, f.col + f.width - 1), (rr, f.col + f.width)))
    for cc in range(f.col, f.col + f.width):
        if f.row > 0:
            out.append((("h", f.row - 1, cc), (f.row, cc), (f.row - 1, cc)))
        if f.row + f.height < ROWS:
            out.append((("h", f.row + f.height - 1, cc), (f.row + f.height - 1, cc), (f.row + f.height, cc)))
    return out


def neighbor_candidates(logit: dict[Edge, float], pieces: list[Footprint], open_pieces: set[int],
                        gap: float = SPLIT_GAP) -> list[Footprint]:
    """Hipóteses de contorno vizinhas das peças em `open_pieces` (as que podem ser refeitas:
    sem veredito de único nem leitura de moeda): retângulos de tamanho válido que partem uma
    peça (um item 1x1 juntado ao vizinho) ou recortam peças vizinhas (um item grande partido e
    unido a outro). As uniões exatas ficam com merge_candidates. Cada divisa que a hipótese
    corta dentro de uma peça precisa ser fraca (< SPLIT_MAX), nenhuma divisa interna abaixo de
    ART_HARD, no máximo SPLIT_PIECES peças e, se juntar peças, alguma divisa cortada entre elas
    acima de ART_CUT.
    `gap`: as hipóteses de arte forte (hypotheses.STRONG_*) não têm limite de folga."""
    return [f for f, (n, top, worst) in neighbor_details(logit, pieces, open_pieces, SPLIT_PIECES).items()
            if top < SPLIT_MAX and worst <= gap]


def neighbor_details(logit: dict[Edge, float], pieces: list[Footprint], open_pieces: set[int],
                     max_pieces: int) -> dict[Footprint, tuple[int, float, float]]:
    """As hipóteses vizinhas sem os limites de divisa cortada: retângulo -> (peças que toca,
    maior divisa cortada dentro de uma peça, maior folga sobre a divisa interna mais fraca da
    peça cortada). Uma passada só; neighbor_candidates e as hipóteses de arte forte filtram."""
    owner = {(r, c): i for i, f in enumerate(pieces)
             for r in range(f.row, f.row + f.height) for c in range(f.col, f.col + f.width)}
    known = set(pieces)
    weakest: dict[int, float] = {}
    out = {}
    for r in range(ROWS):
        for c in range(COLS):
            for w, h in SIZES:
                if r + h > ROWS or c + w > COLS:
                    continue
                cells = [(rr, cc) for rr in range(r, r + h) for cc in range(c, c + w)]
                if not all(x in owner for x in cells):
                    continue
                inside = {owner[x] for x in cells}
                f = Footprint(c, r, w, h)
                if f in known or not inside <= open_pieces or len(inside) > max_pieces:
                    continue
                if sum(pieces[i].width * pieces[i].height for i in inside) == w * h:
                    continue  # união exata (ou a própria peça): merge_candidates
                edges = _inner(f)
                if edges and min(logit[e] for e in edges) < ART_HARD:
                    continue
                cut = [logit[e] for e in edges if owner[(e[1], e[2])] != owner[_other(e)]]
                if cut and max(cut) < ART_CUT:
                    continue
                cuts: dict[int, list[float]] = {}
                for e, in_cell, out_cell in _boundary(f):
                    if owner.get(out_cell) == owner[in_cell]:
                        cuts.setdefault(owner[in_cell], []).append(logit[e])
                top, worst = -float("inf"), -float("inf")
                for i, v in cuts.items():
                    if i not in weakest:
                        weakest[i] = min(logit[e] for e in _inner(pieces[i]))
                    top, worst = max(top, max(v)), max(worst, max(v) - weakest[i])
                out[f] = (len(inside), top, worst)
    return out


def _other(edge: Edge) -> tuple[int, int]:
    kind, r, c = edge
    return (r, c + 1) if kind == "v" else (r + 1, c)


def solve(busy: np.ndarray, logit: dict[Edge, float], bonus: dict[Footprint, float] | None = None) -> list[Footprint]:
    """Divide as células ocupadas em retângulos dos tamanhos válidos, maximizando a
    soma dos logits das divisas internas (+ bônus por retângulo, que pode atravessar
    divisas até ART_HARD). Divisas abaixo de PRUNE cortam a grade em regiões
    independentes, e cada região se resolve sozinha (poucas combinações)."""
    bonus = bonus or {}
    allowed = {e for f in bonus for e in _inner(f)}
    parent = {(r, c): (r, c) for r in range(ROWS) for c in range(COLS) if busy[r, c]}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for kind, r, c in logit:
        a, b = (r, c), ((r, c + 1) if kind == "v" else (r + 1, c))
        if a in parent and b in parent and (logit[(kind, r, c)] >= PRUNE or (kind, r, c) in allowed):
            parent[find(a)] = find(b)
    regions: dict = {}
    for rc in parent:
        regions.setdefault(find(rc), []).append(rc)
    found = [f for cells in regions.values()
             for f in _solve_within_budget(set(cells), logit, bonus, allowed, PRUNE,
                                           RETRY_STATES if len(cells) > BIG_REGION else MAX_STATES)]
    return sorted(found, key=lambda f: (f.row, f.col))


def _solve_within_budget(cells: set, logit: dict[Edge, float], bonus: dict[Footprint, float],
                         allowed: set, prune: float, budget: int = MAX_STATES) -> list[Footprint]:
    try:
        return _solve_region(cells, logit, bonus, prune, budget)
    except _TooManyStates:
        pass
    fixed = _fixed_art(cells, bonus)
    if fixed:
        # Retângulo confirmado pela arte (ART_BONUS) entra fixo e o resto da região se resolve com a mesma
        # poda: apertar a poda na região inteira cortava itens vizinhos que nada têm com o bônus (cajado
        # diagonal partido em 2x2 + duas 1x1 lisas ao lado de um único unido pelo bônus).
        rest = cells - {(r, c) for f in fixed for r, c in _cells(f)}
        return fixed + [f for part in _parts(rest, logit, prune, allowed)
                        for f in _solve_within_budget(part, logit, bonus, allowed, prune, budget)]
    tighter = prune + 1.0
    if tighter > PRUNE_LIMIT:
        return [Footprint(c, r, 1, 1) for r, c in sorted(cells)]
    parent = {rc: rc for rc in cells}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for (kind, r, c), v in logit.items():
        a, b = (r, c), ((r, c + 1) if kind == "v" else (r + 1, c))
        if a in parent and b in parent and (v >= tighter or (kind, r, c) in allowed):
            parent[find(a)] = find(b)
    parts: dict = {}
    for rc in cells:
        parts.setdefault(find(rc), set()).add(rc)
    return [f for part in parts.values()
            for f in _solve_within_budget(part, logit, bonus, allowed, tighter, RETRY_STATES)]


def _cells(f: Footprint) -> list[tuple[int, int]]:
    return [(r, c) for r in range(f.row, f.row + f.height) for c in range(f.col, f.col + f.width)]


def _fixed_art(cells: set, bonus: dict[Footprint, float]) -> list[Footprint]:
    """Retângulos de bônus da arte (>= ART_BONUS) dentro da região, sem sobreposição (o maior bônus primeiro)."""
    taken: set = set()
    out = []
    for f, v in sorted(bonus.items(), key=lambda kv: -kv[1]):
        own = set(_cells(f))
        if v >= ART_BONUS and own <= cells and not own & taken:
            out.append(f)
            taken |= own
    return out


def _parts(cells: set, logit: dict[Edge, float], prune: float, allowed: set) -> list[set]:
    """Componentes de `cells` ligadas por divisas com logit >= prune (ou permitidas pelo bônus)."""
    parent = {rc: rc for rc in cells}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for (kind, r, c), v in logit.items():
        a, b = (r, c), ((r, c + 1) if kind == "v" else (r + 1, c))
        if a in parent and b in parent and (v >= prune or (kind, r, c) in allowed):
            parent[find(a)] = find(b)
    parts: dict = {}
    for rc in cells:
        parts.setdefault(find(rc), set()).add(rc)
    return list(parts.values())


def _solve_region(cells: set, logit: dict[Edge, float], bonus: dict[Footprint, float],
                  prune: float = PRUNE, budget: int = MAX_STATES) -> list[Footprint]:
    order = sorted(cells)
    bit = {rc: 1 << i for i, rc in enumerate(order)}  # o bit i é a i-ésima célula em ordem de leitura
    wide = getattr(logit, "wide", frozenset())  # EdgeLogits: retângulos largos com o fundo à vista nos cantos
    options = {}
    for r, c in order:
        opts = []
        for w, h in (_SOLVER_SIZES if wide or bonus else SIZES):
            block = [(rr, cc) for rr in range(r, r + h) for cc in range(c, c + w)]
            if not all(rc in cells for rc in block):
                continue
            f = Footprint(c, r, w, h)
            inner = [logit[e] for e in _inner(f)]
            extra = bonus.get(f, 0.0)
            if inner and min(inner) < (ART_HARD if extra else prune):
                continue
            if (w, h) in _WIDE and not extra and (min(inner) < WIDE_MIN or f not in wide):
                continue  # forma larga: divisas fortes e fundo nos cantos, ou a arte confirmando (bônus)
            opts.append((sum(bit[rc] for rc in block), sum(inner) + extra, f))
        options[(r, c)] = opts
    full = sum(bit.values())
    memo: dict[int, tuple[float, tuple]] = {}

    def best(done: int):
        if done == full:
            return 0.0, ()
        if done in memo:
            return memo[done]
        if len(memo) >= budget:
            raise _TooManyStates
        # a primeira célula livre em ordem de leitura (bit zero mais baixo de `done`) é o
        # canto superior esquerdo do seu item
        free = full & ~done
        rc = order[(free & -free).bit_length() - 1]
        top = (-1e18, ())
        for mask, score, f in options[rc]:
            if not done & mask:
                sub, chosen = best(done | mask)
                if score + sub > top[0]:
                    top = (score + sub, (f,) + chosen)
        memo[done] = top
        return top

    return list(best(0)[1])


if __name__ == "__main__":
    raise SystemExit(main())
