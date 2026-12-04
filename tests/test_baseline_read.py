"""`state.baseline_read_at`: the first grid read in the session (the mascot's "base do loot" line)."""

from datetime import datetime, timedelta, timezone

from truediv.payloads import baseline_read_at
from truediv.runs import RunTracker, Stack
from tests.test_engine_reset import FakeEngine, play_one_map

LOCAL = timezone(timedelta(hours=-3))
T0 = datetime(2026, 11, 25, 9, 0, tzinfo=LOCAL)


def test_null_until_the_first_read_then_fixed_in_utc():
    tracker = RunTracker()
    assert baseline_read_at(tracker) is None
    tracker.snapshot({"chaos": Stack(10, 0.1)}, T0)
    tracker.snapshot({"chaos": Stack(12, 0.1)}, T0 + timedelta(minutes=2))  # later reads do not change it
    assert baseline_read_at(tracker) == "2026-11-25T12:00:00+00:00"


def test_read_without_timestamp_still_counts():
    tracker = RunTracker()
    tracker.snapshot({"chaos": Stack(10, 0.1)})
    assert baseline_read_at(tracker) is not None


def test_new_session_starts_without_baseline(tmp_path):
    engine = FakeEngine(tmp_path)
    play_one_map(engine.tracker)
    assert baseline_read_at(engine.tracker) is not None
    engine.send(cmd="reset")
    assert baseline_read_at(engine.tracker) is None
