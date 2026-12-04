"""F10: blind evaluation captures are protected by default, and nothing is deleted without confirmation (retention + DataMixin)."""

from datetime import UTC, datetime, timedelta

from tests.test_support_data import NOW, capture, seed_session
from truediv import retention
from truediv.engine_data import DataMixin
from truediv.store import RunStore


def test_protection_is_on_unless_the_player_turned_it_off():
    assert retention.is_protected(None) and retention.is_protected("1") and retention.is_protected("x")
    assert not retention.is_protected("0")


def test_protected_retention_deletes_nothing(tmp_path):
    folder = tmp_path / "live"
    folder.mkdir()
    old = capture(folder, NOW - timedelta(days=20), 1)
    assert retention.prune_captures(folder, 7, NOW, protect=True) == 0 and old.exists()
    assert retention.prune_captures(folder, 7, NOW, protect=False) == 1 and not old.exists()


def test_protected_session_delete_keeps_the_captures(tmp_path):
    store, sessions, gone, crops, captures, image, mine, other_seed, other_map = seed_session(tmp_path)
    preview = retention.forget_preview(store.db, gone, crops, captures, protect=True)
    assert preview == {"runs": 1, "maps": 1, "crops": 1, "captures": 1, "protected": True}
    result = retention.forget_session(store.db, gone, crops, captures, protect=True)
    assert result["runs"] == 1 and result["captures"] == 0 and result["failed"] == 0
    assert mine.exists(), "a captura da prova cega fica"
    assert not image.exists(), "o recorte do item não lido sai como antes"
    assert gone not in [s["id"] for s in sessions.list()]


def test_preview_counts_pairs_maps_sessions_and_dates(tmp_path):
    store, sessions, gone, crops, captures, image, mine, other_seed, other_map = seed_session(tmp_path)
    capture(captures, retention.capture_files(captures)[0].at, retention.capture_files(captures)[0].seed, "json")
    files = retention.capture_files(captures)
    preview = retention.capture_preview(store.db, captures, None, NOW)
    assert preview["files"] == len(files) == 4
    assert preview["captures"] == 3, "PNG + JSON da mesma volta contam como uma captura"
    assert preview["runs"] == 2 and preview["sessions"] == 2  # seed 99 has no owning run
    assert preview["oldest"] == min(f.at for f in files).isoformat()
    assert preview["newest"] == max(f.at for f in files).isoformat()
    by_age = retention.capture_preview(store.db, captures, 1, NOW)
    assert by_age["captures"] == 1 and by_age["sessions"] == 1  # only the one from the map two days ago
    assert retention.capture_preview(store.db, captures, 0, NOW)["files"] == 0
    assert retention.capture_preview(None, tmp_path / "vazia", None, NOW) == {
        "captures": 0, "files": 0, "runs": 0, "sessions": 0, "oldest": None, "newest": None}


class Data(DataMixin):
    def __init__(self, tmp_path):
        self.store = RunStore(tmp_path / "truediv.db")
        self.out = tmp_path / "live"
        self.out.mkdir()
        self.crops = tmp_path / "crops"
        self.sent = []

    def emit(self, message):
        self.sent.append(message)

    def log(self, *_args, **_kwargs):
        pass


def old_captures(data, count=2):
    at = datetime.now(UTC) - timedelta(days=20)
    return [capture(data.out, at - timedelta(minutes=i), 5) for i in range(count)]


def test_clear_asks_first_and_deletes_only_with_confirm(tmp_path):
    data = Data(tmp_path)
    files = old_captures(data)
    data._data_command("captures_clear", {})
    preview = data.sent[-1]
    assert preview["type"] == "capture_preview" and preview["action"] == "clear"
    assert preview["captures"] == 2 and preview["protected"] is True
    assert all(f.exists() for f in files)
    data._data_command("captures_clear", {"confirm": "true"})  # only the boolean is accepted
    assert all(f.exists() for f in files)
    data._data_command("captures_clear", {"confirm": True, "mark": preview["mark"]})
    assert not any(f.exists() for f in files)


