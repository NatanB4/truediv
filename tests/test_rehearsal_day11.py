"""The launch rehearsal runs offline through the dashboard's engine protocol."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module", params=["--without-art", "--with-art"])
def rehearsal(request):
    if not shutil.which("node"):
        pytest.skip("The dashboard IPC bridge needs Node")
    result = subprocess.run(
        [sys.executable, "-m", "tools.rehearsal_day11", request.param],
        cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", timeout=100, check=False,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    assert result.returncode in (0, 1) and result.stdout.strip(), result.stderr
    return request.param, json.loads(result.stdout)


def test_league_replay_and_outage_without_external_services(rehearsal):
    _mode, result = rehearsal
    failures = [case for case in result["checks"] if case["status"] == "failed" and not case["art"]]
    assert not failures, failures
    assert {"league-404", "waiting-notice", "partial-notice", "ok-notice", "outage-503", "disconnected",
            "saved-history", "canceled-load", "death"} <= {
                case["id"] for case in result["checks"] if case["status"] == "passed"
            }


def test_return_captures_use_official_art(rehearsal):
    mode, result = rehearsal
    if mode == "--without-art":
        assert all(case["status"] == "skipped" for case in result["checks"] if case["art"])
        return
    if not result["art"]:
        pytest.skip("Official cached inventory art or digit glyphs missing")
    failures = [case for case in result["checks"] if case["status"] == "failed" and case["art"]]
    assert not failures, failures
    assert {"old-items", "waiting-items", "partial-items", "ok-items", "read-confidence"} <= {
        case["id"] for case in result["checks"] if case["status"] == "passed"
    }
