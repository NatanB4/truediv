"""Delete only what confirmation showed. If anything appears or disappears between preview and `confirm`, delete
nothing and return a new preview. Each rejection checks the entire database and all files."""

from contextlib import closing
from datetime import UTC, datetime, timedelta
import sqlite3

import numpy as np

import pytest

from test_confirm_delete import CAPTURE_COMMANDS, _seeds, _snapshot, _world
from test_engine_reset import FakeEngine
from test_support_data import NOW, capture
from truediv import retention
from truediv.reading_records import PREVIEWS, ReadingRecords
from truediv.runs import Run

MARKS = {"ausente": None, "vazia": "", "outra": "0" * 32, "true": True, "lista": []}
marks = pytest.mark.parametrize("mark", MARKS.values(), ids=MARKS.keys())


def shown(engine, session):
    engine.emitted.clear()
    engine.send(cmd="session_forget_preview", id=session)
    return [m for m in engine.emitted if m["type"] == "session_forget_preview"][-1]


def confirm(engine, session, preview):
    """Confirm what the preview showed and return new previews (none means the session was removed)."""
    engine.emitted.clear()
    engine.send(cmd="session_delete", id=session, confirm=True, protected=preview["protected"], mark=preview.get("mark"))
    return [m for m in engine.emitted if m["type"] == "session_forget_preview"]


def _key(engine, session):
    return engine.store.db.execute("SELECT started_at, seed FROM runs WHERE session_id = ?", (session,)).fetchone()


@pytest.mark.parametrize("protect", [False, True])
def test_session_confirmation_counts_and_removes_only_its_reading_previews(tmp_path, protect):
    engine, (first, _), (second, _) = _world(tmp_path, protect=protect)
    records = engine.reading_records = ReadingRecords(tmp_path / PREVIEWS, tmp_path / "developer")
    crop = np.zeros((50, 120, 3), dtype=np.uint8)

    def save(session, delay):
        start, seed = _key(engine, session)
        at = datetime.fromisoformat(start)
        reading = {"format": "truediv-reading-record-v1", "map": {"seed": seed},
                   "returned_at": (at + timedelta(minutes=delay)).isoformat()}
        return records.save(crop, reading, started_at=at).preview

    first_key = _key(engine, first)
    target = save(first, 5)
    other = save(second, 6)
    preview = shown(engine, first)
    assert preview["previews"] == 1
    extra = save(first, 7)
    again, = confirm(engine, first, preview)
    assert again["previews"] == 2
    assert (records.previews / target).is_dir() and (records.previews / extra).is_dir()
    assert confirm(engine, first, again) == []
    assert not (records.previews / target).exists() and not (records.previews / extra).exists()
    assert (records.previews / other).is_dir() and (records.developer / target).is_dir()
    assert records.for_map(*first_key) == []


