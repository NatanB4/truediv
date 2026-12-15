from datetime import datetime, timedelta, timezone
from pathlib import Path

from truediv import runs
from truediv.log_watcher import AreaGenerated, AreaLoaded, Death, GameExited
from truediv.runs import Location, RunTracker, Stack

T0 = datetime(2026, 11, 24, 12, 0, tzinfo=timezone.utc)
HIDEOUT = ("HideoutRemidusMonastery_", 1)


def test_run_tracker_module_stays_within_the_project_size_limit():
    source = Path(runs.__file__).read_text(encoding="utf-8")
    assert len(source.splitlines()) <= 400


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def go(tracker, area, seed, start, loaded):
    tracker.feed(AreaGenerated(at(start), area, seed))
    tracker.feed(AreaLoaded(at(loaded), area, seed))


def inv(**items):
    return {key: Stack(qty, 0.1 if key == "chaos" else 1.0) for key, qty in items.items()}


def test_same_hideout_reload_discards_previous_characters_inventory():
    tracker = RunTracker()
    go(tracker, *HIDEOUT, 0, 2)
    tracker.snapshot(inv(divine=1, chaos=10), at(3))
    go(tracker, *HIDEOUT, 4, 6)
    go(tracker, "MapPit", 7, 7, 9)
    go(tracker, *HIDEOUT, 30, 32)
    assert tracker.snapshot(inv(divine=21, exalted=12), at(33)) is None
    assert tracker.current.loot == {} and tracker.current.missing_segments == 1


def test_hideout_reload_prevents_a_passive_return_from_using_the_next_characters_inventory():
    tracker = RunTracker()
    go(tracker, *HIDEOUT, 0, 2)
    tracker.snapshot(inv(divine=1), at(3))
    go(tracker, "MapPit", 7, 4, 6)
    go(tracker, *HIDEOUT, 30, 32)
    assert tracker.pending
    go(tracker, *HIDEOUT, 33, 35)
    assert tracker.snapshot(inv(divine=20), at(36)) is None
    assert tracker.current.loot == {} and tracker.current.missing_segments == 1
    assert tracker.last_inventory_fresh


def test_hideout_trade_visit_cannot_be_counted_as_map_loot():
    tracker = RunTracker()
    go(tracker, *HIDEOUT, 0, 2)
    tracker.snapshot(inv(divine=1), at(3))
    go(tracker, "HideoutShoreline", 2, 4, 6)
    go(tracker, *HIDEOUT, 7, 9)
    go(tracker, "MapPit", 7, 10, 12)
    go(tracker, *HIDEOUT, 30, 32)
    assert tracker.snapshot(inv(divine=32), at(33)) is None
    assert tracker.current.loot == {} and tracker.current.missing_segments == 1


def test_same_seed_is_reentry_and_new_seed_is_new_run():
    t = RunTracker()
    t.snapshot(inv(chaos=10))
    go(t, "MapIceCave", 7, 0, 2)
    go(t, *HIDEOUT, 62, 64)
    assert t.snapshot(inv(chaos=14)) == {"chaos": Stack(4, 0.1)}
    assert t.snapshot(inv()) is None  # put everything in the stash before returning
    go(t, "MapIceCave", 7, 100, 102)
    assert len(t.runs) == 1 and t.current.entries == 2
    t.feed(Death(at(120), "victoriasecrets"))
    go(t, *HIDEOUT, 142, 144)
    assert t.snapshot(inv(chaos=3, divine=1)) == inv(chaos=3, divine=1)
    run = t.current
    assert run.loot == {"chaos": Stack(7, 0.1), "divine": Stack(1, 1.0)}
    assert run.map_seconds == 60 + 40 and run.deaths == 1
    go(t, "MapPit", 9, 200, 203)
    assert len(t.runs) == 2 and t.runs[0].ended_at == at(203)
    assert t.current.area == "MapPit" and t.location is Location.MAP


def test_missing_baseline_marks_run_incomplete_instead_of_counting_inventory():
    t = RunTracker()
    go(t, "MapPit", 9, 0, 2)
    go(t, *HIDEOUT, 30, 32)
    assert t.snapshot(inv(chaos=50)) is None
    assert t.current.loot == {} and t.current.missing_segments == 1


def test_restoring_an_entry_base_does_not_discount_a_missing_segment_below_zero():
    tracker = RunTracker()
    go(tracker, *HIDEOUT, 0, 2)
    tracker.snapshot(inv(chaos=1), at(3))
    go(tracker, "MapPit", 7, 4, 6)
    tracker.feed(GameExited(at(8)))
    run = tracker.runs[-1]
    run.missing_segments = 0  # Exercise a saved base whose unread mark is already absent.

    go(tracker, "MapPit", 7, 10, 12)

    assert tracker.entry_base_restored
    assert run.missing_segments == 0


