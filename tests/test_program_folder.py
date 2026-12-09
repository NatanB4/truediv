"""Packaged recovery uses filesystem identity to protect the installation."""

import ctypes
import json
from pathlib import Path, PureWindowsPath
import subprocess
import sys
from types import SimpleNamespace

import pytest

from test_seed_sync import _seed, engine_entry, seed_sync


@pytest.fixture
def program(tmp_path, monkeypatch):
    folder = tmp_path / "TrueDiv Program"
    executable = folder / "resources" / "engine" / "truediv-engine.exe"
    executable.parent.mkdir(parents=True)
    executable.touch()
    seed = _seed(tmp_path)
    manifest = seed.parent / seed_sync.MANIFEST_NAME
    seed_sync.write_manifest(seed, manifest)
    monkeypatch.setattr(engine_entry, "SEED", seed)
    monkeypatch.setattr(engine_entry, "MANIFEST", manifest)
    monkeypatch.setattr(engine_entry.engine_lock, "hold", lambda: SimpleNamespace(release=lambda: None))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(executable))
    monkeypatch.chdir(tmp_path)
    return folder


def _refused(program, capsys, mode, *args):
    assert engine_entry._recovery(mode, list(args)) == 2
    assert json.loads(capsys.readouterr().out)["code"] == "engine.recovery.data_folder"
    assert list(program.iterdir()) == [program / "resources"]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows path aliases")
@pytest.mark.parametrize("alias", ["canonical", "space", "dot", "extended", "junction", "short", "case", "dotdot"])
def test_repair_refuses_program_folder_aliases(program, tmp_path, capsys, alias):
    target = {
        "canonical": str(program), "space": f"{program} ", "dot": f"{program}.",
        "extended": "\\\\?\\" + str(program), "case": str(program).swapcase(),
        "dotdot": str(program / "resources" / ".."),
    }.get(alias)
    if alias == "junction":
        target = str(tmp_path / "junction")
        subprocess.run(["cmd.exe", "/c", "mklink", "/J", target, str(program / "resources")],
                       check=True, stdin=subprocess.DEVNULL, capture_output=True, timeout=10,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    if alias == "short":
        buffer = ctypes.create_unicode_buffer(32768)
        if not ctypes.windll.kernel32.GetShortPathNameW(str(program), buffer, len(buffer)) or "~" not in buffer.value:
            pytest.skip("The test volume has no 8.3 alias for the synthetic program folder")
        target = buffer.value
    _refused(program, capsys, "repair", "--user-data-dir", target)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows administrative share")
@pytest.mark.parametrize("prefix", ["\\\\", "\\\\?\\UNC\\"])
def test_repair_refuses_local_admin_share(program, capsys, prefix):
    share = prefix + "localhost\\" + program.drive[0] + "$" + str(program)[2:]
    if not Path(share).is_dir():
        pytest.skip("The synthetic program folder is unreachable through the localhost administrative share")
    _refused(program, capsys, "repair", "--user-data-dir", share)


@pytest.mark.parametrize("prefix", ["\\\\", "\\\\?\\UNC\\"])
def test_normalize_local_admin_share_without_a_network_access(prefix):
    assert engine_entry._windows_path(PureWindowsPath(prefix + r"localhost\C$\TrueDiv .\data")) == PureWindowsPath(
        r"C:\TrueDiv\data")


def test_recovery_refuses_relative_user_folder_and_db_in_program(program, capsys):
    _refused(program, capsys, "repair", "--user-data-dir", program.name)
    _refused(program, capsys, "db-status", "--db", str(program / "data" / "truediv.db"))


@pytest.mark.parametrize("exists", [False, True])
def test_repair_accepts_outside_program_folder(program, capsys, exists):
    outside = program.with_name(program.name + " Data") / "profile"
    if exists:
        outside.mkdir(parents=True)
    assert engine_entry._recovery("repair", ["--user-data-dir", str(outside)]) == 0
    assert json.loads(capsys.readouterr().out)["copied"] == 3
    assert (outside / "data" / "cache" / "icons" / "a.png").is_file()
    assert list(program.iterdir()) == [program / "resources"]
