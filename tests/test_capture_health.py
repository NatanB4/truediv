"""Capture health (W1): aggregation of capture_log reasons and the session warnings box."""

from datetime import UTC, datetime, timedelta
import json
import sqlite3

import pytest

from truediv.capture_health import health, read_records, summarize
from truediv.notices import NoticeDesk

T0 = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)


def rec(minutes, trigger="return", quality="complete", reason=None, event=None):
    record = {"at": (T0 + timedelta(minutes=minutes)).isoformat(), "trigger": trigger, "quality": quality, "reason": reason}
    if event:
        record["event"] = event
    return record


LOG = [
    rec(1),
    rec(2, reason="no_base"),
    rec(3, quality="failed", reason="no_focus"),
    rec(4, quality="failed", reason="no_focus"),
    rec(5, trigger="passive", quality="partial", reason="unread_items"),
    rec(6, trigger="passive", event="dirty", reason="map_exit"),  # internal: exclude
    rec(7, trigger="passive", event="base_clean"),
    rec(8),
    rec(9, quality="partial", reason="mouse_over_items"),
]


def test_rate_counts_only_returns_read_completely():
    summary = summarize(LOG)
    assert summary["returns"] == 6 and summary["clean"] == 2
    assert round(summary["rate"], 3) == round(2 / 6, 3)
    assert summary["healthy"] is False


def test_top_reasons_skip_internal_base_events():
    codes = [(r["code"], r["count"]) for r in summarize(LOG)["reasons"]]
    assert codes[0] == ("no_focus", 2)
    assert {code for code, _ in codes} <= {"no_focus", "no_base", "unread_items", "mouse_over_items"}
    assert len(codes) == 3 and "map_exit" not in dict(codes)


def test_window_filters_by_time():
    summary = summarize(LOG, T0 + timedelta(minutes=3), T0 + timedelta(minutes=5))
    assert summary["returns"] == 2 and summary["reasons"][0]["code"] == "no_focus"


def test_healthy_needs_enough_returns():
    assert summarize([rec(i) for i in range(5)])["healthy"] is True
    assert summarize([rec(i) for i in range(4)])["healthy"] is False
    assert summarize([])["rate"] is None


def test_reads_rotated_file_and_skips_bad_lines(tmp_path):
    log = tmp_path / "capture_log.jsonl"
    (tmp_path / "capture_log.jsonl.1").write_text(json.dumps(rec(1)) + "\nnão é json\n", encoding="utf-8")
    log.write_text(json.dumps(rec(2, quality="failed", reason="left_hideout")) + "\n[1, 2]\n", encoding="utf-8")
    assert len(list(read_records(log))) == 2
    result = health(log, T0, None, T0 + timedelta(hours=1))
    assert result["session"]["returns"] == 2 and result["week"]["reasons"][0]["code"] == "left_hideout"


def test_missing_log_is_empty(tmp_path):
    assert health(tmp_path / "nada.jsonl", None, None, T0)["session"]["returns"] == 0


def test_unique_reader_off_explains_the_capture_rate(tmp_path):
    log = tmp_path / "capture_log.jsonl"
    partial = rec(2, quality="partial", reason="unique_reader_off")
    log.write_text("\n".join(map(json.dumps, [rec(1), partial])), encoding="utf-8")

    result = health(log, T0, None, T0 + timedelta(hours=1))
    for summary in result.values():
        assert (summary["returns"], summary["clean"], summary["rate"]) == (2, 1, 0.5)
        assert summary["reasons"] == [{"code": "unique_reader_off", "count": 1, "last_at": partial["at"]}]


# Warnings box
def state(phase, reason=None, minutes=0, return_pending=False):
    return {"phase": phase, "reason": reason, "at": (T0 + timedelta(minutes=minutes)).isoformat(), "return_pending": return_pending}


RUN = ("2026-11-27T09:00:00-03:00", 7)


def runs(missing=1, open_=False, can_rebase=True):
    return {RUN: {"name": "Pit", "missing": missing, "at": T0.isoformat(), "open": open_, "can_rebase": can_rebase}}


@pytest.mark.parametrize(("capture", "waiting", "loot", "want"), [
    pytest.param(state("base", "no_base"), False, 0, ("base", "no_base", "base"), id="single-entry-lost-base"),
    pytest.param(state("base", "no_base"), False, 2, ("base", "no_base", "base"), id="one-entry-lost-of-two"),
    pytest.param(state("failed", "no_focus"), True, 2, ("failed", "no_focus", "after_map"), id="unread-return"),
    pytest.param(state("pending", "tooltip_partial"), False, 1, ("base", "tooltip_partial", None), id="partial-return"),
    pytest.param(state("pending", "blank_cells", return_pending=True), True, 0, ("pending", "blank_cells", "wait"), id="pending-return"),
    pytest.param(state("base", "no_base"), False, 3, ("base", "no_base", "base"), id="manual-base-reset"),
])
def test_notice_visibility_matches_412314d(capture, waiting, loot, want):
    desk = NoticeDesk(sqlite3.connect(":memory:"))
    desk.observe(capture, RUN, 1)
    maps = runs(missing=int(not waiting), open_=waiting, can_rebase=not waiting)
    maps[RUN].update(pending=waiting, loot_divine=loot)

    def shown():
        return [(row["phase"], row["reason"], row["action"]) for row in desk.payload(1, maps, {})["items"]]

    assert shown() == [want]
    if want[0] == "pending":
        desk.observe(state("done", minutes=1), RUN, 1)
        assert shown() == []
    else:
        maps[RUN].update(missing=0, pending=False)
        assert shown() == []
        maps[RUN].update(missing=int(not waiting), pending=waiting)
        assert shown() == [want]


