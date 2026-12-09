"""Column of 1x1 currency items merged by the outline into a NOT_UNIQUE piece (truediv/split_pieces.py)."""
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest
from test_vision import _make_fake_icons, _render_inventory

from truediv import reread_prefetch, segmenter, split_pieces, unique_reader
from truediv.contracts import WAYSTONE_LEVEL_PENDING, DetectedItem, GridRect, SnapshotResult
from truediv.footprint import Piece
from truediv.money_reader import Art, MoneyHit, MoneyPrices
from truediv.pixel_cache import PixelLRU
from truediv.read_quality import Quality, assess
from truediv.segmenter import Footprint
from truediv.unique_reader import UniqueReader
from truediv.unknown_cells import unknown_cells

PIECE = Footprint(3, 1, 1, 2)  # column 3, rows 1 and 2: the outline joined two 1x1 cells
WAYSTONE = Art("Waystone (Tier 15)", True, "Waystone", "w.png", "exchange:waystone-15")
ESH = Art("Splinter of Esh", True, "Breach", "e.png", "exchange:splinter-of-esh")


def _coin(row, col, item_id, name, conf, value=1.0):
    return DetectedItem(row, col, item_id, name, 3, conf, value, 3 * value, 0.0)


def _unread(row, col, conf):
    return DetectedItem(row, col, None, None, 1, conf, 0.0, 0.0, 0.0)


class _Money:
    waystone_idx = {}

    def __init__(self, hits):
        self.hits = hits  # (row, column) -> MoneyHit

    def is_money_hit(self, hit):
        return hit is not None and hit.score > 0.6 and hit.score > hit.other

    def gem_beats_many(self, regions, names):
        return [False] * len(names)


def _scan(monkeypatch, coins_in_piece, money_hits, frame=None, *, occlusion=0.0, footprint=PIECE,
          money_reader=None, read_quantity=lambda r, c: 5, currency_value=lambda key: None, overlay_mask=None):
    monkeypatch.setattr(unique_reader, "solve", lambda busy, logits, bonus=None: [footprint])
    monkeypatch.setattr(unique_reader, "merge_candidates", lambda logits, found: [])
    monkeypatch.setattr(unique_reader, "neighbor_hypotheses", lambda *args, **kwargs: None)
    monkeypatch.setattr(unique_reader, "identify",
                        lambda grid, found, art, on_piece=None: [Piece(f, ("Some Flask",), 0.2) for f in found])

    class _Divider:
        def predict(self, grid):
            return None, {e: 0.0 for e in segmenter.EDGES}

    class _Art:
        def shortlists(self, grid, found, embedder=None):
            return [[] for _ in found]

        def occluded(self, grid, f):
            return occlusion

        def occlusion_mask(self, grid):
            return overlay_mask if overlay_mask is not None else np.zeros(grid.shape[:2], dtype=np.uint8)

        def tooltip_boxes(self, grid):
            return self.occlusion_mask(grid).astype(bool)

    reader = object.__new__(UniqueReader)
    reader._money_jobs = []
    reader.divider, reader.art, reader._parallel_embedder = _Divider(), _Art(), None
    reader.money = money_reader if money_reader is not None else _Money(money_hits)
    if money_reader is None:
        reader._money_many = lambda grid, fs: [money_hits.get((f.row, f.col)) for f in fs]
    reader._money_cache = PixelLRU(16)
    reader._money_arts, reader.money_prices = {}, MoneyPrices({})
    reader.currency_value = currency_value
    asked = []

    def read_coins(cells):
        asked.append(sorted(cells))
        if callable(coins_in_piece):
            return coins_in_piece(cells)
        return SnapshotResult([i for i in coins_in_piece if (i.row, i.col) in cells], 0, 0, 0.0, 0.0, 1.0)

    if frame is None:
        frame = np.zeros((262, 630, 3), np.uint8)
    with ThreadPoolExecutor(max_workers=2) as reader._pool:
        result, extras = reader.scan(frame, read_coins, read_quantity=read_quantity)
    return result, extras, asked, reader


