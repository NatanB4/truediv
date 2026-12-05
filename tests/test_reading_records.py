import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone
from importlib.util import find_spec
from threading import Event

import cv2
import numpy as np
import pytest

from truediv.contracts import DetectedItem, SnapshotResult
from truediv.engine_screen import ScreenMixin
from truediv.read_quality import Assessment, Quality
from truediv.reading_record_files import QUOTA_LOCK
from truediv.return_view import Piece
from test_return_saved_first import Back


AT = datetime(2026, 1, 2, 3, 4, tzinfo=timezone(timedelta(hours=-3)))


@pytest.fixture
def records():
    assert find_spec("truediv.reading_records") is not None
    from truediv import reading_records

    return reading_records


def record_entries(folder):
    return {p.name for p in folder.iterdir() if p.name != QUOTA_LOCK}


def reading(records, reason="tooltip_partial"):
    private = r"Z:\fixtures\PrivateWindowsUser\Client.txt"
    payload = {
        "loot_divine": 4, "cost_divine": 1, "profit_divine": 3,
        "loot": [{"name": "Divine Orb", "quantity": 4, "icon": private}],
        "confidence": {"level": "unknown", "reasons": [{"code": reason, "count": 1}, {"code": private}]},
        "account": "PrivateAccount", "character": "PrivateCharacter",
        "chat": "[CHAT] My private chat", "log_line": "Generating level 80 area",
    }
    grid = SnapshotResult(items=[
        DetectedItem(0, 1, "divine", "Divine Orb", 4, .94, None, None, None),
    ])
    cells = [Piece(frozenset({(0, 1)}), "divine", 4), Piece(frozenset({(1, 2), (1, 3)}), "unique", 1)]
    quality = Assessment(Quality.PARTIAL, tooltip=frozenset({(3, 4)}), unreadable=frozenset({(3, 4), (4, 8)}))
    return records.describe(
        area="MapIceCave", seed=123, returned_at=AT, language="ja", resolution=(1920, 1080),
        result=grid, pieces=cells, name={"divine": "Divine Orb", "unique": "Example Unique"}.get,
        quality=quality, reason=reason, base_at=AT - timedelta(minutes=4),
        base_used=reason != "no_base", base_inventory={"divine": 2}, payload=payload,
    )


def test_record_contains_exact_crop_and_allowlisted_reading(tmp_path, records):
    store = records.ReadingRecords(tmp_path / "previews")
    crop = np.arange(50 * 120 * 3, dtype=np.uint8).reshape(50, 120, 3)
    key = store.save(crop, reading(records), started_at=AT).preview
    folder = store.previews / key
    assert {p.name for p in folder.iterdir()} == {"grid.png", "reading.json"}
    assert np.array_equal(cv2.imread(str(folder / "grid.png")), crop)
    raw = (folder / "reading.json").read_text(encoding="utf-8")
    for private in ("client.txt", "privatewindowsuser", "privateaccount", "privatecharacter",
                    "my private chat", "generating level", "z:\\\\fixtures", '"icon"', '"path"'):
        assert private not in raw.lower()
    record = json.loads(raw)
    assert record["version"]
    assert record["language"] == "ja"
    assert record["resolution"] == [1920, 1080]
    assert record["map"] == {"area": "Ice Cave", "seed": 123}
    assert record["returned_at"] == AT.astimezone(UTC).isoformat()
    assert record["items"][0] == {"name": "Divine Orb", "quantity": 4, "confidence": .94, "cells": [[0, 1]]}
    assert record["items"][1]["cells"] == [[1, 2], [1, 3]]
    assert record["excluded_cells"] == {"tooltip": [[3, 4]], "unreadable": [[4, 8]]}
    assert record["base"]["used"] and record["base"]["items"] == [{"name": "Divine Orb", "quantity": 2}]
    assert (record["loot"]["divine"], record["cost_divine"], record["profit_divine"]) == (4, 1, 3)
    assert record["warnings"][0]["code"] == "tooltip_partial"
    assert record["warnings"][0]["text"]
    assert records.ReadingRecords(store.previews).for_map(AT.isoformat(), 123) == [key]
    assert records.ReadingRecords(store.previews).for_map(AT.isoformat(), 124) == []


def test_saved_reading_does_not_repeat_no_base_warning(tmp_path, records):
    store = records.ReadingRecords(tmp_path / "previews")
    key = store.save(np.zeros((50, 120, 3), dtype=np.uint8), reading(records, "no_base"), started_at=AT).preview
    saved = json.loads((store.previews / key / "reading.json").read_text(encoding="utf-8"))
    assert [warning["code"] for warning in saved["warnings"]].count("no_base") == 1