def test_retention_with_protection_saves_without_deleting(tmp_path):
    data = Data(tmp_path)
    files = old_captures(data)
    data._data_command("data_retention_set", {"days": 7})
    assert data.sent[-1]["type"] == "data_usage" and data.sent[-1]["retention_days"] == 7 and data.sent[-1]["protected"] is True
    assert all(f.exists() for f in files)
    data._prune_captures()  # engine startup
    assert all(f.exists() for f in files)


def test_unprotected_retention_and_turning_protection_off_ask_first(tmp_path):
    data = Data(tmp_path)
    files = old_captures(data)
    data._data_command("data_retention_set", {"days": 7})  # protected: save without deleting
    data._data_command("capture_protect_set", {"on": False})
    assert data.sent[-1]["type"] == "capture_preview" and data.sent[-1]["action"] == "unprotect"
    assert data.sent[-1]["days"] == 7 and data.sent[-1]["captures"] == 2
    assert retention.is_protected(data.store.setting(retention.PROTECT_SETTING)) and all(f.exists() for f in files)
    data._data_command("capture_protect_set", {"on": False, "confirm": True, "mark": data.sent[-1]["mark"]})
    assert data.sent[-1]["protected"] is False and not any(f.exists() for f in files)

    more = old_captures(data)
    data._data_command("data_retention_set", {"days": 0})  # keep everything: nothing to delete, save immediately
    assert data.sent[-1]["type"] == "data_usage"
    data._data_command("data_retention_set", {"days": 14})
    assert data.sent[-1]["type"] == "capture_preview" and data.sent[-1]["action"] == "retention"
    assert data.store.setting(retention.RETENTION_SETTING) == "0" and all(f.exists() for f in more)
    data._data_command("data_retention_set", {"days": 14, "confirm": True, "mark": data.sent[-1]["mark"]})
    assert data.sent[-1]["retention_days"] == 14 and not any(f.exists() for f in more)


def _session_with_capture(tmp_path):
    from test_engine_reset import FakeEngine

    from truediv.runs import Run
    from truediv.sessions import SessionStore

    class Engine(FakeEngine, DataMixin):
        pass

    engine = Engine(tmp_path)
    engine.out, engine.crops = tmp_path / "live", tmp_path / "crops"
    engine.out.mkdir()
    first = engine.session_id
    engine.send(cmd="session_new")
    start = NOW - timedelta(days=3)
    engine.store.save(Run(1, "MapPit", 22, start, start + timedelta(minutes=6)), first)
    shot = capture(engine.out, start + timedelta(minutes=6, seconds=5), 22)
    return engine, first, shot, SessionStore(engine.store)


def test_session_delete_needs_confirm_when_captures_would_go(tmp_path):
    engine, first, shot, sessions = _session_with_capture(tmp_path)
    engine.store.set_setting(retention.PROTECT_SETTING, "0")
    engine.send(cmd="session_delete", id=first)
    preview = [m for m in engine.emitted if m["type"] == "session_forget_preview"][-1]
    assert preview["again"] is True and preview["captures"] == 1 and preview["protected"] is False
    assert sessions.get(first) is not None and shot.exists()
    engine.send(cmd="session_delete", id=first, confirm="true", protected=False)  # only the boolean is accepted
    assert sessions.get(first) is not None and shot.exists()
    engine.send(cmd="session_delete", id=first, confirm=True, protected=True, mark=preview["mark"])  # the confirmation displayed "ficam"
    assert sessions.get(first) is not None and shot.exists(), "proteção mudou no meio: pergunta de novo"
    engine.send(cmd="session_delete", id=first, confirm=True, protected=False, mark=preview["mark"])
    assert sessions.get(first) is None and not shot.exists()


def test_protected_session_delete_without_files_to_go_also_needs_confirm(tmp_path):
    engine, first, shot, sessions = _session_with_capture(tmp_path)
    engine.send(cmd="session_delete", id=first)  # protection enabled with no crops: no files are removed, but the maps are
    assert sessions.get(first) is not None and shot.exists()
    engine.send(cmd="session_delete", id=first, confirm=True, mark=engine._forget_preview(first)["mark"])
    assert sessions.get(first) is None and shot.exists()


def test_removed_notice_has_the_right_plural():
    assert retention.removed_text(1) == "1 arquivo de captura da volta apagado."
    assert retention.removed_text(4) == "4 arquivos de captura da volta apagados."