def test_two_different_coins_merged_by_the_contour_are_both_read(monkeypatch):
    # upper cell: catalog reads it (Scroll of Wisdom, 0.96); lower: MoneyReader only (waystone, 0.80 x 0.40)
    coins = [_coin(1, 3, "wisdom", "Scroll of Wisdom", 0.96), _unread(2, 3, 0.55)]
    result, extras, asked, _ = _scan(monkeypatch, coins, {(2, 3): MoneyHit(WAYSTONE, 0.80, 0.40)})
    assert asked[-1] == [(1, 3), (2, 3)]  # the 1x2 piece was reread cell by cell
    assert [(i.row, i.col, i.name) for i in result.items if i.item_id] == [(1, 3, "Scroll of Wisdom")]
    # waystones do not stack (truediv/stacking.py): the stack of 5 read in the corner does not multiply value
    assert list(extras) == ["exchange:waystone-15"] and extras["exchange:waystone-15"].quantity == 1


@pytest.mark.parametrize("accepted_by", ["catalog", "money"])
def test_scan_keeps_an_unidentified_neighbor_when_rereading_a_merged_piece(tmp_path, monkeypatch, accepted_by):
    _, icons, unknown = _make_fake_icons(tmp_path / "icons")
    rect = GridRect(0, 0, 630, 262)
    frame = _render_inventory(rect, {(1, 3): (icons["divine"], None), (2, 3): (unknown, None)},
                              img_wh=(rect.width, rect.height))
    first = _coin(1, 3, "divine", "Divine Orb", 0.96) if accepted_by == "catalog" else _unread(1, 3, 0.51)
    # MoneyReader prefers the fragment, but the lead is too small to accept the reread.
    hits = {(2, 3): MoneyHit(ESH, 0.67, 0.54)}
    if accepted_by == "money":
        hits[1, 3] = MoneyHit(WAYSTONE, 0.82, 0.40)
    weak = _coin(2, 3, "chaos", "Chaos Orb", 0.84, value=10.0)
    result, extras, _, reader = _scan(monkeypatch, [first, weak], hits, frame)

    assert [item.item_id for item in result.items if item.item_id] == (["divine"] if accepted_by == "catalog" else [])
    assert list(extras) == ([] if accepted_by == "catalog" else ["exchange:waystone-15"])
    assert (result.unrecognized_cells, result.total_divine) == (1, 3.0 if accepted_by == "catalog" else 0.0)
    quality = assess(frame, result, reader.last_other_pieces, values=reader.last_value_pieces)
    assert (quality.quality, quality.unreadable) == (Quality.PARTIAL, {(2, 3)})
    assert assess(frame, result, reader.last_other_pieces, quality.thumbs, reader.last_value_pieces).complete
    assert [(cell.row, cell.col) for cell in unknown_cells(frame, result, reader.last_recognized_cells)] == [(2, 3)]


@pytest.mark.parametrize("neighbor", ["equipment", "tooltip"])
def test_scan_does_not_flag_a_neighbor_explained_by_equipment_or_tooltip(tmp_path, monkeypatch, neighbor):
    _, icons, unknown = _make_fake_icons(tmp_path / "icons")
    rect = GridRect(0, 0, 630, 262)
    frame = _render_inventory(rect, {(1, 3): (icons["divine"], None), (2, 3): (unknown, None)},
                              img_wh=(rect.width, rect.height))
    hits = {(2, 3): MoneyHit(ESH, 0.65, 0.91)} if neighbor == "equipment" else {}
    result, _, _, reader = _scan(monkeypatch, [_coin(1, 3, "divine", "Divine Orb", 0.96), _unread(2, 3, 0.48)],
                                 hits, frame, occlusion=0.5 if neighbor == "tooltip" else 0.0)

    assert assess(frame, result, reader.last_other_pieces, values=reader.last_value_pieces).complete
    assert unknown_cells(frame, result, reader.last_recognized_cells) == []


