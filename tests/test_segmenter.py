import numpy as np

from truediv.grid_shapes import EdgeLogits
from truediv.segmenter import COLS, EDGES, ROWS, DividerModel, Footprint, Logistic, features, merge_candidates, solve


def _logits(default=-5.0, same=()):
    """Boundaries are 'different items' by default. The ones in `same` say 'same item'."""
    lg = {e: default for e in EDGES}
    for e in same:
        lg[e] = 4.0
    return lg


def _busy(*cells):
    b = np.zeros((ROWS, COLS), bool)
    for rc in cells:
        b[rc] = True
    return b


def test_solver_joins_cells_whose_dividers_say_same_item():
    busy = _busy((0, 0), (0, 1), (1, 0), (1, 1))
    lg = _logits(same=[("v", 0, 0), ("v", 1, 0), ("h", 0, 0), ("h", 0, 1)])
    assert solve(busy, lg) == [Footprint(0, 0, 2, 2)]


def test_solver_never_crosses_a_clear_boundary():
    busy = _busy((0, 0), (0, 1))
    assert solve(busy, _logits()) == [Footprint(0, 0, 1, 1), Footprint(1, 0, 1, 1)]


def test_solver_only_uses_sizes_that_exist_in_the_game():
    busy = _busy((0, 0), (0, 1), (0, 2))  # 3x1 with strong boundaries only (relic): becomes 2x1 + 1x1 here
    found = solve(busy, _logits(same=[("v", 0, 0), ("v", 0, 1)]))
    assert sorted((f.width, f.height) for f in found) == [(1, 1), (2, 1)]
    busy = _busy((0, 0), (1, 0), (2, 0), (3, 0), (4, 0))  # 1x5 does not exist
    found = solve(busy, _logits(default=9.0))
    assert sorted((f.width, f.height) for f in found) == [(1, 1), (1, 4)]


def _wide(logits, *rectangles):
    out = EdgeLogits(logits)
    out.wide = frozenset(rectangles)
    return out


def test_wide_relic_shapes_need_strong_dividers_and_a_visible_background():
    """3x1 Tapestry Relic and 4x1 Incense Relic (Sekhema): without the shape rule, the end became a separate 1x1."""
    busy, relic = _busy((0, 4), (0, 5), (0, 6)), Footprint(4, 0, 3, 1)
    strong = _logits()
    strong.update({("v", 0, 4): 9.3, ("v", 0, 5): 11.1})  # boundaries measured in the tapestry in the measurement sample
    assert solve(busy, _wide(strong, relic)) == [relic]
    split = [Footprint(4, 0, 1, 1), Footprint(5, 0, 2, 1)]
    assert solve(busy, strong) == split  # background hidden (tooltip panel over it): as before
    assert solve(busy, _wide(strong, Footprint(3, 0, 3, 1))) == split  # the visible background belongs to another rectangle
    weak = dict(strong)
    weak[("v", 0, 4)] = 5.7  # strongest boundary incorrectly joined in the data
    assert solve(busy, _wide(weak, relic)) == split
    incense = _logits()
    incense.update({("v", 2, c): 8.0 for c in range(3)})
    row = _busy(*[(2, c) for c in range(4)])
    assert solve(row, _wide(incense, Footprint(0, 2, 4, 1))) == [Footprint(0, 2, 4, 1)]


def test_wide_shapes_do_not_swallow_a_row_of_a_taller_item():
    # 2x2 with all four strong interior boundaries beside a 1x1 with a strong boundary too: 2x2 stays intact
    lg = _logits()
    lg.update({("v", 0, 0): 8.0, ("v", 1, 0): 8.0, ("h", 0, 0): 8.0, ("h", 0, 1): 8.0, ("v", 0, 1): 7.0})
    found = solve(_busy((0, 0), (0, 1), (1, 0), (1, 1), (0, 2)), _wide(lg, Footprint(0, 0, 3, 1)))
    assert found == [Footprint(0, 0, 2, 2), Footprint(2, 0, 1, 1)]


def test_one_doubtful_divider_is_decided_by_the_whole_rectangle():
    # 2x3 with one weak interior boundary: the other six decide
    cells = [(r, c) for r in range(3) for c in range(2)]
    inner = [("v", r, 0) for r in range(3)] + [("h", r, c) for r in range(2) for c in range(2)]
    lg = _logits(same=inner)
    lg[("v", 1, 0)] = -1.0
    assert solve(_busy(*cells), lg) == [Footprint(0, 0, 2, 3)]


def test_model_round_trip_and_prediction_shapes(tmp_path):
    rng = np.random.default_rng(0)
    grid = rng.integers(0, 255, (262, 630, 3), dtype=np.uint8)
    cellf, ef = features(grid)
    assert len(cellf) == ROWS * COLS and len(ef) == len(EDGES) == 103
    ne, nc = len(next(iter(ef.values()))), len(next(iter(cellf.values())))
    model = DividerModel(Logistic(np.zeros(ne), np.ones(ne), np.zeros(ne + 1)),
                         Logistic(np.zeros(nc), np.ones(nc), np.r_[np.zeros(nc), 1.0]))
    path = tmp_path / "m.json"
    model.save(path)
    busy, logits = DividerModel.load(path).predict(grid)
    assert busy.all() and set(logits) == set(EDGES)


