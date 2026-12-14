from test_capture import HIDEOUT, MAP, FULL, Clock, Game, _append
from test_engine_capture import A, passive
from test_engine_capture import engine as _engine_fixture

from truediv import engine_capture
from truediv.capture import Outcome, capture_grid
from truediv.capture_health import read_records
from truediv.log_watcher import REPLAY_MAX_BYTES, ClientTail

engine = _engine_fixture


def _return(engine, monkeypatch, tmp_path, during_capture):
    passive(engine, A)
    path = tmp_path / "Client.txt"
    path.touch()
    engine.tail = ClientTail(path)
    _append(path, *MAP, *HIDEOUT)
    arrival = engine.tail.poll()
    for event in engine.tail.drain():
        engine.tracker.feed(event)
    assert arrival is not None and engine.tracker.return_provable
    engine.capture_log_path = tmp_path / "capture_log.jsonl"

    clock = Clock()
    frame = FULL.copy()
    frame[0, 0, 0] = 10
    game = Game(clock, loading=((0, frame),))
    outcomes = []
    changed = False

    def sleep(seconds):
        nonlocal changed
        if game.open and not changed:
            during_capture(path)
            changed = True
        clock.sleep(seconds)

    def capture(desktop, arrival, still, ours):
        result = capture_grid(desktop, arrival, still, ours, clock=clock, sleep=sleep)
        outcomes.append(result.outcome)
        return result

    monkeypatch.setattr(engine_capture, "capture_grid", capture)
    engine._on_arrival(arrival, game)
    return outcomes, list(read_records(engine.capture_log_path))


def test_scene_line_during_stabilization_does_not_end_return_capture(engine, monkeypatch, tmp_path):
    outcomes, _ = _return(
        engine, monkeypatch, tmp_path, lambda path: _append(path, "[SCENE] Set Source [Synthetic scene]"),
    )
    assert outcomes == [Outcome.CAPTURED]
    assert engine.tracker.runs[-1].missing_segments == 0


def test_map_area_line_ends_return_capture_and_logs_only_kind(engine, monkeypatch, tmp_path):
    outcomes, records = _return(engine, monkeypatch, tmp_path, lambda path: _append(path, MAP[0]))
    assert outcomes == [Outcome.LEFT_HIDEOUT]
    failure = next(record for record in records if record.get("outcome") == "LEFT_HIDEOUT")
    assert failure["arrival_ended_by"] == "area_generated"
    assert MAP[0] not in str(records)


def test_rebuild_leaves_return_provable_by_passive_read(engine, monkeypatch, tmp_path):
    def rebuild(path):
        path.write_bytes(b"# synthetic rotated history\n" * (REPLAY_MAX_BYTES // 20))
        _append(path, "[SCENE] Set Source [Synthetic scene]")

    _, records = _return(engine, monkeypatch, tmp_path, rebuild)
    assert all(record.get("reason") != "capture_saw_grid" for record in records)
    assert any(record.get("arrival_ended_by") == "log_rebuild" for record in records)
    assert not any(record.get("reason") == "left_hideout" for record in records)
    passive(engine, A)
    assert engine.tracker.runs[-1].missing_segments == 0
    assert not engine.tracker.pending
