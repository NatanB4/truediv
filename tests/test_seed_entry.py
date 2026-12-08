"""Packaged engine entry point (tools/packaging/engine_entry.py): "Reparar dados" while the app is open (recovery M2),
the first-start notice (D12), and two engines at once."""

import json
import sys
from types import SimpleNamespace

import pytest

from test_seed_sync import _seed, engine_entry, seed_sync
from truediv import dev_seed, engine

ENGINE = ("engine", "Client.txt", "--json")


@pytest.fixture
def entry(tmp_path, monkeypatch, capsys):
    """`engine_entry` with a test data folder and seed. `run(modo)` returns the exit code and messages."""
    seed = _seed(tmp_path)
    seed_sync.write_manifest(seed, seed.parent / seed_sync.MANIFEST_NAME)
    for name, value in (("SEED", seed), ("MANIFEST", seed.parent / seed_sync.MANIFEST_NAME), ("DATA", tmp_path / "data"),
                        ("ANNOUNCE_MIN", 2), ("_reconfigure_streams", lambda: None)):
        monkeypatch.setattr(engine_entry, name, value)
    monkeypatch.setattr(dev_seed, "packaged", [])
    locks, said, say = [], [], engine_entry._say
    monkeypatch.setattr(engine_entry.engine_lock, "hold",
                        lambda: locks.append("hold") or SimpleNamespace(release=lambda: locks.append("release")))
    monkeypatch.setattr(engine_entry, "_say", lambda message: (said.append(message["type"]), say(message)))
    monkeypatch.setattr(engine, "main", lambda: locks.append("motor") or print('{"type": "motor subiu"}') or 0)

    def run(*args, user_data_dir=tmp_path):
        if user_data_dir is not None and args[0] in {"repair", "--repair"}:
            args += ("--user-data-dir", str(user_data_dir))
        monkeypatch.setattr(sys, "argv", ["truediv-engine.exe", *args])
        code = engine_entry.main()
        return code, [json.loads(line) for line in capsys.readouterr().out.splitlines()]

    return SimpleNamespace(run=run, seed=seed, data=tmp_path / "data", locks=locks, said=said, patch=monkeypatch.setattr)


def types(lines):
    return [line["type"] for line in lines]


# Recovery M2
def test_repair_mode_prints_the_summary_and_holds_the_lock(entry):
    code, lines = entry.run("repair")
    assert code == 0 and lines[-1]["type"] == "seed_repair" and lines[-1]["copied"] == 3
    assert entry.locks == ["hold", "release"]


@pytest.mark.parametrize("mode", [("repair",), ENGINE])
def test_lock_is_held_while_every_file_is_copied(entry, mode):
    """Releasing the lock earlier would let the engine open and read a partial file."""
    held, real = [], seed_sync.atomic_copy
    entry.patch(seed_sync, "atomic_copy", lambda *args, **kw: held.append(list(entry.locks)) or real(*args, **kw))
    entry.run(*mode)
    assert held and all(locks == ["hold"] for locks in held)
    assert entry.locks[:2] == ["hold", "release"]


@pytest.mark.parametrize("mode", ["repair", "--repair"])
def test_repair_with_the_app_open_refuses_and_touches_nothing(entry, mode):
    """Previously it recopied files underneath the engine while it was reading them."""
    entry.run("repair")
    broken = entry.data / "cache" / "icons" / "a.png"
    broken.write_bytes(b"corrompido")
    entry.patch(engine_entry.engine_lock, "hold", lambda: None)
    code, lines = entry.run(mode)
    assert code == 2 and broken.read_bytes() == b"corrompido"
    assert lines == [{
        "type": "seed_repair", "ok": False,
        "code": "engine.recovery.engine_open", "params": {},
        "message": "Feche o TrueDiv antes (o motor está aberto)."
    }]


def test_repair_releases_the_lock_even_when_it_breaks(entry):
    def broken(*args, **kwargs):
        raise RuntimeError("defeito no reparo")

    entry.patch(seed_sync, "sync_seed", broken)
    with pytest.raises(RuntimeError):
        entry.run("repair")
    assert entry.locks == ["hold", "release"]


# D12: first startup says it is preparing data
def test_first_opening_says_it_is_preparing_before_it_copies(entry):
    seen, real = [], seed_sync.atomic_copy
    entry.patch(seed_sync, "atomic_copy", lambda *args, **kw: seen.append(list(entry.said)) or real(*args, **kw))
    code, lines = entry.run(*ENGINE)
    text = "Preparando os dados pela primeira vez (3 arquivos). Mantenha o TrueDiv aberto."
    assert code == 0 and types(lines) == ["preparing", "log", "preparing", "motor subiu"]
    assert lines[0] == {
        "type": "preparing", "done": False, "first": True, "files": 3,
        "code": "engine.seed.first_time", "params": {"files": 3},
        "message": text
    }
    assert lines[1] == {
        "type": "log", "code": "engine.seed.first_time", "params": {"files": 3},
        "message": text
    }  # today's UI already shows the `log`
    assert lines[2] == {"type": "preparing", "done": True, "files": 3, "failed": 0}
    assert seen == [["preparing", "log"]] * 3  # before copying, rather than afterward


def test_opening_with_everything_in_place_says_nothing(entry):
    entry.run(*ENGINE)
    code, lines = entry.run(*ENGINE)
    assert code == 0 and types(lines) == ["motor subiu"]