@pytest.mark.parametrize("renamed", [False, True])
def test_locked_preview_from_deleted_session_is_visible_and_retried_after_restart(tmp_path, monkeypatch, renamed):
    from truediv import reading_records

    engine, (first, _), _ = _world(tmp_path)
    records = engine.reading_records = ReadingRecords(tmp_path / PREVIEWS)
    started_at, seed = _key(engine, first)
    at = datetime.fromisoformat(started_at)
    key = records.save(np.zeros((50, 120, 3), dtype=np.uint8),
                       {"format": "truediv-reading-record-v1", "map": {"seed": seed}, "returned_at": at.isoformat()}, started_at=at).preview
    folder = records.previews / key
    helper = "_finish_retired" if renamed else "_remove"
    target = reading_records._retired(folder) if renamed else folder
    original = getattr(reading_records, helper)

    def locked(path, *args, **kwargs):
        if path == target:
            raise PermissionError("Synthetic sharing violation")
        return original(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(reading_records, helper, locked)
        assert confirm(engine, first, shown(engine, first)) == []
        assert engine.sessions.get(first) is None
        assert target.is_dir()
        assert engine.reading_previews_pending == 1
        with closing(sqlite3.connect(engine.store.path)) as db:
            restarted = ReadingRecords(records.previews)
            assert retention.retry_preview_deletions(db, restarted) == 1
            assert restarted.for_map(started_at, seed) == []
    with closing(sqlite3.connect(engine.store.path)) as db:
        assert retention.retry_preview_deletions(db, records) == 0
        restarted = ReadingRecords(records.previews)
        assert restarted.for_map(started_at, seed) == []
    assert not target.exists()


def test_session_deletion_queues_preview_already_retired_by_retention(tmp_path, monkeypatch):
    from truediv import reading_records

    engine, (first, _), (second, _) = _world(tmp_path)
    store = engine.reading_records = ReadingRecords(tmp_path / PREVIEWS)
    crop = np.zeros((50, 120, 3), dtype=np.uint8)

    def save(session):
        started_at, seed = _key(engine, session)
        at = datetime.fromisoformat(started_at)
        return store.save(crop, {"map": {"seed": seed}, "returned_at": at.isoformat()}, started_at=at).preview

    key = save(first)
    retired = store.previews / (".rr-retired-" + key.removeprefix("rr-"))
    unlink = type(retired).unlink

    def locked(path, *args, **kwargs):
        if path == retired / "grid.png":
            raise PermissionError("Synthetic sharing violation")
        return unlink(path, *args, **kwargs)

    monkeypatch.setattr(reading_records, "MAX_RECORDS", 1)
    with monkeypatch.context() as patch:
        patch.setattr(type(retired), "unlink", locked)
        with pytest.raises(PermissionError):
            save(second)
        assert (retired / "grid.png").is_file()
        assert store.for_map(*_key(engine, first)) == []
        preview = shown(engine, first)
        assert preview.get("previews", 0) == 1
        assert confirm(engine, first, preview) == []
        assert engine.reading_previews_pending == 1
    assert retention.retry_preview_deletions(engine.store.db, store) == 0
    assert not retired.exists()


@pytest.mark.parametrize("error", [PermissionError, FileNotFoundError])
def test_session_deletion_stops_when_previews_cannot_be_enumerated(tmp_path, monkeypatch, error):
    engine, (first, _), _ = _world(tmp_path)
    store = engine.reading_records = ReadingRecords(tmp_path / PREVIEWS)
    started_at, seed = _key(engine, first)
    at = datetime.fromisoformat(started_at)
    key = store.save(np.zeros((50, 120, 3), dtype=np.uint8),
                     {"map": {"seed": seed}, "returned_at": at.isoformat()}, started_at=at).preview
    lstat = type(store.previews).lstat

    def denied(path, *args, **kwargs):
        if path == store.previews:
            raise error("Synthetic preview folder outage")
        return lstat(path, *args, **kwargs)

    before = _snapshot(engine)
    preview = shown(engine, first)
    with monkeypatch.context() as patch:
        patch.setattr(type(store.previews), "lstat", denied)
        engine.emitted.clear()
        engine.send(cmd="session_forget_preview", id=first)
        assert [msg["type"] for msg in engine.emitted] == ["error"]
        assert confirm(engine, first, preview) == []
        assert any(msg["type"] == "error" for msg in engine.emitted)
        with pytest.raises(error):
            retention.forget_session(engine.store.db, first, engine.crops, engine.out, reading_records=store)
    assert _snapshot(engine) == before
    assert (store.previews / key / "grid.png").is_file()
    assert confirm(engine, first, shown(engine, first)) == []
    assert not (store.previews / key).exists()


def _sql(engine, text, *values):
    engine.store.db.execute(text, values)
    engine.store.db.commit()


def _map(engine, session):
    engine.store.save(Run(7, "MapPit", 77, NOW - timedelta(hours=1), NOW), session)


def _shot(engine, session, ext="png"):
    started_at, seed = _key(engine, session)
    return capture(engine.out, (datetime.fromisoformat(started_at) + timedelta(minutes=3)).astimezone(UTC), seed, ext)


def _pair(engine, session):
    """The missing JSON for a capture already counted in the preview. The count is unchanged, but one more file is deleted."""
    shot = next(f.path for f in retention.capture_files(engine.out) if f.seed == 22)
    shot.with_suffix(".json").write_bytes(b"{}")


def _crop(engine, session):
    crop = engine.crops / "9_9_9.png"
    crop.write_bytes(b"png")
    read = engine.store.db.execute("SELECT id FROM inventory_reads WHERE session_id = ?", (session,)).fetchone()[0]
    engine.quality.add_unknowns(read, _key(engine, session), 1, [(9, 9, 1, str(crop))])


def _cost(engine, session):
    _sql(engine, "UPDATE runs SET cost_json = '{}' WHERE session_id = ?", session)


def _read(engine, session):
    engine.quality.add_read(NOW, "volta", session, {})


def _label(engine, session):
    _sql(engine, "UPDATE unknown_cells SET status = 'labeled', item_id = 'chaos' WHERE run_seed = 22")


def _pick(engine, session):
    _sql(engine, "INSERT INTO unique_picks (run_started_at, run_seed) VALUES (?, ?)", *_key(engine, session))


def _notice(engine, session):
    _sql(engine, "INSERT INTO notices (key, session_id, at, phase, reason) VALUES ('k', ?, 'x', 'failed', 'r')", session)


def _shot_gone(engine, session):
    next(f.path for f in retention.capture_files(engine.out) if f.seed == 22).unlink()


def _map_gone(engine, session):
    _sql(engine, "DELETE FROM runs WHERE session_id = ?", session)


CHANGES = {"mapa": _map, "captura": _shot, "par da captura": _pair, "recorte": _crop, "custo": _cost, "leitura": _read,
           "rótulo": _label, "único": _pick, "aviso": _notice, "captura some": _shot_gone, "mapa some": _map_gone}


@pytest.mark.parametrize("active", [False, True])
@pytest.mark.parametrize("protect", [False, True])
@pytest.mark.parametrize("change", CHANGES.values(), ids=CHANGES.keys())
def test_session_that_changed_after_the_preview_stays_and_asks_again(tmp_path, change, protect, active):
    engine, (first, _), _ = _world(tmp_path, protect=protect)
    if active:
        engine.send(cmd="session_activate", id=first)
    preview = shown(engine, first)
    change(engine, first)
    engine.tracker.runs = [] if change is _map_gone else engine.tracker.runs
    before, tracker = _snapshot(engine), engine.tracker
    (again,) = confirm(engine, first, preview)
    assert _snapshot(engine) == before and engine.tracker is tracker
    assert again["again"] is True and again["mark"] != preview["mark"]
    assert not any(m["type"] == "notice" for m in engine.emitted)
    assert confirm(engine, first, again) == [], "com o que a prévia nova mostrou, a exclusão vale"
    assert engine.sessions.get(first) is None
    (tables, files), (left, files_left) = before, _snapshot(engine)
    gone = {name: len([row for row in rows if row not in left[name]]) for name, rows in tables.items()}
    lost = {path for path in files if path not in files_left}
    assert (gone["runs"], gone["unknown_cells"]) == (again["maps"], again["crops"])
    assert len({p.with_suffix("") for p in lost if p.parent == engine.out}) == (0 if protect else again["captures"])


@marks
@pytest.mark.parametrize("images", [False, True])
def test_confirm_without_the_mark_shown_deletes_nothing(tmp_path, mark, images):
    engine, (first, _), _ = _world(tmp_path, images)
    before = _snapshot(engine)
    engine.send(cmd="session_delete", id=first, confirm=True, protected=False, **({} if mark is None else {"mark": mark}))
    assert _snapshot(engine) == before
    assert [m["again"] for m in engine.emitted if m["type"] == "session_forget_preview"] == [True]


def test_mark_of_one_session_is_not_the_mark_of_the_other(tmp_path):
    engine, (first, _), (second, _) = _world(tmp_path, images=False)
    preview = shown(engine, first)
    before = _snapshot(engine)
    assert [m["id"] for m in confirm(engine, second, preview)] == [second] and _snapshot(engine) == before
    assert confirm(engine, first, preview) == [] and _seeds(engine, second) == [33]


def test_mark_of_the_open_map_survives_its_clock(tmp_path):
    """An open map keeps rewriting its time. This does not change what will be removed, so confirmation still applies."""
    engine, (first, _), _ = _world(tmp_path)
    _sql(engine, "UPDATE runs SET ended_at = NULL WHERE session_id = ?", first)
    preview = shown(engine, first)
    _sql(engine, "UPDATE runs SET map_seconds = map_seconds + 9 WHERE session_id = ?", first)
    assert confirm(engine, first, preview) == [] and engine.sessions.get(first) is None


def test_map_still_in_memory_counts(tmp_path):
    engine, _, _ = _world(tmp_path)
    preview = shown(engine, engine.session_id)
    engine.tracker.runs.append(Run(9, "MapPit", 99, NOW, None))
    before = _snapshot(engine)
    (again,) = confirm(engine, engine.session_id, preview)
    assert (preview["maps"], again["maps"]) == (0, 1) and _snapshot(engine) == before and engine.tracker.runs


def test_map_waiting_for_the_database_counts_in_its_session(tmp_path):
    engine, (first, _), (second, _) = _world(tmp_path, images=False)
    engine._unsaved = {"k": (Run(9, "MapPit", 99, NOW, None), first)}
    assert (shown(engine, first)["maps"], shown(engine, second)["maps"]) == (2, 1)


def test_change_between_the_check_and_the_lock_deletes_nothing(tmp_path, monkeypatch):
    engine, (first, _), _ = _world(tmp_path)
    preview, look, calls = shown(engine, first), engine._forget_preview, []

    def late(session):
        found = look(session)
        if not calls:
            _map(engine, session)
        calls.append(session)
        return found

    monkeypatch.setattr(engine, "_forget_preview", late)
    (again,) = confirm(engine, first, preview)
    assert again["maps"] == 2 and sorted(_seeds(engine, first)) == [22, 77] and len(list(engine.crops.iterdir())) == 2


def test_list_is_made_with_the_write_lock_held(tmp_path, monkeypatch):
    engine, (first, _), _ = _world(tmp_path)
    other, make, refused = sqlite3.connect(engine.store.path, timeout=0), retention.session_targets, []

    def targets(db, *args, **kwargs):
        if db.in_transaction:
            with pytest.raises(sqlite3.OperationalError):
                other.execute("UPDATE runs SET seed = seed")
            refused.append(1)
        return make(db, *args, **kwargs)

    preview = shown(engine, first)
    monkeypatch.setattr(retention, "session_targets", targets)
    assert confirm(engine, first, preview) == [] and refused == [1]
    other.close()


def test_capture_that_arrives_while_deleting_stays(tmp_path, monkeypatch):
    engine, (first, gone), _ = _world(tmp_path)
    preview, remove, late = shown(engine, first), retention._remove, []

    def slow(paths):
        if not late:
            late.append(capture(engine.out, NOW - timedelta(hours=400) + timedelta(minutes=2), 22))
        return remove(paths)

    monkeypatch.setattr(retention, "_remove", slow)
    assert confirm(engine, first, preview) == []
    assert late[0].exists() and not any(path.exists() for path in gone)


def test_orphan_cell_is_counted_and_leaves_with_its_crop(tmp_path):
    """Cell from a map that no longer exists, found only via the session read: the preview said 0 and the cell was deleted."""
    engine, (first, (crop, _)), (_, (kept, _)) = _world(tmp_path)
    _map_gone(engine, first)
    preview = shown(engine, first)
    assert (preview["maps"], preview["crops"]) == (0, 1)
    assert confirm(engine, first, preview) == []
    assert not crop.exists() and kept.exists()
    assert [r[0] for r in engine.store.db.execute("SELECT run_seed FROM unknown_cells")] == [33]


def test_cell_of_another_session_with_the_wrong_read_stays(tmp_path):
    engine, (first, _), (_, (kept, _)) = _world(tmp_path)
    read = engine.store.db.execute("SELECT id FROM inventory_reads WHERE session_id = ?", (first,)).fetchone()[0]
    _sql(engine, "UPDATE unknown_cells SET read_id = ? WHERE run_seed = 33", read)
    preview = shown(engine, first)
    assert preview["crops"] == 1 and confirm(engine, first, preview) == []
    assert kept.exists() and engine.store.db.execute("SELECT COUNT(*) FROM unknown_cells").fetchone()[0] == 1


def test_engine_without_the_images_part_deletes_nothing(tmp_path):
    engine = FakeEngine(tmp_path)
    first = engine.session_id
    engine.store.save(Run(1, "MapPit", 22, NOW, NOW + timedelta(minutes=6)), first)
    for mark in ({}, {"mark": None}, {"mark": ""}):
        engine.emitted.clear()
        engine.send(cmd="session_delete", id=first, confirm=True, protected=False, **mark)
        assert "session_forget_preview" in [m["type"] for m in engine.emitted], "pergunta de novo, sem erro"
    assert _seeds(engine, first) == [22]


def test_mark_of_an_empty_session_does_not_delete_another_empty_one(tmp_path):
    """Two cells without any map have the same content. Only the ID distinguishes their markers."""
    engine, *_ = _world(tmp_path, images=False)
    one, other = (engine.sessions.create(name, NOW) for name in ("vazia 1", "vazia 2"))
    preview = shown(engine, one)
    assert [m["id"] for m in confirm(engine, other, preview)] == [other]
    assert confirm(engine, one, preview) == []
    assert {s["id"] for s in engine.sessions.list()} >= {other}


# Captures: cleanup, retention, and disabling protection.
capture_commands = pytest.mark.parametrize("command", CAPTURE_COMMANDS)


def _captures(tmp_path, command):
    engine, _, _ = _world(tmp_path, protect=command == "capture_protect_set")
    if command == "capture_protect_set":
        engine.store.set_setting(retention.RETENTION_SETTING, "7")
    return engine, CAPTURE_COMMANDS[command]


def ask(engine, command, **fields):
    engine.emitted.clear()
    engine.send(cmd=command, **fields)
    return [m for m in engine.emitted if m["type"] == "capture_preview"]


@pytest.mark.parametrize("with_captures", [False, True])
def test_clear_captures_counts_and_removes_the_confirmed_reading_previews(tmp_path, with_captures):
    engine, (first, _), _ = _world(tmp_path, protect=True)
    records = engine.reading_records = ReadingRecords(tmp_path / PREVIEWS, tmp_path / "developer")
    started_at, seed = _key(engine, first)
    at = datetime.fromisoformat(started_at)
    if not with_captures:
        for file in retention.capture_files(engine.out):
            file.path.unlink()

    def save(minutes):
        reading = {"map": {"seed": seed}, "returned_at": (at + timedelta(minutes=minutes)).isoformat()}
        return records.save(np.zeros((50, 120, 3), dtype=np.uint8), reading, started_at=at).preview

    one = save(5)
    folder = records.previews / one
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "grid.png").write_bytes(b"confirmed report")
    engine.send(cmd="data_usage")
    usage = engine.emitted[-1]
    assert (usage.get("previews"), usage.get("preview_bytes")) == (1, sum(f.stat().st_size for f in folder.iterdir()))

    (preview,) = ask(engine, "captures_clear")
    assert preview.get("previews") == 1
    two = save(6)
    (again,) = ask(engine, "captures_clear", confirm=True, mark=preview["mark"])
    assert again["previews"] == 2
    assert records.for_map(started_at, seed) == [two, one]
    assert ask(engine, "captures_clear", confirm=True, mark=again["mark"]) == []
    usage = engine.emitted[-1]
    assert (usage["removed"], usage["removed_previews"], usage["previews"], usage["preview_bytes"]) == (
        again["captures"], 2, 0, 0,
    )
    assert not folder.exists() and not (records.previews / two).exists()
    assert records.for_map(started_at, seed) == []
    assert (records.developer / one).is_dir() and (records.developer / two).is_dir()
    assert (reports / "grid.png").is_file()


