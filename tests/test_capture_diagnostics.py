"""Capture-log fields from synthetic screenshots and a fake desktop."""

from datetime import UTC, datetime
from types import SimpleNamespace

import numpy as np
import pytest

from truediv import capture, capture_log, capture_status
from truediv.capture_health import read_records
from truediv.log_watcher import HideoutArrival

ARRIVAL = HideoutArrival(42, "MapPit", 7)
FIELDS = {"frames_examined", "frames_grid_visible", "tooltip_seen", "last_frame_grid_visible", "close_reason"}


class Desktop:
    def __init__(self, mode):
        self.mode = mode
        self.now = 0.0
        self.opened = 0.0 if mode == "not_owned" else None
        self.attempt_frames, self.keys = [], []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        if seconds == capture.RETRY_GAP:
            self.attempt_frames.clear()

    def focused_window(self, pid):
        return 1

    def grab_grid(self, window):
        if self.opened is not None and self.mode == "grid_closed" and self.now - self.opened >= 0.2:
            self.opened = None
        level = 30 if self.opened is None else 70 if self.now - self.opened < 0.1 else 90
        self.attempt_frames.append(level)
        return np.full((50, 120, 3), level, np.uint8)

    def toggle(self, pid, window):
        self.keys.append(self.opened is not None)
        if self.mode == "key_blocked" and self.opened is not None:
            return False
        if self.mode not in {"not_attempted", "key_ignored"} or self.mode == "key_ignored" and self.opened is None:
            self.opened = self.now if self.opened is None else None
        return True


@pytest.mark.parametrize(("mode", "keys"), [
    ("grid_closed", [False]), ("key_sent", [False, True]), ("key_ignored", [False, True]),
    ("key_blocked", [False, True]), ("not_attempted", [False]), ("not_owned", []), ("normal", [False, True]),
])
def test_grid_timeout_diagnostics_are_logged_only_on_timeout(mode, keys, tmp_path, monkeypatch):
    desktop = Desktop(mode)
    monkeypatch.setattr(capture, "inventory_is_open", lambda frame: frame[0, 0, 0] != 30)
    monkeypatch.setattr(capture, "tooltip_cells", lambda frame: {(0, 0)} if frame[0, 0, 0] == 70 else set())
    monkeypatch.setattr(capture, "same_picture", lambda *_: mode == "normal")
    monkeypatch.setattr(capture, "art_report", lambda _: SimpleNamespace(ready=True, missing=(), stack_missing=(), busy=0))
    run = capture._Run(desktop, ARRIVAL, lambda: True, desktop.clock, desktop.sleep)
    result = run.capture()
    at = datetime(2026, 12, 15, tzinfo=UTC)
    path = tmp_path / "capture_log.jsonl"
    capture_log.write(capture_status.attempt_record(at, "return", capture=result, reason=result.reason), path)
    record, = read_records(path)
    assert desktop.keys == keys
    if mode == "normal":
        assert result.outcome is capture.Outcome.CAPTURED
        assert FIELDS.isdisjoint(record)
        assert all(isinstance(value, (int, bool, str)) for value in vars(run.diagnostics).values())
    else:
        assert result.outcome is capture.Outcome.GRID_TIMEOUT
        assert FIELDS <= record.keys()
        assert {field: record[field] for field in FIELDS} == {
            "frames_examined": len(desktop.attempt_frames),
            "frames_grid_visible": sum(level != 30 for level in desktop.attempt_frames),
            "tooltip_seen": 70 in desktop.attempt_frames,
            "last_frame_grid_visible": desktop.attempt_frames[-1] != 30,
            "close_reason": "key_sent" if mode == "key_ignored" else mode,
        }
