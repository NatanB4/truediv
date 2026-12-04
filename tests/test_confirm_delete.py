"""Nothing is deleted without `confirm: true` in the request itself: sessions (with or without images to delete),
strategies, and captures. Every rejection checks the entire database and all files as well as the response."""

from datetime import UTC, timedelta
import json

import pytest

from test_engine_reset import FakeEngine
from test_engine_resilience import _engine as full_engine, _errors
from test_support_data import NOW, capture
from truediv import retention
from truediv.engine_data import DataMixin
from truediv.engine_late import LateReadsMixin
from truediv.engine_loop import LoopMixin
from truediv.quality_store import QualityStore
from truediv.runs import Run, Stack

MISSING = object()
REFUSED = {"ausente": MISSING, "texto": "true", "um": 1, "false": False, "null": None, "lista": [True], "um_real": 1.0}
CAPTURE_COMMANDS = {"captures_clear": {}, "data_retention_set": {"days": 7}, "capture_protect_set": {"on": False}}

refused = pytest.mark.parametrize("confirm", REFUSED.values(), ids=REFUSED.keys())


class Engine(FakeEngine, DataMixin, LateReadsMixin, LoopMixin):
    tail, _shift_saved = None, None


def with_confirm(message, confirm):
    return message if confirm is MISSING else {**message, "confirm": confirm}


def mark(engine, session):
    """The marker that session confirmation would display now."""
    return engine._forget_preview(session)["mark"]


def _add_session(engine, seed, hours, images):
    """A session with one map. With `images`, also include a read with a crop and a return capture."""
    engine.send(cmd="session_new")
    session, start = engine.session_id, NOW - timedelta(hours=hours)
    run = Run(seed, "MapPit", seed, start, start + timedelta(minutes=6), loot={"divine": Stack(1, 1.0)})
    engine.store.save(run, session)
    if not images:
        return session, []
    read = engine.quality.add_read(start + timedelta(minutes=7), "volta", session, {})
    crop = engine.crops / f"{read}_1_1.png"
    crop.write_bytes(b"png")
    engine.quality.add_unknowns(read, (start.isoformat(), seed), 1, [(1, 1, 1, str(crop))])
    return session, [crop, capture(engine.out, (start + timedelta(minutes=6, seconds=5)).astimezone(UTC), seed)]


def _world(tmp_path, images=True, protect=False):
    engine = Engine(tmp_path)
    engine.quality = QualityStore(engine.store.db)
    engine.out, engine.crops = tmp_path / "live", tmp_path / "unknown_cells"
    engine.out.mkdir()
    engine.crops.mkdir()
    engine.store.set_setting(retention.PROTECT_SETTING, "1" if protect else "0")
    first, second = _add_session(engine, 22, 400, images), _add_session(engine, 33, 300, images)
    engine.send(cmd="session_new")  # the active session is a third, empty one
    engine.emitted.clear()
    return engine, first, second


def _snapshot(engine):
    db = engine.store.db
    assert not db.in_transaction
    tables = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
    return ({table: db.execute(f'SELECT * FROM "{table}"').fetchall() for table in tables},
            {path: path.read_bytes() for path in [*engine.out.iterdir(), *engine.crops.iterdir()]})


def _seeds(engine, session):
    return [row[0] for row in engine.store.db.execute("SELECT seed FROM runs WHERE session_id = ?", (session,))]


@pytest.mark.parametrize("protect", [False, True])
@pytest.mark.parametrize("images", [False, True])
@refused
def test_session_stays_without_an_explicit_confirm(tmp_path, confirm, images, protect):
    engine, (first, _), _ = _world(tmp_path, images, protect)
    before = _snapshot(engine)
    engine.send(**with_confirm({"cmd": "session_delete", "id": first, "protected": protect, "mark": mark(engine, first)}, confirm))
    assert _snapshot(engine) == before
    asked = [m for m in engine.emitted if m["type"] == "session_forget_preview"]
    assert asked == [{"type": "session_forget_preview", "id": first, "again": True, "runs": 1, "maps": 1,
                      "crops": int(images), "captures": int(images), "protected": protect, "mark": mark(engine, first)}]
    assert not any(m["type"] == "notice" for m in engine.emitted)


@pytest.mark.parametrize("protect", [False, True])
@pytest.mark.parametrize("shown", ["trocada", "número", "texto", None])
def test_session_with_images_stays_when_the_protection_shown_is_not_the_current_one(tmp_path, shown, protect):
    """Confirmation only applies with the same protection setting, as the exact boolean. With it on, only the crop is removed."""
    engine, (first, _), _ = _world(tmp_path, images=True, protect=protect)
    before = _snapshot(engine)
    sent = {"trocada": not protect, "número": int(protect), "texto": str(protect).lower(), None: None}[shown]
    engine.send(cmd="session_delete", id=first, confirm=True, protected=sent, mark=mark(engine, first))
    assert _snapshot(engine) == before
    assert [m["again"] for m in engine.emitted if m["type"] == "session_forget_preview"] == [True]
    assert not any(m["type"] == "notice" for m in engine.emitted)


