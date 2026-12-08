"""L3: rotated, deleted, or inaccessible Client.txt neither crashes the tail nor loses a transition in progress."""

import os

from truediv.log_watcher import (
    REPLAY_MAX_BYTES, STARTUP_MAX_BYTES, AreaGenerated, AreaLoaded, ClientTail, HideoutArrival, LoginConnecting,
)
from truediv.runs import Location, RunTracker, Stack

PREFIX = "2026/11/23 05:08:09 123794375 2caa22f9 [DEBUG Client 34116] "
MAP = [
    'Generating level 79 area "MapPit" with seed 240446755',
    "[SCENE] Set Source [Pit]",
    "[LOADING SCREEN] (Pit) Duration = 9.65118 seconds",
]
HIDEOUT = [
    'Generating level 65 area "HideoutRemidusMonastery_" with seed 1',
    "[SCENE] Set Source [Saints End Monastery Hideout]",
    "[LOADING SCREEN] (Saints End Monastery Hideout) Duration = 2.50205 seconds",
]
ARRIVAL = HideoutArrival(34116, "MapPit", 240446755)


def _lines(*lines):
    return "".join(f"{PREFIX}{line}\n" for line in lines)


def _append(path, *lines):
    with path.open("a", encoding="utf-8") as stream:
        stream.write(_lines(*lines))


def test_missing_log_at_start_waits_and_then_reads(tmp_path):
    path = tmp_path / "Client.txt"
    tail = ClientTail(path)  # game has not created the log yet: no exception
    assert tail.status == "missing" and tail.poll() is None
    _append(path, *MAP)
    assert tail.poll() is None and tail.status == "reading"
    assert tail.drain() == []  # opening only reconstructs state
    _append(path, *HIDEOUT)
    assert tail.poll() == ARRIVAL


def test_startup_recovers_hideout_beyond_the_normal_replay_window(tmp_path):
    path = tmp_path / "Client.txt"
    _append(path, *MAP, *HIDEOUT, *(["#Synthetic: hello"] * (REPLAY_MAX_BYTES // 50)))
    assert path.stat().st_size > REPLAY_MAX_BYTES
    tail = ClientTail(path)
    assert tail.watcher.loaded and tail.watcher.area == ("HideoutRemidusMonastery_", 1)
    assert tail.poll() is None and tail.drain() == []
    _append(path, *MAP, *HIDEOUT)
    assert tail.poll() == ARRIVAL
    assert [type(event) for event in tail.drain()] == [AreaGenerated, AreaLoaded, AreaGenerated, AreaLoaded]


def test_startup_does_not_look_past_the_history_limit(tmp_path):
    path = tmp_path / "Client.txt"
    path.write_bytes(_lines(*HIDEOUT).encode() + b"x" * STARTUP_MAX_BYTES + b"\n")
    tail = ClientTail(path)
    assert tail.watcher.area is None and tail.drain() == []
    _append(path, *MAP, *HIDEOUT)
    assert tail.poll() == ARRIVAL

def test_login_connection_inside_map_ends_the_entry_without_a_return(tmp_path):
    path = tmp_path / "Client.txt"
    _append(path, *HIDEOUT)
    tail = ClientTail(path)
    tracker = RunTracker()
    tracker.resume(*tail.watcher.area, tail.watcher.loaded_at)
    tracker.snapshot({"divine": Stack(1, 1.0)})
    login = "Connecting to login server at 192.0.2.10:20481"
    _append(path, *MAP, f"#Synthetic: {login}", login, *HIDEOUT)
    assert tail.poll() is None
    events = tail.drain()
    assert [type(event) for event in events] == [AreaGenerated, AreaLoaded, LoginConnecting, AreaGenerated, AreaLoaded]
    for event in events:
        tracker.feed(event)
    assert tracker.location is Location.HIDEOUT and not tracker.pending
    assert not tracker.last_inventory_fresh
    assert tracker.snapshot({"divine": Stack(20, 1.0)}) is None
    assert tracker.runs[0].loot == {} and tracker.runs[0].missing_segments == 1


def test_truncated_log_keeps_transition_in_progress(tmp_path):
    path = tmp_path / "Client.txt"
    _append(path, *(["[SCENE] Set Source [x]"] * 50), *MAP)
    tail = ClientTail(path)
    _append(path, HIDEOUT[0])  # left the map
    assert tail.poll() is None
    path.write_text(_lines(*HIDEOUT[1:]), encoding="utf-8")  # truncated in place, smaller than before
    assert tail.poll() == ARRIVAL  # the Hideout return was retained
    assert [type(e) for e in tail.drain()] == [AreaGenerated, AreaLoaded]


def test_deleted_and_recreated_log_keeps_transition(tmp_path):
    path = tmp_path / "Client.txt"
    _append(path, *MAP, HIDEOUT[0])
    tail = ClientTail(path)
    path.unlink()
    assert tail.poll() is None and tail.status == "missing"  # deleted: wait without crashing
    _append(path, *HIDEOUT[1:])  # recreated
    assert tail.poll() == ARRIVAL and tail.status == "reading"


def test_recreated_log_that_grew_past_old_offset_is_detected(tmp_path):
    """Truncated and rewritten beyond the old offset (same file): the different beginning reveals it."""
    path = tmp_path / "Client.txt"
    _append(path, *MAP, HIDEOUT[0])
    tail = ClientTail(path)
    other = "2026/11/23 06:00:00 1 2caa22f9 [DEBUG Client 34116] "
    with path.open("r+", encoding="utf-8") as stream:
        stream.truncate(0)
        stream.write("".join(f"{other}[SCENE] Set Source [y]\n" for _ in range(20)))
        stream.write(_lines(*HIDEOUT[1:]))
    assert tail.poll() == ARRIVAL


def test_recreated_empty_log_forgets_the_old_files_readiness(tmp_path):
    path = tmp_path / "Client.txt"
    _append(path, *MAP)
    tail = ClientTail(path)
    assert tail.status == "reading" and tail.last_data_at is not None
    path.unlink()
    tail.poll()
    assert tail.status == "missing"
    path.touch()
    tail.poll()
    assert tail.status == "reading" and tail.last_data_at is None
    _append(path, *HIDEOUT)
    tail.poll()
    assert tail.status == "reading" and tail.last_data_at is not None


def test_arrival_survives_temporary_read_error(tmp_path, monkeypatch):
    path = tmp_path / "Client.txt"
    _append(path, *MAP)
    tail = ClientTail(path)
    _append(path, *HIDEOUT)
    arrival = tail.poll()
    assert arrival == ARRIVAL

    def denied(*_args, **_kwargs):
        raise PermissionError("bloqueado pelo antivírus")

    monkeypatch.setattr(type(path), "open", denied)
    assert tail.poll() is arrival  # the ongoing capture does not think it left the Hideout
    assert tail.status == "denied"
    monkeypatch.undo()
    assert tail.poll() is arrival and tail.status == "reading"


def test_large_recreated_log_only_rebuilds_state(tmp_path):
    """File replaced with another large file (old history): reconstruct state without emitting old events."""
    path = tmp_path / "Client.txt"
    _append(path, *MAP)
    tail = ClientTail(path)
    big = path.with_name("old.txt")
    filler = _lines(*(["[SCENE] Set Source [z]"] * (REPLAY_MAX_BYTES // 60 + 10)))
    big.write_text(filler + _lines(*MAP, *HIDEOUT), encoding="utf-8")
    os.replace(big, path)
    assert tail.poll() is None and tail.drain() == []
    _append(path, *MAP, *HIDEOUT)
    assert tail.poll() == ARRIVAL
