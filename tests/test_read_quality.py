"""Read badge (complete/partial), with common equipment excluded from "unrecognized"."""

from types import SimpleNamespace

import numpy as np

from truediv.contracts import DetectedItem, SnapshotResult
from truediv.engine_capture import CaptureMixin
from truediv.footprint import UNIQUE_MIN, Piece
from truediv.money_reader import MoneyHit
from truediv.read_quality import Quality, assess, flat_cells
from truediv.segmenter import Footprint
from truediv.unique_money import common_gear

H, W = 262, 630  # reference grid (12x5)
CH, CW = H / 5, W / 12


def grid(textured=(), flat=()):
    """Empty (gray) grid with occupied (blue background) cells with artwork or flat (no artwork)."""
    frame = np.full((H, W, 3), 20, np.uint8)
    rng = np.random.default_rng(0)
    for (r, c), art in [(cell, True) for cell in textured] + [(cell, False) for cell in flat]:
        y0, y1, x0, x1 = round(r * CH), round((r + 1) * CH), round(c * CW), round((c + 1) * CW)
        frame[y0:y1, x0:x1] = (60, 20, 15)  # BGR blue: occupied cell
        if art:
            m = 8
            frame[y0 + m:y1 - m, x0 + m:x1 - m] = rng.integers(0, 255, (y1 - y0 - 2 * m, x1 - x0 - 2 * m, 3))
    return frame


def unknown(r, c):
    return DetectedItem(r, c, None, None, 1, 0.0, 0.0, 0.0, 0.0)


def test_flat_cells_finds_occupied_cells_without_art():
    frame = grid(textured=[(0, 0), (1, 1)], flat=[(2, 2)])
    assert flat_cells(frame) == {(2, 2)}


def test_common_gear_vs_value_item_that_failed():
    big = Piece(Footprint(0, 0, 2, 3), (), -1.0)
    ring = Piece(Footprint(5, 1, 1, 1), (), -1.0)
    doubtful_unique = Piece(Footprint(3, 0, 2, 2), ("Headhunter",), UNIQUE_MIN - 0.01)
    assert common_gear(big, None)  # item larger than 1x1 that is not unique: equipment
    assert not common_gear(doubtful_unique, None)  # uncertain unique has value
    assert common_gear(ring, MoneyHit(None, 0.40, 0.85))  # a ring base explains the crop
    assert common_gear(ring, MoneyHit(None, 0.30, 0.20, gem=0.9))  # gem without value
    assert not common_gear(ring, MoneyHit(None, 0.55, 0.40))  # currency that nearly passed
    assert not common_gear(ring, None)


def test_assess_complete_with_gear_partial_with_blank_or_unread():
    loaded = grid(textured=[(0, 0), (0, 1), (1, 0), (1, 1), (0, 5)])
    result = SnapshotResult(items=[unknown(0, 5)])
    gear = ((Footprint(0, 0, 2, 2), True), (Footprint(5, 0, 1, 1), True))
    done = assess(loaded, result, gear)
    assert done.quality is Quality.COMPLETE and done.gear == 2 and done.uncertain == 0
    loading = grid(textured=[(0, 0), (0, 1), (1, 0), (1, 1), (0, 5)], flat=[(3, 3)])  # icon without artwork
    blank = assess(loading, result, gear + ((Footprint(3, 3, 1, 1), True),))
    assert blank.quality is Quality.PARTIAL and blank.blank == 1 and blank.reason == "células sem arte"
    unread = assess(loaded, result, ((Footprint(5, 0, 1, 1), False),))
    assert unread.quality is Quality.PARTIAL and unread.uncertain == 1


def test_assess_without_unique_reader_only_blank_cells_make_it_partial():
    assert assess(grid(textured=[(0, 0)]), SnapshotResult(items=[unknown(0, 0)]), None).quality is Quality.COMPLETE
    frame = grid(textured=[(0, 0)], flat=[(4, 4)])
    assert assess(frame, SnapshotResult(items=[unknown(0, 0)]), None).quality is Quality.PARTIAL


