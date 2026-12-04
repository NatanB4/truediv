"""F3 of the 28/11 audit: the same unique sitting in the inventory, read with a different key on return, is no loot.

The reader gives `unique_unidentified` or `unique:<nome>` based on confidence. An adjacent drop or the cursor changes
the crop between baseline and return. With key matching, this change became loot (40 Div in a map without drops in the
reproduction). The diff matches pieces by outline (or position if the outline changed) before comparing keys.
"""

import numpy as np

from test_late_read import GH, GW, open_engine
from test_runs import HIDEOUT, at, go
from truediv import base_choice
from truediv.contracts import UNIDENTIFIED_UNIQUE_KEY as UNID, SnapshotResult
from truediv.grid_shapes import Footprint
from truediv.loot_diff import Spot, held
from truediv.read_quality import Assessment, Quality
from truediv.runs import RunTracker, Stack

MAGE = "unique:Mageblood"
HEAD = "unique:Headhunter"
P = frozenset({(0, 0), (1, 0)})  # 1x2 belt in the corner: rows 0-1, column 0
Q = frozenset({(0, 5), (1, 5), (2, 5)})  # another piece, far from P


def _unique(qty=1, value=0.0):
    return Stack(qty, value)


def _map_and_back(t, seed=7, start=0):
    go(t, "MapPit", seed, start, start + 2)
    go(t, *HIDEOUT, start + 60, start + 62)


def test_unidentified_in_base_named_in_the_return_is_not_loot():
    """Baseline with the unnamed unique, return with its name, no drops."""
    t = RunTracker()
    t.snapshot({UNID: _unique(), "chaos": Stack(10, 0.1)}, at(-5), spots=(Spot(P, UNID),))
    _map_and_back(t)
    loot = t.snapshot({MAGE: _unique(value=40.0), "chaos": Stack(10, 0.1)}, at(63), spots=(Spot(P, MAGE),))
    assert loot == {}
    assert t.current.loot == {} and t.current.profit_divine == 0.0 and t.current.missing_segments == 0


def test_named_in_base_unidentified_in_the_return_is_not_a_unique_to_confirm():
    t = RunTracker()
    t.snapshot({MAGE: _unique(value=40.0)}, at(-5), spots=(Spot(P, MAGE),))
    _map_and_back(t)
    assert t.snapshot({UNID: _unique()}, at(63), spots=(Spot(P, UNID),)) == {}
    assert UNID not in t.current.loot


def test_two_different_names_in_the_same_place_are_the_same_piece():
    t = RunTracker()
    t.snapshot({MAGE: _unique(value=40.0)}, at(-5), spots=(Spot(P, MAGE),))
    _map_and_back(t)
    assert t.snapshot({HEAD: _unique(value=20.0)}, at(63), spots=(Spot(P, HEAD),)) == {}


def test_flip_in_one_place_and_a_real_drop_in_another_counts_only_the_drop():
    t = RunTracker()
    t.snapshot({UNID: _unique()}, at(-5), spots=(Spot(P, UNID),))
    _map_and_back(t)
    back = {MAGE: _unique(2, 40.0)}  # the same Mageblood read with a name at P and a new Mageblood at Q
    assert t.snapshot(back, at(63), spots=(Spot(P, MAGE), Spot(Q, MAGE))) == {MAGE: Stack(1, 40.0)}


def test_flip_plus_a_new_unidentified_drop_counts_the_new_one():
    t = RunTracker()
    t.snapshot({MAGE: _unique(value=40.0)}, at(-5), spots=(Spot(P, MAGE),))
    _map_and_back(t)
    back = {UNID: _unique(2)}  # P unnamed now, and a new unnamed unique at Q
    assert t.snapshot(back, at(63), spots=(Spot(P, UNID), Spot(Q, UNID))) == {UNID: Stack(1, 0.0)}


def test_unique_in_a_place_with_no_piece_in_the_base_is_still_loot():
    t = RunTracker()
    t.snapshot({UNID: _unique()}, at(-5), spots=(Spot(P, UNID),))
    _map_and_back(t)
    back = {UNID: _unique(), MAGE: _unique(value=40.0)}
    assert t.snapshot(back, at(63), spots=(Spot(P, UNID), Spot(Q, MAGE))) == {MAGE: Stack(1, 40.0)}


def test_same_corner_with_a_different_outline_is_the_same_piece():
    """An adjacent drop changes the read outline; the top-left corner stays the same."""
    t = RunTracker()
    t.snapshot({UNID: _unique()}, at(-5), spots=(Spot(P, UNID),))
    _map_and_back(t)
    wider = P | {(0, 1), (1, 1)}
    assert t.snapshot({MAGE: _unique(value=40.0)}, at(63), spots=(Spot(wider, MAGE),)) == {}


def test_moved_piece_keeps_the_key_diff():
    """A piece that moved does not match. With no overlapping outline, use the key diff (known limit)."""
    t = RunTracker()
    t.snapshot({UNID: _unique()}, at(-5), spots=(Spot(P, UNID),))
    _map_and_back(t)
    assert t.snapshot({MAGE: _unique(value=40.0)}, at(63), spots=(Spot(Q, MAGE),)) == {MAGE: Stack(1, 40.0)}