def test_developer_mode_is_opt_in_and_applies_both_retention_limits(tmp_path, monkeypatch, records):
    assert records.developer_folder({}) is None
    assert records.developer_folder({"TRUEDIV_DEV_RECORDS": "  "}) is None
    assert records.developer_folder({"TRUEDIV_DEV_RECORDS": r"\\test-server\readings"}) is None
    dev = records.developer_folder({"TRUEDIV_DEV_RECORDS": str(tmp_path / "developer")})
    dev.mkdir()
    unrelated = dev / "keep"
    unrelated.mkdir()
    (unrelated / "grid.png").write_bytes(b"user file")
    similar = dev / ("rr-" + "0" * 32 + "-" + "0" * 32)
    similar.mkdir()
    (similar / "grid.png").write_bytes(b"user file")
    (similar / "reading.json").write_text('{"format": "another app"}', encoding="utf-8")
    store = records.ReadingRecords(tmp_path / "previews", dev)
    monkeypatch.setattr(records, "MAX_RECORDS", 2)
    crop = np.zeros((50, 120, 3), dtype=np.uint8)
    keys = [store.save(crop, {**reading(records), "returned_at": (AT + timedelta(seconds=n)).isoformat()}, started_at=AT).preview
            for n in range(3)]
    assert record_entries(dev) == {"keep", similar.name, *keys[-2:]}
    newest = dev / keys[-1]
    monkeypatch.setattr(records, "MAX_BYTES", sum(p.stat().st_size for p in newest.iterdir()))
    key = store.save(crop, {**reading(records), "returned_at": (AT + timedelta(seconds=3)).isoformat()}, started_at=AT).preview
    assert record_entries(dev) == {"keep", similar.name, key}
    assert record_entries(store.previews) == {key}


def test_shared_developer_store_reserves_quota_until_publication(tmp_path, monkeypatch, records):
    developer = tmp_path / "developer"
    first = records.ReadingRecords(tmp_path / "previews-first", developer)
    second = records.ReadingRecords(tmp_path / "previews-second", developer)
    monkeypatch.setattr(records, "MAX_RECORDS", 1)
    crop = np.zeros((50, 120, 3), dtype=np.uint8)
    sample = reading(records)
    ready, resume = Event(), Event()
    original = records._write

    def pause_first(folder, *args, **kwargs):
        if folder == developer and not ready.is_set():
            ready.set()
            assert resume.wait(10)
        return original(folder, *args, **kwargs)

    monkeypatch.setattr(records, "_write", pause_first)
    with ThreadPoolExecutor(1) as executor:
        future = executor.submit(first.save, crop, sample, started_at=AT)
        try:
            assert ready.wait(10)
            result = second.save(crop, {**sample, "returned_at": (AT + timedelta(seconds=1)).isoformat()}, started_at=AT)
            assert result.preview is not None
        finally:
            resume.set()
        published = future.result().developer
    assert published is not None
    assert [p.name for p in developer.glob("rr-*")] == [published]
    retry = second.save(crop, {**sample, "returned_at": (AT + timedelta(seconds=1)).isoformat()}, started_at=AT)
    assert retry.developer is not None
    assert record_entries(developer) == {retry.developer}


@pytest.mark.parametrize("limit", ["count", "bytes"])
def test_default_previews_evict_from_history_on_write_and_startup(tmp_path, monkeypatch, records, limit):
    store = records.ReadingRecords(tmp_path / "reading-records")
    crop = np.zeros((50, 120, 3), dtype=np.uint8)
    sample = reading(records)
    keys = [store.save(crop, {**sample, "returned_at": (AT + timedelta(seconds=n)).isoformat()}, started_at=AT).preview
            for n in range(3)]
    if limit == "count":
        monkeypatch.setattr(records, "MAX_RECORDS", 1)
    else:
        monkeypatch.setattr(records, "MAX_BYTES", sum(file.stat().st_size for file in (store.previews / keys[-1]).iterdir()))

    reopened = records.ReadingRecords(store.previews)
    assert reopened.for_map(AT.isoformat(), 123) == [keys[-1]]
    assert record_entries(store.previews) == {keys[-1]}
    newest = reopened.save(crop, {**sample, "returned_at": (AT + timedelta(seconds=4)).isoformat(),
                                  "map": {"area": "Ice Cave", "seed": 124}}, started_at=AT).preview
    assert reopened.for_map(AT.isoformat(), 123) == []
    assert reopened.for_map(AT.isoformat(), 124) == [newest]
    assert record_entries(store.previews) == {newest}