@refused
def test_active_session_stays_without_an_explicit_confirm(tmp_path, confirm):
    engine, (first, _), _ = _world(tmp_path, images=False)
    engine.send(cmd="session_activate", id=first)
    before, tracker = _snapshot(engine), engine.tracker
    engine.send(**with_confirm({"cmd": "session_delete", "id": first, "protected": False, "mark": mark(engine, first)}, confirm))
    assert _snapshot(engine) == before and engine.session_id == first and engine.tracker is tracker


@pytest.mark.parametrize("protect", [False, True])
@pytest.mark.parametrize("images", [False, True])
def test_confirmed_delete_takes_one_session_and_leaves_the_other(tmp_path, images, protect):
    engine, (first, gone), (second, kept) = _world(tmp_path, images, protect)
    tables, files = _snapshot(engine)
    engine.send(cmd="session_delete", id=first, confirm=True, protected=protect, mark=mark(engine, first))
    assert _seeds(engine, first) == [] and engine.sessions.get(first) is None
    assert _seeds(engine, second) == [33] and engine.sessions.get(second) is not None
    after, left = _snapshot(engine)
    removed = {table: len(rows) - len(after[table]) for table, rows in tables.items()}
    assert (removed["runs"], removed["sessions"]) == (1, 1)
    assert (removed["inventory_reads"], removed["unknown_cells"]) == (int(images), int(images))
    for table, rows in after.items():
        assert all(row in tables[table] for row in rows), f"{table}: nenhuma linha que fica muda"
    lost = set(gone[:1] if protect else gone)  # with protection on, the capture stays and the crop is removed
    assert set(files) - set(left) == lost and set(kept) <= set(left)
    assert [m["message"] for m in engine.emitted if m["type"] == "notice"] == ["Sessão excluída com os mapas dela."]


def test_confirming_one_session_does_not_confirm_the_next(tmp_path):
    engine, (first, _), (second, _) = _world(tmp_path, images=False)
    engine.send(cmd="session_delete", id=first, confirm=True, protected=False, mark=mark(engine, first))
    before = _snapshot(engine)
    engine.send(cmd="session_delete", id=second, protected=False, mark=mark(engine, second))
    assert _snapshot(engine) == before and _seeds(engine, second) == [33]


def test_engine_without_the_images_part_also_asks(tmp_path):
    engine = FakeEngine(tmp_path)
    first = engine.session_id
    engine.store.save(Run(1, "MapPit", 22, NOW, NOW + timedelta(minutes=6)), first)
    engine.send(cmd="session_delete", id=first)
    assert _seeds(engine, first) == [22]
    assert {"type": "session_forget_preview", "id": first, "again": True} in engine.emitted


@pytest.mark.parametrize("command", CAPTURE_COMMANDS)
@refused
def test_captures_stay_without_an_explicit_confirm(tmp_path, command, confirm):
    engine, _, _ = _world(tmp_path)
    if command == "capture_protect_set":
        engine.store.set_setting(retention.PROTECT_SETTING, "1")
        engine.store.set_setting(retention.RETENTION_SETTING, "7")
    before = _snapshot(engine)
    engine.send(**with_confirm({"cmd": command, **CAPTURE_COMMANDS[command]}, confirm))
    assert _snapshot(engine) == before and engine.emitted[-1]["type"] == "capture_preview"
    engine.send(cmd=command, **CAPTURE_COMMANDS[command], confirm=True, mark=engine.emitted[-1]["mark"])
    assert list(engine.out.iterdir()) == [] and len(list(engine.crops.iterdir())) == 2


def _strategies(engine):
    db = engine.store.db
    assert not db.in_transaction
    return [db.execute(sql).fetchall() for sql in ("SELECT * FROM cost_profiles", "SELECT * FROM settings")]


def _ask(engine, message):
    engine.commands.put(json.loads(json.dumps(message)))
    assert engine._handle_commands() is False


@refused
def test_strategy_stays_without_an_explicit_confirm(tmp_path, confirm):
    engine = full_engine(tmp_path)
    for name in ("A", "B"):
        _ask(engine, {"cmd": "profile_save", "profile": {"name": name, "components": [
            {"kind": "manual", "label": name, "price": 2, "unit": "div", "quantity": 1}]}})
    first, second = [p["id"] for p in engine.store.profiles()]
    _ask(engine, {"cmd": "profile_activate", "id": first})
    before = _strategies(engine)
    engine.emitted.clear()
    _ask(engine, with_confirm({"cmd": "profile_delete", "id": first}, confirm))
    assert _strategies(engine) == before
    assert _errors(engine) == ["A estratégia não foi removida: falta confirmar a exclusão."]
    assert not any(m["type"] == "notice" for m in engine.emitted), "nada diz que a estratégia saiu"
    _ask(engine, {"cmd": "profile_delete", "id": first, "confirm": True})
    assert [p["id"] for p in engine.store.profiles()] == [second], "a outra fica"
    assert engine.store.setting("active_profile") is None
    engine.store.close()