def test_failed_return_stays_until_the_map_gets_a_base():
    desk = NoticeDesk(sqlite3.connect(":memory:"))
    desk.observe(state("failed", "no_focus"), RUN, 1)
    desk.observe(state("failed", "no_focus"), RUN, 1)  # same phase: no duplication
    shown = desk.payload(1, runs(), {})
    assert shown["open"] == 1 and shown["items"][0]["action"] == "base" and shown["items"][0]["run"]["name"] == "Pit"
    assert desk.payload(1, runs(missing=0), {})["open"] == 0


def test_dirty_base_resolves_on_the_next_complete_read():
    desk = NoticeDesk(sqlite3.connect(":memory:"))
    desk.observe(state("pending", "mouse_over_items", 1), RUN, 1)
    item = desk.payload(1, runs(), {})["items"][0]
    assert item["action"] == "wait" and item["run"] is None  # a dirty baseline does not belong to any map
    desk.observe(state("base", None, 2), RUN, 1)
    assert desk.payload(1, runs(), {})["open"] == 0


def test_finished_tooltip_partial_notice_supersedes_waiting_without_offering_rebase():
    for reason in ("tooltip_partial", "tooltip_covered"):
        desk = NoticeDesk(sqlite3.connect(":memory:"))
        desk.observe(state("pending", reason, 1, return_pending=True), RUN, 1)
        desk.observe(state("pending", reason, 2, return_pending=False), RUN, 1)
        items = desk.payload(1, runs(can_rebase=True), {})["items"]
        assert [(item["phase"], item["reason"], item["action"]) for item in items] == [("base", reason, None)]


def test_lost_return_on_base_phase_and_cells_to_label_can_be_dismissed():
    desk = NoticeDesk(sqlite3.connect(":memory:"))
    desk.observe(state("base", "no_base", 1), RUN, 1)
    shown = desk.payload(1, runs(), {RUN: 2})
    assert {i["reason"] for i in shown["items"]} == {"no_base", "unknown_cells"}
    cells = next(i for i in shown["items"] if i["reason"] == "unknown_cells")
    assert cells["action"] == "label" and cells["count"] == 2
    assert desk.dismiss(cells["id"], 1) and desk.dismiss(shown["items"][0]["id"] if shown["items"][0]["reason"] == "no_base" else shown["items"][1]["id"], 1)
    assert desk.payload(1, runs(), {RUN: 2})["open"] == 0


def test_notices_belong_to_their_session_and_bad_ids_are_ignored():
    desk = NoticeDesk(sqlite3.connect(":memory:"))
    desk.observe(state("failed", "left_hideout"), RUN, 1)
    assert desk.payload(2, runs(), {})["open"] == 0
    assert desk.dismiss("cells:sem-seed", 1) is False and desk.dismiss(True, 1) is False


def test_failed_return_still_waiting_for_a_read_stays_open():
    desk = NoticeDesk(sqlite3.connect(":memory:"))
    desk.observe(state("failed", "no_focus"), RUN, 1)
    waiting = {RUN: {"name": "Pit", "missing": 0, "at": T0.isoformat(), "pending": True}}
    assert desk.payload(1, waiting, {})["open"] == 1  # the entry only becomes "no baseline" at the next map


def test_one_notice_per_map_with_the_latest_reason_and_attempts():
    desk = NoticeDesk(sqlite3.connect(":memory:"))
    desk.observe(state("failed", "no_focus", 1), RUN, 1)
    desk.observe(state("failed", "grid_timeout", 2), RUN, 1)
    items = desk.payload(1, runs(), {})["items"]
    assert len(items) == 1 and items[0]["reason"] == "grid_timeout" and items[0]["attempts"] == 2


def test_open_map_has_no_base_button_yet():
    desk = NoticeDesk(sqlite3.connect(":memory:"))
    desk.observe(state("failed", "no_focus"), RUN, 1)
    assert desk.payload(1, runs(open_=True, can_rebase=False), {})["items"][0]["action"] == "after_map"
    assert desk.payload(1, runs(can_rebase=False), {})["items"][0]["action"] is None  # closed, but with no read to choose


def test_v2_database_gets_an_empty_notices_table_and_keeps_everything_else(tmp_path):
    from truediv import db_schema
    from truediv.store import RunStore
    path = tmp_path / "truediv.db"
    store = RunStore(path)
    store.db.execute("INSERT INTO sessions (name, started_at) VALUES ('S', '2026-11-27T09:00:00-03:00')")
    store.db.execute("DROP TABLE notices")  # like a database saved in v2, before the warnings box
    store.db.execute("PRAGMA user_version = 2")
    store.db.commit()
    tables = lambda db: {n: sorted(db.execute(f'SELECT * FROM "{n}"').fetchall(), key=repr) for (n,) in db.execute(  # noqa: E731
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
    before = tables(store.db)
    store.db.close()
    store = RunStore(path)
    after = tables(store.db)
    assert db_schema.version(store.db) == db_schema.SCHEMA_VERSION >= 3
    assert after.pop("notices") == [] and after == before