@pytest.mark.parametrize("limit", ["count", "bytes"])
@pytest.mark.parametrize("locked", ["removal", "metadata"])
def test_locked_preview_prevents_new_previews_from_exceeding_quota(tmp_path, monkeypatch, records, limit, locked):
    store = records.ReadingRecords(tmp_path / "reading-records")
    crop = np.zeros((50, 120, 3), dtype=np.uint8)
    sample = reading(records)
    first = store.save(crop, sample, started_at=AT).preview
    folder = store.previews / first
    if limit == "count":
        monkeypatch.setattr(records, "MAX_RECORDS", 1)
    else:
        monkeypatch.setattr(records, "MAX_BYTES", sum(p.stat().st_size for p in folder.iterdir()))
    helper = "_remove" if locked == "removal" else "_own_record"
    original = getattr(records, helper)

    def permission(path, **kwargs):
        if path == folder:
            raise PermissionError("Synthetic sharing violation")
        return original(path, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(records, helper, permission)
        for n in range(1, 4):
            with pytest.raises(OSError):
                store.save(crop, {**sample, "returned_at": (AT + timedelta(seconds=n)).isoformat()}, started_at=AT)
            assert record_entries(store.previews) == {first}
            assert store.for_map(AT.isoformat(), 123) == [first]
    newest = store.save(crop, {**sample, "returned_at": (AT + timedelta(seconds=5)).isoformat()}, started_at=AT).preview
    assert store.for_map(AT.isoformat(), 123) == [newest]


def test_preview_destination_that_resolves_to_a_network_share_is_refused(tmp_path, monkeypatch, records):
    alias = tmp_path / "app-data-alias"
    alias.mkdir()
    previews = alias / "data" / "reading-records"
    path_type = type(previews)
    resolve = path_type.resolve
    lstat = path_type.lstat

    def probe(path, *args, **kwargs):
        assert not path.is_relative_to(alias) or path == alias, "descended into the redirected directory"
        return lstat(path, *args, **kwargs)

    def redirected(path, *args, **kwargs):
        if path == alias:
            return path_type("//test-server/share")
        return resolve(path, *args, **kwargs)

    monkeypatch.setattr(path_type, "resolve", redirected)
    with monkeypatch.context() as scope:
        scope.setattr(path_type, "lstat", probe)
        store = records.ReadingRecords(previews)
        with pytest.raises(OSError):
            store.save(np.zeros((50, 120, 3), dtype=np.uint8), reading(records), started_at=AT)
    assert not previews.parent.exists()
    assert store.for_map(AT.isoformat(), 123) == []


@pytest.mark.parametrize("limit", ["records", "bytes"])
def test_unverified_legacy_stage_uses_quota_and_is_not_deleted(tmp_path, monkeypatch, records, limit):
    folder = tmp_path / "reading-records"
    stage = folder / (".rr-" + "a" * 32 + ".tmp")
    stage.mkdir(parents=True)
    pixels = stage / "grid.png"
    pixels.write_bytes(b"X" * 4096)
    monkeypatch.setattr(records, "MAX_RECORDS" if limit == "records" else "MAX_BYTES", 1 if limit == "records" else 4096)
    store = records.ReadingRecords(folder)
    with pytest.raises(OSError):
        store.save(np.zeros((50, 120, 3), dtype=np.uint8), reading(records), started_at=AT)
    assert pixels.read_bytes() == b"X" * 4096
    assert record_entries(folder) == {stage.name}


def test_retention_cleans_only_verified_abandoned_stages(tmp_path, monkeypatch, records):
    from truediv import reading_record_files as files

    folder = tmp_path / "reading-records"
    folder.mkdir()
    for pid, verified in [(1234, True), (1235, True), (1236, False)]:
        stage = folder / f".rr-stage-{pid}-{'a' * 32}.tmp"
        stage.mkdir()
        (stage / "grid.png").write_bytes(b"X" * 100)
        if verified:
            owner = stage.with_name(stage.name + ".owner")
            owner.write_text(f"truediv-reading-stage-v1 preview {stage.name}\n", encoding="ascii", newline="\n")
            os.utime(owner, (0, 0))
    monkeypatch.setattr(files, "_owner_dead", lambda pid: pid != 1235)
    monkeypatch.setattr(records, "MAX_BYTES", 4096)
    store = records.ReadingRecords(folder)
    key = store.save(np.zeros((50, 120, 3), dtype=np.uint8), reading(records), started_at=AT).preview
    assert (folder / key).is_dir()
    assert not list(folder.glob(".rr-stage-1234-*"))
    assert len(list(folder.glob(".rr-stage-1235-*"))) == 2
    assert len(list(folder.glob(".rr-stage-1236-*"))) == 1


@pytest.mark.parametrize("destination", [
    "reports", "reports/archive", "../reports", "reading-records/child", ".",
    pytest.param("reports.", marks=pytest.mark.skipif(os.name != "nt", reason="Win32 path alias")),
])
def test_developer_destination_cannot_overlap_reports_or_previews(tmp_path, records, destination):
    folder = tmp_path / "data"
    reports = folder / "reports"
    reports.mkdir(parents=True)
    store = records.ReadingRecords(folder / "reading-records", folder / destination)
    assert store.developer is None
    key = store.save(np.zeros((50, 120, 3), dtype=np.uint8), reading(records), started_at=AT).preview
    saved = json.loads((store.previews / key / "reading.json").read_bytes())
    assert saved["storage"] == "preview"
    assert list(reports.iterdir()) == []


def test_developer_retention_leaves_a_confirmed_report_in_place(tmp_path, monkeypatch, records):
    store = records.ReadingRecords(tmp_path / "data" / "reading-records", tmp_path / "developer")
    crop = np.zeros((50, 120, 3), dtype=np.uint8)
    read = reading(records)
    first = store.save(crop, read, started_at=AT).preview
    saved = store.developer / first / "reading.json"
    report = json.loads(saved.read_bytes())
    assert report["storage"] == "developer"
    report["storage"] = "report"
    saved.write_text(json.dumps(report, indent=2), encoding="utf-8", newline="\n")
    monkeypatch.setattr(records, "MAX_RECORDS", 1)
    second = store.save(crop, {**read, "returned_at": (AT + timedelta(seconds=1)).isoformat()}, started_at=AT).preview
    assert saved.exists()
    assert record_entries(store.developer) == {first, second}


def test_legacy_developer_records_count_toward_quota_but_are_never_evicted(tmp_path, monkeypatch, records):
    store = records.ReadingRecords(tmp_path / "reading-records", tmp_path / "developer")
    crop = np.zeros((50, 120, 3), dtype=np.uint8)
    read = reading(records)
    first = store.save(crop, read, started_at=AT).preview
    saved = store.developer / first / "reading.json"
    saved.write_text(json.dumps(read, indent=2), encoding="utf-8", newline="\n")
    monkeypatch.setattr(records, "MAX_RECORDS", 1)
    publication = store.save(crop, {**read, "returned_at": (AT + timedelta(seconds=1)).isoformat()}, started_at=AT)
    assert publication.developer is None and publication.errors == (("developer", "OSError"),)
    assert publication.preview in store.for_map(AT.isoformat(), 123)
    assert record_entries(store.developer) == {saved.parent.name}


def test_atomic_record_never_exposes_a_partial_pair(tmp_path, monkeypatch, records):
    store = records.ReadingRecords(tmp_path / "previews")
    real_write = records.write_atomic

    def fail_second(path, data):
        if path.name == "reading.json":
            raise OSError("Disk full")
        real_write(path, data)

    monkeypatch.setattr(records, "write_atomic", fail_second)
    with pytest.raises(OSError, match="Disk full"):
        store.save(np.zeros((50, 120, 3), dtype=np.uint8), reading(records), started_at=AT)
    assert not record_entries(store.previews)
    assert store.for_map(AT.isoformat(), 123) == []


def test_engine_records_the_return_and_links_it_to_the_map(tmp_path, monkeypatch, request):
    developer = tmp_path / "private-parent" / "developer"
    monkeypatch.setenv("TRUEDIV_DEV_RECORDS", str(developer))
    monkeypatch.setenv("TRUEDIV_UI_LANGUAGE", "ja")
    # Back installs its clock after opening the engine. Initialization must not spend the real DB budget.
    monkeypatch.setattr(ScreenMixin, "mono", staticmethod(lambda: 0.0))
    game = Back(tmp_path, monkeypatch)
    request.addfinalizer(game.crash)
    game.engine._read_grid = lambda _frame: (
        SnapshotResult([DetectedItem(0, 1, "chaos", "Chaos Orb", 14, .97, 1.0, 14.0, None)]), {}, 1.0,
    )
    assert game.back() is False
    state = [message for message in game.sent if message["type"] == "state"][-1]
    assert state.get("developer_records") is True
    ids = state["current"]["reading_records"]
    assert len(ids) == 1
    grid = developer / ids[0] / "grid.png"
    assert np.all(cv2.imread(str(grid)) == 20)
    record = json.loads(grid.with_name("reading.json").read_text(encoding="utf-8"))
    assert record["language"] == "ja" and record["items"][0]["quantity"] == 14
    assert record["base"]["used"] and record["loot"]["divine"] == 4.0
    log_line = next(line for line in game.engine.log_path.read_text(encoding="utf-8").splitlines()
                    if "recording readings" in line)
    assert log_line.endswith("developer") and "private-parent" not in log_line