def test_moved_unique_with_another_dropped_in_its_place_counts_the_new_drop():
    """Loot calculation review: baseline Mageblood moves from P to Q and an Astramentis drops at P. The Mageblood
    did not disappear (its key lost no units), so P is a different piece. Loot is Astramentis without the invented
    37.5 div from matching the two."""
    astra = "unique:Astramentis"
    t = RunTracker()
    t.snapshot({MAGE: _unique(value=40.0)}, at(-5), spots=(Spot(P, MAGE),))
    _map_and_back(t)
    back = {astra: _unique(value=2.5), MAGE: _unique(value=40.0)}
    assert t.snapshot(back, at(63), spots=(Spot(P, astra), Spot(Q, MAGE))) == {astra: Stack(1, 2.5)}
    assert t.current.profit_divine == 2.5


def test_unique_that_left_with_another_dropped_in_its_place_is_an_accepted_undercount():
    """Accepted conservative limit: Mageblood left the inventory and an Astramentis dropped exactly in its place.
    The key diff cannot distinguish this from a read that changed name, so the Astramentis is not counted."""
    astra = "unique:Astramentis"
    t = RunTracker()
    t.snapshot({MAGE: _unique(value=40.0)}, at(-5), spots=(Spot(P, MAGE),))
    _map_and_back(t)
    assert t.snapshot({astra: _unique(value=2.5)}, at(63), spots=(Spot(P, astra),)) == {}


def test_without_outlines_the_diff_is_by_key_as_before():
    base, back = {UNID: _unique()}, {MAGE: _unique(value=40.0)}
    assert held(base, (), back, (Spot(P, MAGE),)) == (base, back)
    assert held(base, (Spot(P, UNID),), back, ()) == (base, back)


def test_piece_named_by_the_player_between_two_entries_adds_nothing_on_the_second():
    """Entry 1 brings the unnamed unique. The player selects its name on the dashboard (replacing it in map loot).
    On entry 2's return the reader names the same unmoved piece. The map still has just one Mageblood."""
    t = RunTracker()
    t.snapshot({"chaos": Stack(10, 0.1)}, at(-5), spots=())
    _map_and_back(t)
    assert t.snapshot({"chaos": Stack(10, 0.1), UNID: _unique()}, at(63), spots=(Spot(P, UNID),)) == {UNID: _unique()}
    run = t.current
    run.loot = base_choice.swap_entry_loot(run.loot, {UNID: _unique()}, {MAGE: Stack(1, 40.0)})  # the chosen name
    _map_and_back(t, start=100)  # re-entry to the same map
    assert t.snapshot({"chaos": Stack(10, 0.1), MAGE: _unique(value=40.0)}, at(163), spots=(Spot(P, MAGE),)) == {}
    assert run.entries == 2 and run.loot == {MAGE: Stack(1, 40.0)}
    _map_and_back(t, seed=9, start=200)  # the next map does not gain the Mageblood either
    assert t.snapshot({"chaos": Stack(10, 0.1), MAGE: _unique(value=40.0)}, at(263), spots=(Spot(P, MAGE),)) == {}
    assert t.current.seed == 9 and t.current.loot == {}


def test_return_through_the_engine_sends_the_outlines_of_the_read(tmp_path):
    """In the real engine, the read's `_last_value_items` becomes each unique's outline (Footprint is
    column, row, width, height)."""
    engine = open_engine(tmp_path)
    frame = np.full((GH, GW, 3), 20, np.uint8)
    belt = Footprint(0, 0, 1, 2)

    def read(source, extras, key):
        engine._last_value_items = ((belt, key, 1),)
        engine._snapshot(SnapshotResult(), source, extras, 1.0, frame, Assessment(Quality.COMPLETE))

    read("passiva", {UNID: _unique(), "chaos": Stack(10, 0.1)}, UNID)
    go(engine.tracker, "MapPit", 7, 0, 2)
    go(engine.tracker, *HIDEOUT, 60, 62)
    read("volta", {MAGE: _unique(value=40.0), "chaos": Stack(10, 0.1)}, MAGE)
    run = engine.tracker.runs[-1]
    assert MAGE not in run.loot and run.missing_segments == 0
    assert engine.store.history()[0]["loot_divine"] == 0.0
    engine.store.close()


def test_consumed_does_not_list_a_unique_that_only_changed_key():
    t = RunTracker()
    t.snapshot({UNID: _unique(), "exalted": Stack(4, 0.002)}, at(-5), spots=(Spot(P, UNID),))
    _map_and_back(t)
    t.snapshot({MAGE: _unique(value=40.0), "exalted": Stack(4, 0.002)}, at(63), spots=(Spot(P, MAGE),))
    t.snapshot({UNID: _unique(), "exalted": Stack(1, 0.002)}, at(70), spots=(Spot(P, UNID),))
    go(t, "MapIceCave", 9, 100, 102)
    assert t.current.consumed == {"exalted": Stack(3, 0.002)}