def test_clear_captures_keeps_files_when_preview_folder_is_unavailable(tmp_path):
    engine, _, _ = _world(tmp_path)
    path = tmp_path / PREVIEWS
    engine.reading_records = ReadingRecords(path)
    (preview,) = ask(engine, "captures_clear")
    before = _snapshot(engine)
    path.write_bytes(b"not a directory")

    assert ask(engine, "captures_clear", confirm=True, mark=preview["mark"]) == []
    assert engine.emitted[-1]["code"] == "engine.data.previews_unavailable"
    assert _snapshot(engine) == before


def _old_shot(engine):
    capture(engine.out, NOW - timedelta(days=20), 22)


def _one_gone(engine):
    sorted(engine.out.iterdir())[0].unlink()


def _one_for_another(engine):
    _one_gone(engine)
    _old_shot(engine)


FILES = {"aparece": _old_shot, "some": _one_gone, "troca": _one_for_another}


@capture_commands
@pytest.mark.parametrize("change", FILES.values(), ids=FILES.keys())
def test_captures_that_changed_after_the_preview_stay_and_ask_again(tmp_path, command, change):
    engine, fields = _captures(tmp_path, command)
    (preview,) = ask(engine, command, **fields)
    change(engine)
    before = _snapshot(engine)
    (again,) = ask(engine, command, **fields, confirm=True, mark=preview["mark"])
    assert _snapshot(engine) == before and again["mark"] != preview["mark"] and len(engine.emitted) == 1
    assert ask(engine, command, **fields, confirm=True, mark=again["mark"]) == []
    usage = engine.emitted[-1]
    assert len(before[1]) - len(_snapshot(engine)[1]) == again["files"]
    assert (usage["type"], usage["removed"]) == ("data_usage", again["captures"])