def test_common_gear_cells_are_skipped_in_unknown_cell_warning():
    engine = SimpleNamespace(_last_recognized_cells=frozenset({(0, 0)}),
                             _last_others=((Footprint(3, 1, 1, 1), True), (Footprint(4, 2, 1, 1), False)))
    skip = CaptureMixin._skip_cells(engine)
    assert skip == {(0, 0), (1, 3)}  # common ring is removed; uncertain 1x1 remains in the warning


def test_uncertain_piece_already_in_the_previous_read_does_not_block_the_base():
    frame = grid(textured=[(0, 5), (2, 7)])
    piece = ((Footprint(5, 0, 1, 1), False),)
    first = assess(frame, SnapshotResult(), piece)
    assert first.quality is Quality.PARTIAL and first.new_uncertain == 1
    again = assess(frame, SnapshotResult(), piece, first.thumbs)  # unknown item still in inventory
    assert again.quality is Quality.COMPLETE and again.uncertain == 1 and again.new_uncertain == 0
    other = assess(frame, SnapshotResult(), ((Footprint(7, 2, 1, 1), False),), first.thumbs)
    assert other.quality is Quality.PARTIAL  # another crop: new uncertain item


def test_flat_cell_outside_any_piece_or_read_as_money_is_blank():
    frame = grid(textured=[(0, 0), (0, 1), (1, 0), (1, 1)], flat=[(1, 3), (4, 8)])
    # (1,3): dim cell that matched a flat monetary item; (4,8): the segmenter never saw it.
    read = SnapshotResult(items=[DetectedItem(1, 3, "money:Splinter of Esh", "x", 1, 0.9, 0.0, 0.0, 0.0)])
    seal = assess(frame, read, ((Footprint(0, 0, 2, 2), True),), (), (Footprint(3, 1, 1, 1),))
    assert seal.quality is Quality.PARTIAL and seal.blank == 2


def test_flat_cells_inside_a_big_piece_with_art_are_explained():
    frame = grid(textured=[(0, 9), (1, 10)], flat=[(0, 10), (1, 9), (2, 9), (2, 10)])  # diagonal staff
    assert assess(frame, SnapshotResult(), ((Footprint(9, 0, 2, 3), True),)).quality is Quality.COMPLETE
    assert assess(frame, SnapshotResult(), (), (), (Footprint(9, 0, 2, 3),)).quality is Quality.COMPLETE
    erased = grid(flat=[(0, 9), (0, 10), (1, 9), (1, 10), (2, 9), (2, 10)])  # whole piece has no artwork
    assert assess(erased, SnapshotResult(), ((Footprint(9, 0, 2, 3), True),)).blank == 6


def test_blank_cell_merged_into_a_neighbour_piece_is_still_blank():
    # Dimmed 2x1 above a 2x1 with artwork: the segmenter merged both into a 2x2.
    frame = grid(textured=[(3, 0), (3, 1)], flat=[(2, 0), (2, 1)])
    seal = assess(frame, SnapshotResult(), ((Footprint(0, 2, 2, 2), True),))
    assert seal.quality is Quality.PARTIAL and seal.blank == 2
    # A whole flat column is also separate from an item with artwork.
    side = grid(textured=[(0, 4), (1, 4), (2, 4)], flat=[(0, 5), (1, 5), (2, 5)])
    assert assess(side, SnapshotResult(), ((Footprint(4, 0, 2, 3), True),)).blank == 3


def test_blank_top_row_or_middle_cell_of_a_tall_piece_is_blank():
    top = grid(textured=[(3, 0), (3, 1), (4, 0), (4, 1)], flat=[(2, 0), (2, 1)])  # dimmed 2x1 above a 2x2
    assert assess(top, SnapshotResult(), ((Footprint(0, 2, 2, 3), True),)).blank == 2
    staff = grid(textured=[(1, 2), (3, 2)], flat=[(2, 2), (4, 2)])  # dimmed 1x1 cells joined to a 1x2
    assert assess(staff, SnapshotResult(), ((Footprint(2, 1, 1, 4), True),)).blank == 1  # the last row can be flat
    bow = grid(textured=[(0, 3), (1, 4), (3, 3)], flat=[(0, 4), (1, 3), (2, 3), (2, 4), (3, 4)])  # flat middle row
    assert assess(bow, SnapshotResult(), ((Footprint(3, 0, 2, 4), True),)).quality is Quality.COMPLETE