def test_hideout_snapshots_only_move_baseline():
    t = RunTracker()
    t.snapshot(inv(chaos=5))
    go(t, "MapPit", 9, 0, 2)
    go(t, *HIDEOUT, 30, 32)
    t.snapshot(inv(chaos=8))
    t.snapshot(inv(chaos=8, exalted=2))  # user changed inventory in the Hideout
    assert t.current.loot == {"chaos": Stack(3, 0.1)}


def test_session_stats_count_live_map_time():
    t = RunTracker()
    t.snapshot(inv())
    go(t, "MapPit", 9, 0, 0)
    go(t, *HIDEOUT, 1800, 1802)
    t.snapshot(inv(divine=3))
    stats = t.session_stats(at(3600))
    assert stats["loot_divine"] == 3
    assert stats["rate_map"] == 6 and stats["rate_real"] == 3
    assert t.map_seconds_now(at(3600)) == 1800


def test_confirmed_return_with_no_drops_returns_empty_loot():
    t = RunTracker()
    t.snapshot(inv(chaos=5))
    go(t, "MapPit", 9, 0, 2)
    go(t, *HIDEOUT, 30, 32)
    assert t.snapshot(inv(chaos=5)) == {}
    assert t.snapshot(inv(chaos=5)) is None


def test_display_area_names():
    from truediv.payloads import display_area

    assert display_area("MapIceCave") == "Ice Cave"
    assert display_area("HideoutRemidusMonastery_") == "Hideout"
    assert display_area(None) == ""


def test_hideout_read_between_entries_keeps_baseline_fresh():
    t = RunTracker()
    t.snapshot(inv(chaos=5), at(-10))
    go(t, "MapPit", 9, 0, 2)
    go(t, *HIDEOUT, 30, 32)
    t.snapshot(inv(chaos=8), at(33))  # return capture
    t.snapshot(inv(chaos=8, exalted=2), at(40))  # user changed inventory and the app reread it
    go(t, "MapPit", 9, 50, 52)
    assert t.baseline_fresh and t.baseline_at == at(40)
    go(t, *HIDEOUT, 80, 82)
    t.snapshot(inv(chaos=9, exalted=2), at(83))
    assert t.current.stale_baseline_entries == []
    assert t.current.loot == {"chaos": Stack(4, 0.1)}


def test_complete_return_capture_is_a_fresh_base_for_the_next_entry():
    t = RunTracker()
    t.snapshot(inv(chaos=5))
    go(t, "MapPit", 9, 0, 2)
    go(t, *HIDEOUT, 30, 32)
    t.snapshot(inv(chaos=8))  # only the return capture (complete)
    go(t, "MapPit", 9, 50, 52)
    assert t.baseline_fresh
    go(t, *HIDEOUT, 80, 82)
    t.snapshot(inv(chaos=9))
    go(t, "MapIceCave", 7, 100, 102)
    assert t.runs[0].loot == {"chaos": Stack(4, 0.1)}
    assert t.runs[0].stale_baseline_entries == [] and t.runs[0].missing_segments == 0


def test_baseline_older_than_previous_map_is_never_used():
    t = RunTracker()
    t.snapshot(inv(chaos=5))
    go(t, "MapPit", 9, 0, 2)
    go(t, *HIDEOUT, 30, 32)  # return capture failed: no read
    go(t, "MapIceCave", 7, 50, 52)
    assert not t.baseline_fresh and t.runs[0].missing_segments == 1
    go(t, *HIDEOUT, 80, 82)
    assert t.snapshot(inv(chaos=50)) is None  # no baseline: no diff against the grid from before the Pit
    assert t.current.loot == {} and t.current.missing_segments == 1


def test_first_entry_without_any_read_is_incomplete_not_stale():
    t = RunTracker()
    go(t, "MapPit", 9, 0, 2)
    assert t.current.stale_baseline_entries == []


def test_failed_return_capture_marks_missing_segment_on_next_map_and_close():
    t = RunTracker()
    t.snapshot(inv(chaos=5))
    go(t, "MapPit", 9, 0, 2)
    go(t, *HIDEOUT, 30, 32)  # return capture failed: no snapshot
    go(t, "MapIceCave", 7, 50, 52)
    assert t.runs[0].missing_segments == 1
    go(t, *HIDEOUT, 80, 82)  # another return without capture before closing the session
    t.close_session(at(100))
    assert t.runs[1].missing_segments == 1


def test_passive_read_in_hideout_recovers_failed_return_without_missing_segment():
    t = RunTracker()
    t.snapshot(inv(chaos=5))
    go(t, "MapPit", 9, 0, 2)
    go(t, *HIDEOUT, 30, 32)
    assert t.snapshot(inv(chaos=8)) == {"chaos": Stack(3, 0.1)}
    go(t, "MapIceCave", 7, 50, 52)
    assert t.runs[0].missing_segments == 0
    assert t.runs[0].loot == {"chaos": Stack(3, 0.1)}