def test_shipped_model_loads():
    model = DividerModel.load()
    assert model.edges.beta.size > 1 and model.cells.beta.size > 1


def _split_2x3():
    """2x3 split by the solver into two 1x3 columns: vertical boundaries say 'different'."""
    cells = [(r, c) for r in range(3) for c in range(2)]
    lg = _logits(same=[("h", r, c) for r in range(2) for c in range(2)])
    for r in range(3):
        lg[("v", r, 0)] = -4.0
    lg[("v", 1, 0)] = 3.0  # a cut boundary says "same item"
    return _busy(*cells), lg


def test_art_rejoins_a_unique_the_solver_split():
    busy, lg = _split_2x3()
    split = solve(busy, lg)
    assert split == [Footprint(0, 0, 1, 3), Footprint(1, 0, 1, 3)]
    assert merge_candidates(lg, split) == [Footprint(0, 0, 2, 3)]
    assert solve(busy, lg, {Footprint(0, 0, 2, 3): 30.0}) == [Footprint(0, 0, 2, 3)]


def test_merge_is_not_proposed_when_every_cut_divider_says_different():
    busy, lg = _split_2x3()
    lg[("v", 1, 0)] = -4.0
    assert merge_candidates(lg, solve(busy, lg)) == []


def test_segment_uses_art_only_when_given(monkeypatch):
    busy, lg = _split_2x3()
    model = DividerModel(None, None)
    monkeypatch.setattr(model, "predict", lambda grid: (busy, lg))
    asked = []

    def art(cands, pieces):
        asked.append((cands, pieces))
        return [0.9] * len(cands)

    split = [Footprint(0, 0, 1, 3), Footprint(1, 0, 1, 3)]
    assert model.segment(None) == split
    assert model.segment(None, art=art, art_min=0.8) == [Footprint(0, 0, 2, 3)]
    assert asked == [([Footprint(0, 0, 2, 3)], split)]  # one batch request with the current pieces
    assert model.segment(None, art=lambda c, p: [0.5] * len(c), art_min=0.8) == split


def test_solver_stays_fast_on_a_full_grid_of_doubtful_dividers():
    import time

    busy = np.ones((ROWS, COLS), bool)
    rng = np.random.default_rng(0)
    lg = {e: float(rng.uniform(-2.5, 2.5)) for e in EDGES}  # all uncertain: exact search would explode
    t0 = time.perf_counter()
    found = solve(busy, lg)
    assert time.perf_counter() - t0 < 2.0
    covered = np.zeros((ROWS, COLS), int)
    for f in found:
        covered[f.row:f.row + f.height, f.col:f.col + f.width] += 1
    assert (covered == 1).all()  # each cell belongs to exactly one item


def test_reference_grid_resizes_other_resolutions_only():
    from truediv.segmenter import reference_grid

    native = np.zeros((262, 630, 3), np.uint8)
    assert reference_grid(native) is native
    assert reference_grid(np.zeros((349, 840, 3), np.uint8)).shape == (262, 630, 3)  # 1440p
    assert reference_grid(np.zeros((524, 1260, 3), np.uint8)).shape == (262, 630, 3)  # 4K


def _edges(value=-10.0):
    edges = {("v", r, c): value for r in range(5) for c in range(11)}
    edges.update({("h", r, c): value for r in range(4) for c in range(12)})
    return edges


def test_neighbor_candidates_split_a_piece_only_along_weak_dividers():
    from truediv.segmenter import neighbor_candidates

    piece = Footprint(0, 0, 1, 2)  # 1x1 stuck to its neighbor below
    weak = _edges()
    weak[("h", 0, 0)] = 3.0
    assert set(neighbor_candidates(weak, [piece], {0})) == {Footprint(0, 0, 1, 1), Footprint(0, 1, 1, 1)}
    strong = _edges()
    strong[("h", 0, 0)] = 10.0  # firm internal boundary: one item
    assert neighbor_candidates(strong, [piece], {0}) == []
    assert neighbor_candidates(weak, [piece], set()) == []  # a finalized piece (unique or currency) is not broken up


def test_neighbor_candidates_recut_two_pieces_that_split_a_big_item():
    from truediv.segmenter import neighbor_candidates

    # 2x1 item at (1,4)-(1,5) split: one half joined with (0,4), the other with (1,6)
    pieces = [Footprint(4, 0, 1, 2), Footprint(5, 1, 2, 1)]
    logit = _edges()
    logit[("h", 0, 4)] = 2.0  # (0,4)-(1,4): incorrectly joined, weak
    logit[("v", 1, 5)] = 1.5  # (1,5)-(1,6): incorrectly joined, weak
    logit[("v", 1, 4)] = -1.0  # (1,4)-(1,5): cut, but uncertain (above ART_CUT)
    assert Footprint(4, 1, 2, 1) in neighbor_candidates(logit, pieces, {0, 1})
    logit[("v", 1, 4)] = -8.0  # firm cut between halves: do not join
    assert Footprint(4, 1, 2, 1) not in neighbor_candidates(logit, pieces, {0, 1})


