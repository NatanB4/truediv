import numpy as np

from truediv import hypotheses as hy
from truediv.footprint import Piece
from truediv.segmenter import COLS, EDGES, ROWS, SPLIT_GAP, Footprint


class _HypArt:
    """Fake artwork for step 2: CNN margin, NCC, and text coverage by rectangle."""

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
    """1x1 unique at (0,0) merged with the neighbor below into a 1x2 whose head calls it common
    (parent piece margin below PARENT_MARGIN, like Nocturne and Snakepit in the measurement sample)."""
    parent, hyp = Footprint(0, 0, 1, 2), Footprint(0, 0, 1, 1)
    logits = {e: -8.0 for e in EDGES}
    logits[("h", 0, 0)] = 3.0  # boundary incorrectly joined
    art = _HypArt({parent: parent_margin, hyp: own_margin}, {hyp: ncc})
    return hy.neighbor_hypotheses(None, art, _busy((0, 0), (1, 0)), logits, [parent], {},
                                  [Piece(parent, ("x",), 0.1)], frozenset())


def test_strong_art_passes_the_parent_and_own_margins():
    assert hy.PARENT_MARGIN > -0.12 > hy.STRONG_PARENT and hy.STRONG_MARGIN < -0.05 < hy.HYPOTHESIS_MARGIN
    for kw in ({}, {"own_margin": -0.05}):  # "common" parent piece and negative own margin (Glowswarm)
        refined = _glued_1x1(hy.STRONG_MIN + 0.02, **kw)
        assert refined is not None and Footprint(0, 0, 1, 1) in refined


def test_weak_art_stays_blocked_by_the_margins():
    assert _glued_1x1(hy.STRONG_MIN - 0.03) is None  # regular NCC (>= HYPOTHESIS_MIN) is insufficient without the margin
    assert _glued_1x1(0.99, own_margin=hy.STRONG_MARGIN - 0.01) is None  # the CNN did not shortlist the artwork
    assert _glued_1x1(0.99, parent_margin=hy.STRONG_PARENT - 0.01) is None  # clearly common parent piece
    assert _glued_1x1(hy.HYPOTHESIS_MIN + 0.01, parent_margin=0.0) is not None  # common path, as before


def _joined_with_text(cover, parent=0.05):
    """Top 2x1 item merged with the lower row by the solver (Temporalis: text over the strip, gap
    3.9 above SPLIT_GAP). Return (ordinary hypotheses, strong-art hypotheses, rectangle)."""
    piece, top, strip = Footprint(0, 0, 2, 2), Footprint(0, 0, 2, 1), Footprint(0, 1, 2, 1)
    logits = {e: -10.0 for e in EDGES}
    logits[("v", 0, 0)], logits[("v", 1, 0)] = 1.0, 1.0
    logits[("h", 0, 0)], logits[("h", 0, 1)] = 1.0 + SPLIT_GAP + 1.0, -2.0
    art = _HypArt({piece: parent, top: 0.2}, {top: 0.95}, {strip: cover})
    common, strong = hy.hypothesis_pools(None, art, logits, [piece], [Piece(piece, ("x",), 0.1)], frozenset())
    return common, strong, top


def test_gap_opens_only_for_a_piece_minus_a_covered_strip():
    """The covered strip waives the gap. When the parent piece does not look common, use the ordinary hypothesis
    (measurement sample: Ingenuity, NCC 0.795 and own margin 0.30, below STRONG_MIN). With a common parent, use strong artwork only."""
    common, strong, top = _joined_with_text(0.5)
    assert top in common and top not in strong
    common, strong, top = _joined_with_text(0.5, parent=(hy.PARENT_MARGIN + hy.STRONG_PARENT) / 2)
    assert top not in common and top in strong
    common, strong, top = _joined_with_text(0.0)  # strip without text: real 2x2 common item
    assert top not in common and top not in strong


def _staff_with_text(cover):
    """1x4 item (Dusk Vigil in the measurement sample). The overlapping "ALT Inspect" box makes the bottom boundary
    look internal (6.9, above SPLIT_MAX), and the solver joins the item to the currency below."""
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
    common, strong, staff = _staff_with_text(0.0)  # no text: strong boundary counts as before
    assert staff not in common and staff not in strong


def _three_pieces():
    """2x3 item split by the solver into 3 pieces, one crossing the bottom edge (Geofri's Sanctuary in the
    measurement sample: 1x2 + 1x3 + 1x2 with the weak boundary 0.28). (pieces, boundaries, item)."""
    a, b, c = Footprint(0, 0, 1, 2), Footprint(1, 0, 1, 3), Footprint(0, 2, 1, 2)
    logits = {e: -10.0 for e in EDGES}
    logits[("h", 0, 0)], logits[("h", 0, 1)], logits[("h", 1, 1)] = 3.0, 8.0, 5.0
    logits[("h", 2, 0)] = 0.3  # weak boundary: easily trim the bottom of piece c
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
    """Recover the item split in 3 at the merge threshold (UNIQUE_MIN), below STRONG_MIN."""
    from truediv.footprint import UNIQUE_MIN
    pieces, logits, item = _three_pieces()
    for ncc, ok in ((UNIQUE_MIN + 0.05, True), (UNIQUE_MIN - 0.01, False)):
        bonus = hy.hypothesis_bonus(None, _art3(pieces, item, ncc), logits, pieces,
                                    [Piece(p, ("x",), 0.1) for p in pieces], frozenset())
        assert (item in bonus) is ok
    assert UNIQUE_MIN + 0.05 < hy.STRONG_MIN  # without this rule, the NCC was insufficient


def test_covered_strip_lets_the_art_decide_when_the_cnn_discards_the_unique():
    """In the measurement sample, 1x1 Kalandra's Touch was joined to the cell above, which is under the tooltip.
    The CNN rejects it (margin −0.356), so the hypothesis never reached NCC. In this hypothesis alone (piece minus covered strip),
    the artwork decides alone using STRONG_MIN and COVERED_LEAD. Without the covered strip, nothing changes."""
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
    bonus, asked = run(0.0)  # no text over the strip: the CNN margin still blocks it
    assert hyp not in bonus and asked == []
