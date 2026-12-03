import numpy as np

from truediv import hypotheses as hy
from truediv.footprint import Piece
from truediv.segmenter import COLS, EDGES, ROWS, SPLIT_GAP, Footprint


class _HypArt:
    """Arte falsa do 2º passo: margem da CNN, NCC e cobertura de texto por retângulo."""

    def __init__(self, margins, nccs, covers=None):
        self.margins, self.nccs, self.covers, self.cnn = margins, nccs, covers or {}, []

    def shortlists(self, grid, found, embedder=None):
        self.cnn += list(found)
        return [[0] for _ in found]

    def margin(self, f):
        return self.margins.get(f, -1.0)

    def scores(self, grid, footprints, also=()):
        return [self.nccs.get(f, -1.0) for f in footprints]

    def occluded(self, grid, f):
        return self.covers.get(f, 0.0)


def _busy(*cells):
    b = np.zeros((ROWS, COLS), bool)
    for rc in cells:
        b[rc] = True
    return b


def _glued_1x1(ncc, own_margin=0.2, parent_margin=-0.12):
    """Único 1x1 em (0,0) juntado ao vizinho de baixo numa peça 1x2 cuja cabeça dá como comum
    (margem da peça-mãe abaixo de PARENT_MARGIN, como Nocturne e Snakepit na amostra de medição)."""
    parent, hyp = Footprint(0, 0, 1, 2), Footprint(0, 0, 1, 1)
    logits = {e: -8.0 for e in EDGES}
    logits[("h", 0, 0)] = 3.0  # divisa juntada por erro
    art = _HypArt({parent: parent_margin, hyp: own_margin}, {hyp: ncc})
    return hy.neighbor_hypotheses(None, art, _busy((0, 0), (1, 0)), logits, [parent], {},
                                  [Piece(parent, ("x",), 0.1)], frozenset())


def test_strong_art_passes_the_parent_and_own_margins():
    assert hy.PARENT_MARGIN > -0.12 > hy.STRONG_PARENT and hy.STRONG_MARGIN < -0.05 < hy.HYPOTHESIS_MARGIN
    for kw in ({}, {"own_margin": -0.05}):  # peça-mãe "comum" e margem própria negativa (Glowswarm)
        refined = _glued_1x1(hy.STRONG_MIN + 0.02, **kw)
        assert refined is not None and Footprint(0, 0, 1, 1) in refined


def test_weak_art_stays_blocked_by_the_margins():
    assert _glued_1x1(hy.STRONG_MIN - 0.03) is None  # NCC comum (>= HYPOTHESIS_MIN) não basta sem a margem
    assert _glued_1x1(0.99, own_margin=hy.STRONG_MARGIN - 0.01) is None  # a CNN não pôs a arte na lista
    assert _glued_1x1(0.99, parent_margin=hy.STRONG_PARENT - 0.01) is None  # peça-mãe claramente comum
    assert _glued_1x1(hy.HYPOTHESIS_MIN + 0.01, parent_margin=0.0) is not None  # caminho comum, igual a antes


def _joined_with_text(cover, parent=0.05):
    """Item 2x1 em cima juntado pelo solver com a linha de baixo (Temporalis: texto por cima da
    faixa, folga 3,9 acima de SPLIT_GAP). Devolve (hipóteses comuns, as de arte forte, o retângulo)."""
    piece, top, strip = Footprint(0, 0, 2, 2), Footprint(0, 0, 2, 1), Footprint(0, 1, 2, 1)
    logits = {e: -10.0 for e in EDGES}
    logits[("v", 0, 0)], logits[("v", 1, 0)] = 1.0, 1.0
    logits[("h", 0, 0)], logits[("h", 0, 1)] = 1.0 + SPLIT_GAP + 1.0, -2.0
    art = _HypArt({piece: parent, top: 0.2}, {top: 0.95}, {strip: cover})
    common, strong = hy.hypothesis_pools(None, art, logits, [piece], [Piece(piece, ("x",), 0.1)], frozenset())
    return common, strong, top


def test_gap_opens_only_for_a_piece_minus_a_covered_strip():
    """A faixa coberta dispensa a folga: com a peça-mãe sem cara de comum a hipótese é comum (amostra de medição: Ingenuity,
    NCC 0,795 e margem própria 0,30, ficava abaixo de STRONG_MIN); com a peça-mãe comum, só a arte forte."""
    common, strong, top = _joined_with_text(0.5)
    assert top in common and top not in strong
    common, strong, top = _joined_with_text(0.5, parent=(hy.PARENT_MARGIN + hy.STRONG_PARENT) / 2)
    assert top not in common and top in strong
    common, strong, top = _joined_with_text(0.0)  # faixa sem texto: item comum 2x2 de verdade
    assert top not in common and top not in strong


