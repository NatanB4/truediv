"""2º passo do contorno: hipóteses vizinhas das peças que não deram único (1x1 colado ao
vizinho, item grande partido), confirmadas pela arte de um único (separado de footprint.py)."""

from .footprint import UNIQUE_MIN, Piece, UniqueArt, Verdict
from .segmenter import ART_BONUS, SPLIT_GAP, SPLIT_MAX, SPLIT_PIECES, Footprint, neighbor_details, solve

__all__ = ["hypothesis_bonus", "hypothesis_pools", "neighbor_hypotheses"]

# Hipótese vizinha de contorno: refazer uma peça pede mais evidência que juntar peças (união):
# NCC >= 0.75 e margem positiva sobre as artes comuns. Sintéticos da metade A: certas 0.78-0.97
# com margem 0.08-0.27; o falso (fundo de um martelo) 0.68 com margem −0.05.
HYPOTHESIS_MIN, HYPOTHESIS_MARGIN = 0.75, 0.0
# Peça-mãe que a cabeça reconhece como comum (margem < −0.1) não é refeita: nos dados de
# desenvolvimento, as aceitas vêm de peças com margem >= −0.02, e o filtro corta metade da CNN.
PARENT_MARGIN = -0.1
# Arte forte (S3c2): hipótese cuja arte de único confirma com folga (NCC >= STRONG_MIN) dispensa
# a margem da peça-mãe (até STRONG_PARENT) e a margem própria (até STRONG_MARGIN: a CNN ainda
# precisa pôr a arte na lista curta). Limiar medido numa amostra rotulada e numa avaliação de contorno 80/tipo
# (exp_contour/strong_calib.py): das 2.811 hipóteses que só a arte forte aprovaria, nenhuma
# errada passa de 0,704; certas do bench 0,80–0,98. A medição de verificação só confere.
STRONG_MIN, STRONG_MARGIN, STRONG_PARENT = 0.80, -0.1, -0.2
# A folga das divisas (SPLIT_GAP) só cai para uma peça menos uma faixa inteira coberta por texto
# ou tooltip (STRIP_COVER): o solver juntou o item com a faixa por cima. Nos casos perdidos da amostra a
# faixa tem 0,03–0,60 de cobertura; nos nativos, 0. Todos os recortes de cada peça grande
# custavam ~16 ms de CNN no inventário nativo.
STRIP_COVER = 0.01
# Texto ou tooltip por cima da própria hipótese (S3/únicos): a caixa "ALT Inspect" faz o
# classificador de divisas ver a borda do item como interna (Dusk Vigil na amostra de medição: 6,9 e 9,9,
# acima de SPLIT_MAX). A hipótese de arte forte coberta em OCCLUDED_MIN do retângulo dispensa o
# limite de divisa cortada e a folga; o NCC de STRONG_MIN continua valendo (sem o texto, na
# máscara do NCC). Origem do piso: o mesmo STRIP_COVER; a calibração (strong_calib.py) confere
# que nenhuma hipótese errada nova passa de STRONG_MIN na amostra de medição e no contour_bench.
OCCLUDED_MIN = STRIP_COVER
# Item grande partido em 3 peças (S3/únicos: Geofri's Sanctuary e Trephina na amostra de medição, uma peça
# atravessa a borda de baixo): a hipótese de arte forte pode recortar até STRONG_PIECES peças,
# só com a folga das divisas (SPLIT_GAP e SPLIT_MAX). Refazer um item partido em 3 é o caso da
# união (merge_candidates): vale o limiar da união, UNIQUE_MIN, não STRONG_MIN. Na amostra de medição e no
# contour_bench (exp_contour/strong_calib.py, 80/tipo), nenhuma das 162 hipóteses erradas de 3
# peças passa de 0,436; as de 1 e 2 peças chegam a 0,695 (fora 3 retângulos de rótulo em dúvida,
# 0,92–0,96), por isso elas ficam com STRONG_MIN.
STRONG_PIECES = 3
# Peça menos uma faixa coberta por texto, quando a CNN descarta o único (margem própria <= STRONG_MARGIN): com o
# tooltip por cima do vizinho, a cabeça erra a pré-seleção (amostra de medição: Kalandra's Touch, margem −0,356, abaixo até do
# portão SKIP_MARGIN; NCC 0,829 e a arte seguinte em 0,254). Exceção estreita: só nessa hipótese o NCC roda sem o
# portão, e só vale com a arte forte de sempre (STRONG_MIN) e COVERED_LEAD de folga sobre a melhor arte de outro
# nome (o mesmo valor da folga do NCC em cinza, unique_art.GREY_LEAD).
COVERED_LEAD = 0.15


def neighbor_hypotheses(grid, art: UniqueArt, busy, logits, found: list[Footprint], bonus: dict,
                        pieces: list[Piece], coins, cnn=None) -> list[Footprint] | None:
    """As hipóteses vizinhas (neighbor_candidates) de peças que a cabeça não dá como comuns, e que
    a arte de um único confirma (HYPOTHESIS_MIN e margem), ganham o bônus e o solver refaz; as de
    arte forte (STRONG_*) passam sem as margens. Peça com veredito de único ou moeda lida nunca é
    desfeita. `cnn(retângulos)`: prepara a lista curta (o leitor divide entre as duas sessões).
    None: nada mudou."""
    extra = hypothesis_bonus(grid, art, logits, found, pieces, coins, cnn)
    if not extra:
        return None
    keep = {p.footprint: ART_BONUS for p in pieces  # únicos decididos ficam como estão
            if p.verdict is Verdict.UNIQUE and p.footprint.width * p.footprint.height > 1}
    refined = solve(busy, logits, {**keep, **bonus, **extra})
    return refined if set(refined) != set(found) else None