def test_common_equipment_merged_piece_reads_nothing(monkeypatch):
    # common 1x2 equipment: catalog rejects it; MoneyReader finds a weak Splinter of Esh (0.68), as in development
    coins = [_unread(1, 3, 0.52), _unread(2, 3, 0.48)]
    hits = {(1, 3): MoneyHit(ESH, 0.68, 0.40), (2, 3): MoneyHit(ESH, 0.66, 0.45)}
    result, extras, _, _ = _scan(monkeypatch, coins, hits)
    assert not [i for i in result.items if i.item_id] and extras == {}


def test_low_confidence_catalog_read_and_weak_money_lead_are_not_accepted():
    piece = Piece(PIECE, (), -1.0)
    coins = SnapshotResult([_coin(1, 3, "wisdom", "Scroll of Wisdom", split_pieces.COIN_MIN - 0.01)])
    weak = {(2, 3): MoneyHit(WAYSTONE, 0.80, 0.80 - split_pieces.MONEY_LEAD + 0.01)}
    pieces, kept, ready = split_pieces.split([piece], coins, weak, _Money({}).is_money_hit)
    assert pieces == [piece] and kept.items == [] and ready == {}  # nothing confident: keep the piece as it was


def test_unique_and_single_cell_pieces_are_not_reread():
    unique = Piece(Footprint(0, 0, 2, 2), ("Some Unique",), 0.99)
    single = Piece(Footprint(5, 0, 1, 1), (), -1.0)
    assert split_pieces.merged_cells([unique, single]) == []


@pytest.mark.parametrize("identity_pending", [False, True])
def test_outside_twin_rule_also_applies_to_the_reread_cells(identity_pending):
    # cell in the reread piece read by catalog as Dextral Annulment; money_twins confirms Omen of Corruption
    corruption = Art("Omen of Corruption", True, "Ritual", "c.png", "exchange:omen-of-corruption")
    piece = Piece(PIECE, (), -1.0)
    coins = SnapshotResult([_coin(1, 3, "dextral", "Omen of Dextral Annulment", 0.95), _coin(2, 3, "wisdom", "Scroll of Wisdom", 0.96)])
    hit = MoneyHit(corruption, 0.90, 0.85, identity_pending=identity_pending)
    twins = lambda items: {(i.row, i.col): hit for i in items if i.name == "Omen of Dextral Annulment"}
    pieces, kept, ready = split_pieces.reread([piece], lambda cells: coins, lambda fs: [None] * len(fs),
                                              _Money({}).is_money_hit, twins)
    assert [i.name for i in kept.items] == ["Scroll of Wisdom"]
    assert {(f.row, f.col): h for f, h in ready.items()} == {(1, 3): hit}


def test_only_two_or_three_cell_lines_are_reread():
    shapes = {(1, 2): True, (1, 3): True, (2, 1): True, (3, 1): True, (2, 2): False, (2, 3): False, (1, 4): False}
    for (w, h), expected in shapes.items():
        assert bool(split_pieces.merged_cells([Piece(Footprint(0, 0, w, h), (), -1.0)])) is expected, (w, h)


@pytest.mark.parametrize("has_local_art", [False, True])
@pytest.mark.parametrize("above", [WAYSTONE, Art(WAYSTONE_LEVEL_PENDING, True, "Waystone", "w.png")])
def test_covered_waystone_below_an_identified_one_needs_local_art(has_local_art, above):
    t12 = Art("Waystone (Tier 12)", True, "Waystone", "w12.png", "exchange:waystone-12")
    piece = Piece(PIECE, (), -1.0)
    coins = SnapshotResult([_unread(1, 3, 0.58), _unread(2, 3, 0.38)])
    neighbor = MoneyHit(t12, 0.78, 0.42) if has_local_art else MoneyHit(t12, 0.34, 0.39)
    _, kept, ready = split_pieces.reread(
        [piece], lambda cells: coins, lambda fs: [MoneyHit(above, 0.76, 0.32), neighbor],
        _Money({}).is_money_hit,
    )
    assert {(f.row, f.col): h.art.name for f, h in ready.items()} == (
        {(1, 3): above.name, (2, 3): t12.name} if has_local_art else {(1, 3): above.name}
    )
    assert [(i.row, i.col, i.item_id) for i in kept.items] == ([] if has_local_art else [(2, 3, None)])
    assert (kept.unrecognized_cells, kept.total_divine) == (int(not has_local_art), 0.0)