def test_new_version_says_it_is_updating(entry):
    entry.run(*ENGINE)
    for name in ("icons/a.png", "catalog.json"):
        path = entry.seed / "cache" / name
        path.write_bytes(path.read_bytes() + b" ")
    seed_sync.write_manifest(entry.seed, engine_entry.MANIFEST)
    code, lines = entry.run(*ENGINE)
    assert code == 0 and lines[0] == {
        "type": "preparing", "done": False, "first": False, "files": 2,
        "code": "engine.seed.updating", "params": {"files": 2},
        "message": "Atualizando os dados do TrueDiv (2 arquivos). Mantenha o TrueDiv aberto."
    }


def test_few_files_are_copied_without_a_warning(entry):
    entry.run(*ENGINE)
    (entry.data / "cache" / "icons" / "a.png").unlink()
    code, lines = entry.run(*ENGINE)
    assert types(lines) == ["motor subiu"] and (entry.data / "cache" / "icons" / "a.png").exists()


def test_seed_that_did_not_copy_is_retold_as_the_first_time_at_the_next_opening(entry):
    real = seed_sync.atomic_copy

    def stuck(source, destination, **kwargs):
        raise PermissionError("preso")

    entry.patch(seed_sync, "atomic_copy", stuck)
    entry.run(*ENGINE)
    entry.patch(seed_sync, "atomic_copy", real)
    code, lines = entry.run(*ENGINE)
    assert lines[0]["first"] is True and lines[2] == {"type": "preparing", "done": True, "files": 3, "failed": 0}


@pytest.mark.parametrize(("free", "full"), [(10, True), (10**12, False)])
def test_seed_that_did_not_copy_is_told_by_the_engine_with_the_right_reason(entry, free, full):
    def no_space(*args, **kwargs):
        raise OSError(28, "No space left on device")

    entry.patch(seed_sync, "atomic_copy", no_space)
    entry.patch(engine_entry.shutil, "disk_usage", lambda path: SimpleNamespace(free=free))
    entry.patch(sys, "frozen", True, raising=False)
    code, lines = entry.run(*ENGINE)
    assert code == 0 and lines[2] == {"type": "preparing", "done": True, "files": 3, "failed": 3}
    text = ("Disco cheio: os dados do TrueDiv não foram preparados por inteiro. Libere espaço no disco e abra de novo."
            if full else "3 arquivos do TrueDiv não foram preparados: alguns itens podem não ser reconhecidos. Abra de novo.")
    assert dev_seed.complete(entry.data / "cache", print) == [(text, True)]  # the engine says it after "Lendo ..."


def test_folder_that_cannot_be_listed_does_not_stop_the_opening(entry):
    def denied(*args):
        raise PermissionError("negado")

    entry.patch(seed_sync, "missing_entries", denied)
    code, lines = entry.run(*ENGINE)
    assert code == 0 and types(lines) == ["motor subiu"] and (entry.data / "cache" / "catalog.json").exists()


# Two engines
def test_second_engine_does_not_touch_the_files_the_first_one_is_reading(entry):
    entry.patch(engine_entry.engine_lock, "hold", lambda: None)
    code, lines = entry.run(*ENGINE)
    assert types(lines) == ["motor subiu"]  # the engine's `main` reports that another is already running
    assert not entry.data.exists()


def test_lock_is_free_again_before_the_engine_takes_it(entry):
    entry.run(*ENGINE)
    assert entry.locks == ["hold", "release", "motor"]


@pytest.mark.parametrize("override_in_program", [False, True])
def test_repair_from_program_folder_never_creates_data_there(entry, tmp_path, monkeypatch, override_in_program):
    program, appdata = tmp_path / "program", tmp_path / "appdata"
    program.mkdir()
    monkeypatch.chdir(program)
    monkeypatch.setenv("APPDATA", str(appdata))
    entry.patch(engine_entry, "_program_folder", lambda: program)
    command = ("repair", "--user-data-dir", str(program / "nested")) if override_in_program else ("repair",)

    code, messages = entry.run(*command, user_data_dir=None)
    assert list(program.iterdir()) == []
    if override_in_program:
        assert code == 2 and messages[-1]["code"] == "engine.recovery.data_folder"
    else:
        assert code == 0 and (appdata / "TrueDiv" / "data" / "cache" / "icons" / "a.png").is_file()


@pytest.mark.parametrize("missing_media", [False, True])
def test_cv2_import_failure_uses_dedicated_exit_only_for_missing_windows_media(entry, monkeypatch, missing_media):
    import ctypes

    def import_failure(name):
        assert name == "cv2"
        raise ImportError("simulated native dependency failure")

    def load_system_dll(name, winmode):
        assert winmode == 0x800
        if name == "mfplat.dll" and missing_media:
            error = OSError("simulated missing DLL")
            error.winerror = 126
            raise error

    entry.patch(engine_entry, "import_module", import_failure)
    monkeypatch.setattr(ctypes, "WinDLL", load_system_dll, raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    if missing_media:
        code, messages = entry.run(*ENGINE)
        assert code == engine_entry.MEDIA_FEATURE_PACK_EXIT and not messages
        assert entry.locks == []
    else:
        with pytest.raises(ImportError, match="simulated native dependency failure"):
            entry.run(*ENGINE)


def test_small_first_seed_copy_still_signals_the_watchdog_without_a_player_warning(entry):
    entry.patch(engine_entry, "ANNOUNCE_MIN", 20)
    code, lines = entry.run(*ENGINE)
    assert code == 0 and types(lines) == ["preparing", "preparing", "motor subiu"]
    assert lines[0] == {"type": "preparing", "done": False, "first": True, "files": 3}
    assert lines[1]["done"] is True