@capture_commands
@marks
def test_captures_stay_without_the_mark_shown(tmp_path, command, mark):
    engine, fields = _captures(tmp_path, command)
    before = _snapshot(engine)
    sent = {} if mark is None else {"mark": mark}
    assert len(ask(engine, command, **fields, confirm=True, **sent)) == 1 and _snapshot(engine) == before


def test_mark_of_one_capture_action_does_not_confirm_another(tmp_path):
    engine, _ = _captures(tmp_path, "data_retention_set")
    seven, clear = ask(engine, "data_retention_set", days=7)[0]["mark"], ask(engine, "captures_clear")[0]["mark"]
    before = _snapshot(engine)
    assert ask(engine, "data_retention_set", days=7, confirm=True, mark=clear)
    assert ask(engine, "captures_clear", confirm=True, mark=seven)
    assert _snapshot(engine) == before


def test_mark_of_one_retention_does_not_confirm_another(tmp_path):
    engine, _ = _captures(tmp_path, "data_retention_set")  # both captures are over 7 days old; only the other is over 14
    (seven,) = ask(engine, "data_retention_set", days=7)
    for path in list(engine.out.iterdir()):
        path.unlink()
    _old_shot(engine)
    (seven,), (fourteen,) = ask(engine, "data_retention_set", days=7), ask(engine, "data_retention_set", days=14)
    assert seven["captures"] == fourteen["captures"] == 1 and seven["mark"] != fourteen["mark"]