def _staff_with_text(cover):
    """Item 1x4 (Dusk Vigil na amostra de medição): a caixa "ALT Inspect" por cima faz a divisa de baixo
    parecer interna (6,9, acima de SPLIT_MAX) e o solver junta o item com a moeda embaixo."""
    from truediv.segmenter import SPLIT_MAX
    piece, staff = Footprint(0, 0, 1, 5), Footprint(0, 0, 1, 4)
    logits = {e: -10.0 for e in EDGES}
    for r in range(3):
        logits[("h", r, 0)] = 8.0
    logits[("h", 3, 0)] = SPLIT_MAX + 0.9
    art = _HypArt({piece: 0.05, staff: 0.06}, {staff: 0.90}, {staff: cover})
    common, strong = hy.hypothesis_pools(None, art, logits, [piece], [Piece(piece, ("x",), 0.1)], frozenset())
    return common, strong, staff


def test_text_on_the_hypothesis_lifts_the_cut_limit_only_for_strong_art():
    common, strong, staff = _staff_with_text(0.075)
    assert staff not in common and staff in strong
    common, strong, staff = _staff_with_text(0.0)  # sem texto: a divisa forte vale como antes
    assert staff not in common and staff not in strong


def _three_pieces():
    """Item 2x3 partido pelo solver em 3 peças, uma atravessando a borda de baixo (Geofri's
    Sanctuary na amostra de medição: 1x2 + 1x3 + 1x2 com a divisa fraca 0,28). (peças, divisas, item)."""
    a, b, c = Footprint(0, 0, 1, 2), Footprint(1, 0, 1, 3), Footprint(0, 2, 1, 2)
    logits = {e: -10.0 for e in EDGES}
    logits[("h", 0, 0)], logits[("h", 0, 1)], logits[("h", 1, 1)] = 3.0, 8.0, 5.0
    logits[("h", 2, 0)] = 0.3  # divisa fraca: o pedaço de baixo da peça c sai fácil
    logits[("v", 0, 0)], logits[("v", 1, 0)], logits[("v", 2, 0)] = 9.0, -3.0, 0.2
    logits[("h", 1, 0)] = -0.2
    return [a, b, c], logits, Footprint(0, 0, 2, 3)


def _art3(pieces, item, ncc):
    return _HypArt({**{p: 0.05 for p in pieces}, item: 0.1}, {item: ncc})


def test_three_pieces_only_as_strong_hypothesis():
    pieces, logits, item = _three_pieces()
    common, strong = hy.hypothesis_pools(None, _art3(pieces, item, 0.9), logits, pieces,
                                         [Piece(p, ("x",), 0.1) for p in pieces], frozenset())
    assert item not in common and item in strong


def test_three_pieces_use_the_union_floor():
    """O item partido em 3 volta com o limiar da união (UNIQUE_MIN), abaixo de STRONG_MIN."""
    from truediv.footprint import UNIQUE_MIN
    pieces, logits, item = _three_pieces()
    for ncc, ok in ((UNIQUE_MIN + 0.05, True), (UNIQUE_MIN - 0.01, False)):
        bonus = hy.hypothesis_bonus(None, _art3(pieces, item, ncc), logits, pieces,
                                    [Piece(p, ("x",), 0.1) for p in pieces], frozenset())
        assert (item in bonus) is ok
    assert UNIQUE_MIN + 0.05 < hy.STRONG_MIN  # sem a regra, este NCC não bastava


def test_covered_strip_lets_the_art_decide_when_the_cnn_discards_the_unique():
    """Na amostra de medição: Kalandra's Touch 1x1 juntado à célula de cima, que está debaixo do tooltip. A CNN descarta (margem
    −0,356) e a hipótese nem chegava ao NCC. Só nessa hipótese (peça menos faixa coberta) a arte decide sozinha,
    com STRONG_MIN e COVERED_LEAD; sem a faixa coberta, nada muda."""
    parent, hyp, strip = Footprint(0, 0, 1, 2), Footprint(0, 1, 1, 1), Footprint(0, 0, 1, 1)
    logits = {e: -8.0 for e in EDGES}
    logits[("h", 0, 0)] = 2.5

    class _Covered(_HypArt):
        asked = []

        def confirm_covered(self, grid, f, floor, lead):
            self.asked.append((f, floor, lead))
            return True

    def run(cover):
        art = _Covered({parent: 0.2, hyp: -0.356}, {}, {strip: cover})
        art.asked.clear()
        return hy.hypothesis_bonus(None, art, logits, [parent], [Piece(parent, ("x",), 0.1)], frozenset()), art.asked

    bonus, asked = run(0.4)
    assert hyp in bonus and asked == [(hyp, hy.STRONG_MIN, hy.COVERED_LEAD)]
    bonus, asked = run(0.0)  # sem texto por cima da faixa: a margem da CNN continua barrando
    assert hyp not in bonus and asked == []
