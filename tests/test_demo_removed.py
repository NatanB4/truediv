"""In use, the demo reports how many captures were deleted (`removed`), like the engine. The screen displays the number and focuses it."""

from datetime import UTC, datetime, timedelta

import pytest

from test_support_data import capture
from truediv.demo_data import DemoData


def _demo(tmp_path, protected=False, days=0):
    demo = DemoData.__new__(DemoData)
    demo.captures, demo.crops, demo.days, demo.protected = tmp_path / "live", tmp_path / "crops", days, protected
    demo.captures.mkdir()
    old = datetime.now(UTC) - timedelta(days=20)
    for hours, ext in ((0, "png"), (0, "json"), (1, "png")):  # two captures across three files
        capture(demo.captures, old - timedelta(hours=hours), 5, ext)
    return demo


@pytest.mark.parametrize("command, fields, start", [("captures_clear", {}, {}), ("data_retention_set", {"days": 7}, {}),
                                                    ("capture_protect_set", {"on": False}, {"protected": True, "days": 7})])
def test_usage_says_how_many_captures_left(tmp_path, command, fields, start):
    demo = _demo(tmp_path, **start)
    (preview,) = demo.handle(command, fields, {})
    assert (preview["type"], preview["captures"], preview["files"]) == ("capture_preview", 2, 3)
    usage = demo.handle(command, {**fields, "confirm": True, "mark": preview["mark"]}, {})[-1]
    assert (usage["type"], usage["removed"], usage["removed_files"], usage["captures"]) == ("data_usage", 2, 3, 0)


@pytest.mark.parametrize("command, fields, start", [("data_retention_set", {"days": 7}, {"protected": True}),
                                                    ("data_retention_set", {"days": 0}, {}),
                                                    ("capture_protect_set", {"on": True}, {"days": 7})])
def test_nothing_leaves_when_nothing_was_shown(tmp_path, command, fields, start):
    demo = _demo(tmp_path, **start)
    demo.handle("captures_clear", {}, {})  # preview opened and unconfirmed: does not apply to the next request
    (usage,) = demo.handle(command, fields, {})
    assert (usage["removed"], usage["captures"]) == (0, 3)
