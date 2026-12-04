import json

import numpy as np

from truediv import capture_log
from truediv.capture import Capture, Outcome


def _lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_write_appends_one_json_line_per_attempt(tmp_path):
    path = tmp_path / "data" / "capture_log.jsonl"
    capture = Capture(Outcome.NO_ICONS, None, 2, 1, {"playable": 510.0, "total": 3400.0}, 7)
    capture_log.write({**capture.record(), "items_read": 3, "uncertain_cells": [[0, 1]]}, path)
    capture_log.write({"outcome": Outcome.CAPTURED, "count": np.int64(5), "ratio": np.float32(0.25)}, path)
    first, second = _lines(path)
    assert first["reason"] == "no_icons" and first["blank_cells"] == 7 and first["timings"]["total"] == 3400.0
    assert first["uncertain_cells"] == [[0, 1]] and "logged_at" in first
    assert second == {"logged_at": second["logged_at"], "outcome": "CAPTURED", "count": 5, "ratio": 0.25}


def test_write_drops_images_and_personal_paths(tmp_path):
    path = tmp_path / "capture_log.jsonl"
    capture_log.write({"frame": np.zeros((4, 4, 3), np.uint8), "png": b"\x89PNG",
                       "client_log": r"Z:\Users\fulano\Path of Exile 2\logs\Client.txt",
                       "out": "/fixtures/fulano/live", "base": "Divine Orb"}, path)
    (line,) = _lines(path)
    assert line["frame"] is None and line["png"] is None
    assert line["client_log"] == "<path>" and line["out"] == "<path>" and line["base"] == "Divine Orb"
    assert "fulano" not in path.read_text(encoding="utf-8")


def test_write_rotates_by_size(tmp_path, monkeypatch):
    monkeypatch.setattr(capture_log, "MAX_BYTES", 300)
    path = tmp_path / "capture_log.jsonl"
    for i in range(10):
        capture_log.write({"attempt": i, "pad": "x" * 40}, path)
    backup = path.with_name("capture_log.jsonl.1")
    assert backup.exists() and path.stat().st_size <= 300
    assert _lines(path)[-1]["attempt"] == 9
    assert sorted(p.name for p in tmp_path.iterdir()) == ["capture_log.jsonl", "capture_log.jsonl.1"]


def test_write_never_raises_on_disk_errors(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("", encoding="utf-8")
    capture_log.write({"outcome": "CAPTURED"}, blocker / "capture_log.jsonl")  # the parent is a file