def hypothesis_pools(grid, art: UniqueArt, logits, found: list[Footprint], pieces: list[Piece],
                     coins) -> tuple[list[Footprint], list[Footprint]]:
    """(hipóteses comuns, as que só a arte forte pode aprovar). As comuns passam pela folga das
    divisas (SPLIT_GAP; dispensada na peça menos uma faixa coberta por texto, _covered_strip: na amostra de medição, Ingenuity
    2x1 unido à faixa do tooltip, folga 2,26, NCC 0,795 e margem própria 0,30; a célula da faixa que sobra não
    é lida, unique_reader._overlay_leftover), pelo limite de divisa cortada (SPLIT_MAX), por SPLIT_PIECES e
    pela margem da peça-mãe; as fortes, pelo piso STRONG_PARENT e por uma de: folga das divisas, faixa coberta
    (_covered_strip) ou texto sobre a própria hipótese (OCCLUDED_MIN, sem limite de divisa)."""
    unique = {p.footprint for p in pieces if p.verdict is Verdict.UNIQUE}
    open_pieces = {i for i, f in enumerate(found) if f not in unique
                   and not (f.width * f.height == 1 and (f.row, f.col) in coins)}
    details = neighbor_details(logits, found, open_pieces, STRONG_PIECES)
    if not details:
        return [], []
    owner = {(r, c): f for f in found for r in range(f.row, f.row + f.height) for c in range(f.col, f.col + f.width)}
    common, strong = [], []
    for h, (n, top, worst) in details.items():
        narrow = top < SPLIT_MAX and worst <= SPLIT_GAP
        if not narrow and (n > SPLIT_PIECES or (top >= SPLIT_MAX and art.occluded(grid, h) < OCCLUDED_MIN)):
            continue  # sem folga, só com texto por cima (o teste barato vem antes da margem)
        parent = max(art.margin(owner[(r, c)]) for r in range(h.row, h.row + h.height)
                     for c in range(h.col, h.col + h.width))
        strip = not narrow and parent >= STRONG_PARENT and _covered_strip(grid, art, h, owner)
        if (narrow or (strip and top < SPLIT_MAX)) and parent >= PARENT_MARGIN and n <= SPLIT_PIECES:
            common.append(h)  # a faixa coberta explica a folga: o painel por cima deixa as divisas da peça fortes
        elif parent >= STRONG_PARENT and (narrow or strip or art.occluded(grid, h) >= OCCLUDED_MIN):
            strong.append(h)
    return common, strong


def _covered_strip(grid, art: UniqueArt, h: Footprint, owner: dict) -> bool:
    """A hipótese é uma peça só menos uma faixa inteira (1 linha ou 1 coluna) com texto ou caixa
    de tooltip por cima."""
    p = owner[(h.row, h.col)]
    if any(owner[(r, c)] != p for r in range(h.row, h.row + h.height) for c in range(h.col, h.col + h.width)):
        return False
    if h.width == p.width and h.height == p.height - 1:
        strip = Footprint(p.col, p.row if h.row > p.row else p.row + p.height - 1, p.width, 1)
    elif h.height == p.height and h.width == p.width - 1:
        strip = Footprint(p.col if h.col > p.col else p.col + p.width - 1, p.row, 1, p.height)
    else:
        return False
    return art.occluded(grid, strip) >= STRIP_COVER


def hypothesis_bonus(grid, art: UniqueArt, logits, found, pieces, coins, cnn=None) -> dict[Footprint, float]:
    """Bônus de arte para as hipóteses vizinhas confirmadas (comuns ou de arte forte)."""
    common, strong = hypothesis_pools(grid, art, logits, found, pieces, coins)
    if not common and not strong:
        return {}
    (cnn or (lambda fs: art.shortlists(grid, fs)))(common + strong)  # 1º só a CNN; o NCC só para quem passa da margem
    pool = common + strong
    common_ok = [f for f in common if art.margin(f) > HYPOTHESIS_MARGIN]
    strong = [f for f in common + strong if f not in common_ok and art.margin(f) > STRONG_MARGIN]
    scores = art.scores(grid, common_ok + strong)
    owner = {(r, c): f for f in found for r in range(f.row, f.row + f.height) for c in range(f.col, f.col + f.width)}

    def floor(f: Footprint) -> float:
        if f in common_ok:
            return HYPOTHESIS_MIN
        cut = {owner[(r, c)] for r in range(f.row, f.row + f.height) for c in range(f.col, f.col + f.width)}
        return UNIQUE_MIN if len(cut) > SPLIT_PIECES else STRONG_MIN
    out = {f: ART_BONUS for f, v in zip(common_ok + strong, scores) if v >= floor(f)}
    for f in pool:  # a CNN descarta, mas a peça só juntou o item com a faixa do tooltip: a arte decide sozinha
        if art.margin(f) <= STRONG_MARGIN and _covered_strip(grid, art, f, owner) and art.confirm_covered(
                grid, f, STRONG_MIN, COVERED_LEAD):
            out[f] = ART_BONUS
    return out