def test_neighbor_candidates_without_gap_limit_for_strong_art():
    from truediv.segmenter import SPLIT_GAP, neighbor_candidates

    # piece whose cut boundary is far above the weakest internal one (Temporalis: 3.9 gap)
    piece = Footprint(0, 0, 2, 2)
    logit = _edges()
    logit[("v", 0, 0)], logit[("v", 1, 0)] = 1.0, 1.0
    logit[("h", 0, 0)], logit[("h", 0, 1)] = 1.0 + SPLIT_GAP + 1.0, -2.0
    top = Footprint(0, 0, 2, 1)
    assert top not in neighbor_candidates(logit, [piece], {0})
    assert top in neighbor_candidates(logit, [piece], {0}, gap=float("inf"))


def test_art_bonus_is_kept_fixed_when_the_region_overflows(monkeypatch):
    """Region too large for exact search (over budget): fix the artwork-bonus rectangle in place and solve the rest with the
    same pruning. Previously pruning extended across the whole region and split the neighbor (diagonal staff in real
    screenshot tooltip_item_real_1: 2x3 became 2x2 + two flat 1x1 cells, read as unreadable and Splinter of Esh)."""
    import truediv.segmenter as seg

    item = [(r, c) for r in range(3) for c in range(2)]  # 2x3 without unique artwork (columns 0-1)
    union = [(r, c) for r in range(3) for c in range(2, 4)]  # unique joined by the bonus (columns 2-3)
    lg = _logits(default=-10.0)
    for r in range(3):
        lg[("v", r, 0)] = 1.5  # inside the item: same item, no large gap
        lg[("v", r, 1)] = 1.0  # boundary between them: uncertain (keeps the region together)
    for r in range(2):
        for c in (0, 1):
            lg[("h", r, c)] = 1.5
    real = seg._solve_region

    def small_budget(cells, *a, **k):
        if len(cells) > 6:
            raise seg._TooManyStates
        return real(cells, *a, **k)

    monkeypatch.setattr(seg, "_solve_region", small_budget)
    found = solve(_busy(*item, *union), lg, {Footprint(2, 0, 2, 3): 30.0})
    assert found == [Footprint(0, 0, 2, 3), Footprint(2, 0, 2, 3)]


def test_real_diagonal_staff_stays_whole_next_to_a_rejoined_unique():
    """Real screenshot (data/samples, outside git): the Frostbreath bonus (0,4 2x3) exceeded the region's budget, splitting
    the diagonal staff in columns 2-3."""
    from pathlib import Path

    import cv2
    import pytest

    from truediv.layout import grid_rect_for
    from truediv.segmenter import reference_grid

    shot = Path(__file__).resolve().parents[1] / "data" / "samples" / "tooltip_item_real_1.png"
    if not shot.is_file():
        pytest.skip(f"Captura ausente: {shot.name}")
    img = cv2.imread(str(shot))
    r = grid_rect_for(img.shape[1], img.shape[0])
    busy, lg = DividerModel.load().predict(reference_grid(img[r.top:r.top + r.height, r.left:r.left + r.width]))
    assert Footprint(2, 0, 2, 3) in solve(busy, lg)
    assert Footprint(2, 0, 2, 3) in solve(busy, lg, {Footprint(4, 0, 2, 3): 30.0})  # previously: 2x2 + (2,2) + (2,3)


def test_art_rejoins_a_wide_relic_only_where_the_background_shows_in_the_corners():
    """In the measurement sample, 4x1 The Last Flame with inner boundaries 5.1, 4.1, and 4.0 (below WIDE_MIN) came out
    as 2x1 + 2x1. The wide rectangle from EdgeLogits.wide_art is a merge candidate, accepted by the solver with the artwork bonus."""
    busy = np.zeros((ROWS, COLS), bool)
    busy[0, 1:5] = True
    logit = EdgeLogits(_logits())
    logit.update({("v", 0, 1): 5.1, ("v", 0, 2): 4.1, ("v", 0, 3): 4.0})
    pieces = [Footprint(1, 0, 2, 1), Footprint(3, 0, 2, 1)]
    wide = Footprint(1, 0, 4, 1)
    assert merge_candidates(logit, pieces) == []  # without background in the corners, the wide shape is not a candidate
    logit.wide_art = frozenset({wide})
    assert merge_candidates(logit, pieces) == [wide]
    assert wide not in solve(busy, logit)
    assert solve(busy, logit, {wide: 30.0}) == [wide]