def test_prefetched_reread_reads_give_the_same_result(monkeypatch):
    # the 1x2 rejected by the CNN is read during NCC (reread_prefetch) and again during reread: same result
    coins = [_coin(1, 3, "wisdom", "Scroll of Wisdom", 0.96), _unread(2, 3, 0.55)]
    hits = {(2, 3): MoneyHit(WAYSTONE, 0.80, 0.40)}
    out, warmed = {}, []
    warm = reread_prefetch.warm
    monkeypatch.setattr(reread_prefetch, "warm", lambda cells, *args: warmed.append(sorted(cells)) or warm(cells, *args))
    monkeypatch.setattr(reread_prefetch, "settle", lambda jobs: [job.result() for job in jobs])  # without removing it from the queue
    for prefetch in (False, True):
        monkeypatch.setattr(unique_reader, "REREAD_PREFETCH", prefetch)
        result, extras, asked, _ = _scan(monkeypatch, coins, hits)
        out[prefetch] = ([(i.row, i.col, i.item_id) for i in result.items], extras)
        assert warmed == ([[(1, 3), (2, 3)]] if prefetch else [])  # prefetch only with the switch enabled
    assert out[True] == out[False]


def test_piece_under_text_or_tooltip_accepts_the_normal_score():
    """Exalted Orb with "ALT Inspect" over the boundary (measurement sample, batch 03): score 0.65 fails the merged-piece
    rule (0.75). With the box over the piece and occupied-cell background visible, use normal score with the same lead.
    The equipment fragment with a 0.13 lead stays excluded, and with nothing over it, nothing changes."""
    money = _Money({})
    orb = Art("Exalted Orb", True, "Currency", "x.png", "exalted")
    hits = {(1, 3): MoneyHit(orb, 0.648, 0.440), (2, 3): MoneyHit(ESH, 0.632, 0.499)}
    pieces = [Piece(PIECE, ("Some Flask",), 0.2)]

    def read(covered):
        return split_pieces.reread(pieces, lambda cells: SnapshotResult(), lambda fs: [hits[(f.row, f.col)] for f in fs],
                                   money.is_money_hit, covered=covered)

    out, kept, ready = read(lambda f: [(1, 3), (2, 3)])
    assert [p.footprint for p in out] == [Footprint(3, 1, 1, 1)] and ready[Footprint(3, 1, 1, 1)].art is orb
    assert not kept.items
    for covered in (None, lambda f: []):
        out, _, ready = read(covered)
        assert out == pieces and not ready


def test_covered_cell_without_the_occupied_background_keeps_the_strict_bar():
    """Empty cell under the tooltip keys (measurement sample): matched Chaos Shard, 0.62 with 0.21 lead. With no
    occupied-cell background in a corner, it is excluded from `covered` and stays under the merged-piece rule."""
    money = _Money({})
    shard = Art("Chaos Shard", True, "Currency", "c.png", "chaos-shard")
    hits = {(1, 3): MoneyHit(ESH, 0.375, 0.345), (2, 3): MoneyHit(shard, 0.624, 0.414)}
    pieces = [Piece(PIECE, (), -1.0)]
    out, _, ready = split_pieces.reread(pieces, lambda cells: SnapshotResult(), lambda fs: [hits[(f.row, f.col)] for f in fs],
                                        money.is_money_hit, covered=lambda f: [(1, 3)])
    assert out == pieces and not ready


def test_covered_cells_are_the_occupied_cells_of_a_piece_under_text():
    class _Art:
        def __init__(self, cover):
            self.cover = cover

        def occluded(self, grid, f):
            return self.cover

    grid = np.zeros((262, 630, 3), np.uint8)
    grid[52:105, 158:210] = (45, 16, 10)  # cell (1, 3) has the blue occupied background; (2, 3) does not
    reader = object.__new__(UniqueReader)
    reader.art = _Art(0.2)
    assert reader._covered_cells(grid, PIECE) == [(1, 3)]
    reader.art = _Art(0.0)  # nothing over the piece: no cells
    assert reader._covered_cells(grid, PIECE) == []