def test_captures_clear_asks_again_when_the_protection_shown_changed(tmp_path):
    engine, _ = _captures(tmp_path, "captures_clear")
    (preview,) = ask(engine, "captures_clear")
    engine.store.set_setting(retention.PROTECT_SETTING, "1")
    before = _snapshot(engine)
    (again,) = ask(engine, "captures_clear", confirm=True, mark=preview["mark"])
    assert again["protected"] is True and _snapshot(engine) == before


@capture_commands
def test_file_that_arrives_after_the_check_stays(tmp_path, monkeypatch, command):
    engine, fields = _captures(tmp_path, command)
    (preview,) = ask(engine, command, **fields)
    remove, late = retention._remove, []

    def slow(paths):
        if not late:
            late.append(capture(engine.out, NOW - timedelta(days=25), 5))
        return remove(paths)

    monkeypatch.setattr(retention, "_remove", slow)
    assert ask(engine, command, **fields, confirm=True, mark=preview["mark"]) == []
    assert list(engine.out.iterdir()) == late and engine.emitted[-1]["removed"] == preview["captures"]


@capture_commands
def test_file_that_vanishes_after_the_check_is_not_counted_as_removed(tmp_path, monkeypatch, command):
    engine, fields = _captures(tmp_path, command)
    (preview,) = ask(engine, command, **fields)
    real = retention.remove_captures

    def race(files):
        files[0].path.unlink()
        return real(files)

    monkeypatch.setattr(retention, "remove_captures", race)
    assert ask(engine, command, **fields, confirm=True, mark=preview["mark"]) == []
    assert engine.emitted[-1]["removed"] == preview["captures"] - 1
