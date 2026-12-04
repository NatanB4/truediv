"""Demo mode temporary folders: remove those of a dead demo, never those of a live process."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pytest

from truediv import demo_folder
from truediv.demo_folder import DATABASE, GRACE_SECONDS, LOCK, DemoFolder, _signature, sweep

QUIET = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
ROOT = Path(__file__).resolve().parents[1]
WINDOWS = pytest.mark.skipif(sys.platform != "win32", reason="saber se um arquivo está aberto só no Windows")
LATER = time.time() + GRACE_SECONDS + 3600  # all folders in the test are already old


def old_demo(base, tail, *kinds):
    """The folders older demo versions left behind (without the lock)."""
    made = []
    for kind in kinds or ("", "live-", "log-", "cells-"):
        folder = base / f"truediv-demo-{kind}{tail}"
        folder.mkdir()
        made.append(folder)
        name = {"": DATABASE, "live-": "20261130T101010_000001Z_22.png", "log-": "truediv.log", "cells-": "3_2_7.png"}[kind]
        (folder / name).write_bytes(b"x")
    if not kinds or "" in kinds:
        (made[0] / "backups").mkdir()
        (made[0] / "backups" / "truediv-20261130-101010-daily.db").write_bytes(b"x")
    return made


def gone(base, path):
    """Cleanup removes the folder. Antivirus may still hold a file from the process that just died. Retry
    for a few seconds, as the next demo startup would."""
    deadline = time.monotonic() + 20
    while path.exists() and time.monotonic() < deadline:
        sweep(base, LATER)
        time.sleep(0.1)
    return not path.exists()


def names(base):
    return sorted(path.name for path in base.iterdir())


def test_folder_of_this_run_is_removed_on_the_way_out(tmp_path):
    folder = DemoFolder(tmp_path)
    (folder.path / "cells").mkdir()
    (folder.path / DATABASE).write_bytes(b"x")
    assert names(tmp_path) == [folder.path.name] and (folder.path / LOCK).exists()
    folder.close()
    assert names(tmp_path) == []


def test_folder_of_a_living_process_is_never_removed(tmp_path):
    child = subprocess.Popen([sys.executable, "-u", "-c", f"""
import sys; sys.path.insert(0, {str(ROOT)!r})
from pathlib import Path
from truediv.demo_folder import DemoFolder
folder = DemoFolder(Path({str(tmp_path)!r}))
(folder.path / "cells").mkdir()
(folder.path / "cells" / "1_2_3.png").write_bytes(b"recorte do demo vivo")
print(folder.path, flush=True)
sys.stdin.read()
"""], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, creationflags=QUIET)
    try:
        path = Path(child.stdout.readline().strip())
        for _ in range(3):
            assert sweep(tmp_path, LATER) == 0 and (path / LOCK).exists()
            assert (path / "cells" / "1_2_3.png").read_bytes() == b"recorte do demo vivo"  # not even a stray file
        child.kill()
        child.wait(30)
        assert path.exists()  # force-killed
        assert gone(tmp_path, path)
    finally:
        child.kill()
        child.communicate()


def test_folder_of_this_very_process_is_never_removed(tmp_path):
    folder = DemoFolder(tmp_path)
    if sys.platform == "win32":  # on Linux flock is per open file: the test above covers it
        assert sweep(tmp_path, LATER) == 0 and folder.path.exists()
    folder.close()


def test_new_folder_has_time_to_take_its_lock(tmp_path):
    young = tmp_path / "truediv-demo-abcdefgh"
    young.mkdir()
    (young / LOCK).write_bytes(_signature(young))  # not holding the lock yet
    assert sweep(tmp_path, young.stat().st_mtime + GRACE_SECONDS - 1) == 0 and young.exists()
    assert sweep(tmp_path, young.stat().st_mtime + GRACE_SECONDS + 1) == 1


@pytest.mark.parametrize("kinds", [(), ("",), ("live-", "log-", "cells-")])
def test_folders_of_the_old_versions_stay_because_nothing_proves_their_owner_is_dead(tmp_path, kinds):
    """A live old demo leaves `live-`, `log-`, and `cells-` untouched, with no open files. Name and age prove nothing."""
    made = old_demo(tmp_path, "abcdefgh", *kinds)
    before = {path: sorted(p.name for p in path.rglob("*")) for path in made}
    assert sweep(tmp_path, LATER) == 0
    assert {path: sorted(p.name for p in path.rglob("*")) for path in made} == before


CONTENTS = {"copy": {"truediv-20261127-213000-daily.db": b"banco real do jogador"}, "cells": {"12_3_4.png": b"x"},
            "log": {"truediv.log": b"log real"}, "demo": {DATABASE: b"x", "backups/truediv-20261127-213000-pre_restore.db": b"real"}}


@pytest.mark.parametrize("files", CONTENTS.values(), ids=CONTENTS.keys())
@pytest.mark.parametrize("lock", [None, b"", b"1", b"1 TrueDiv demo: truediv-demo-outra000\n", b"1 TrueDiv demo: truediv-demo-abcdefgh",
                                  b"1 TrueDiv demo: truediv-demo-abcdefgh\nmais"])
def test_folder_without_the_signature_of_its_owner_is_never_removed(tmp_path, files, lock):
    """Real backup, crops, or log stored in a folder with the name and files the demo uses."""
    folder = tmp_path / "truediv-demo-abcdefgh"
    for name, data in {**files, **({LOCK: lock} if lock is not None else {})}.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(data)
    assert sweep(tmp_path, LATER) == 0
    assert all((folder / name).read_bytes() == data for name, data in files.items())


def test_copy_of_a_demo_folder_kept_with_another_name_is_not_the_demo_one(tmp_path):
    folder = DemoFolder(tmp_path)
    folder._stream.close()  # as if the owner had died
    copy = tmp_path / "truediv-demo-guardada"[:21]
    assert copy.name != folder.path.name and len(copy.name) == len(folder.path.name)
    shutil.copytree(folder.path, copy)
    assert sweep(tmp_path, LATER) == 1
    assert copy.exists() and not folder.path.exists()


@WINDOWS
def test_free_lock_of_someone_else_and_taken_lock_of_the_owner(tmp_path):
    """The right signature with a held lock belongs to a live process. An unlocked folder without the signature has no owner."""
    alive, foreign = tmp_path / "truediv-demo-vivo0000", tmp_path / "truediv-demo-alheio00"
    for folder, content in ((alive, _signature(alive)), (foreign, b"1 qualquer outra coisa")):
        folder.mkdir()
        (folder / LOCK).write_bytes(content)
    code = ("import msvcrt, sys; f = open(sys.argv[1], 'r+b'); msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1); "
            "print('ok', flush=True); sys.stdin.read()")
    child = subprocess.Popen([sys.executable, "-c", code, str(alive / LOCK)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             creationflags=QUIET)
    try:
        assert child.stdout.readline().strip() == b"ok"
        assert sweep(tmp_path, LATER) == 0 and alive.exists() and foreign.exists()
    finally:
        child.kill()
        child.communicate()
    assert gone(tmp_path, alive) and foreign.exists()


@pytest.mark.parametrize("name", ["truediv-demo-meus-dados", "truediv-demo-ABCDEFGH", "truediv-demo-abc", "truediv-demo-",
                                  "truediv-demo-abcdefgh2", "truediv-demo-live-abcdefgh", "truediv-demo-outro-abcdefgh", "truediv-democracia", "outra"])
def test_folder_with_another_name_is_not_ours(tmp_path, name):
    folder = tmp_path / name
    folder.mkdir()
    (folder / LOCK).write_bytes(_signature(folder))
    assert sweep(tmp_path, LATER) == 0 and (folder / LOCK).exists()


@pytest.mark.parametrize("extra", ["foto.png", "truediv.db", "notas.txt", "backups/meu.db", "live/filme.mp4", "demo.db.bak"])
def test_folder_with_anything_the_demo_does_not_write_stays_whole(tmp_path, extra):
    folder = DemoFolder(tmp_path)
    folder._stream.close()  # as if the owner had died
    target = folder.path / extra
    target.parent.mkdir(exist_ok=True)
    target.write_bytes(b"coisa do jogador")
    assert sweep(tmp_path, LATER) == 0 and target.read_bytes() == b"coisa do jogador"
    assert (folder.path / LOCK).exists()


@WINDOWS
@pytest.mark.parametrize("where", ["folder", "inside"])
def test_junction_is_never_followed(tmp_path, where):
    precious = tmp_path / "dados"
    precious.mkdir()
    (precious / "demo.db").write_bytes(b"precioso")
    if where == "folder":
        link = tmp_path / "truediv-demo-abcdefgh"
    else:
        folder = DemoFolder(tmp_path)
        folder._stream.close()
        link = folder.path / "cells"
    done = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(precious)], capture_output=True, creationflags=QUIET)
    assert done.returncode == 0
    assert demo_folder._candidates(tmp_path, LATER) == []
    assert sweep(tmp_path, LATER) == 0 and (precious / "demo.db").read_bytes() == b"precioso"
    os.rmdir(link)


def test_file_that_is_stuck_stays_for_the_next_time(tmp_path, monkeypatch):
    folder = DemoFolder(tmp_path)
    folder._stream.close()
    monkeypatch.setattr(demo_folder.shutil, "rmtree", lambda path, ignore_errors: None)
    assert sweep(tmp_path, LATER) == 0 and folder.path.exists()


def test_file_in_the_place_of_a_folder_is_left_alone(tmp_path):
    (tmp_path / "truediv-demo-abcdefgh").write_bytes(b"arquivo")
    assert sweep(tmp_path, LATER) == 0 and names(tmp_path) == ["truediv-demo-abcdefgh"]


def test_everything_the_demo_really_writes_is_recognised(tmp_path):
    """The list accepts what the demo actually writes (database, backups, crops, captures, and log), or nothing would be removed."""
    from datetime import UTC, datetime, timedelta

    from truediv import db_backup
    from truediv.demo_data import DemoData
    from truediv.store import RunStore

    folder = DemoFolder(tmp_path)
    store = RunStore(folder.path / DATABASE)
    for days, kind in ((0, "daily"), (3, "pre_migration"), (4, "pre_restore")):
        db_backup.backup(store.db, db_backup.folder_for(store.path), kind, datetime.now() - timedelta(days=days))
    cells = folder.path / "cells"
    cells.mkdir()
    (cells / "12_2_7.png").write_bytes(b"x")
    data = DemoData(cells)
    data.files({"generated_at": datetime.now(UTC).isoformat()})
    store.close()
    folder._stream.close()
    assert len(list(folder.path.rglob("*"))) > 10
    assert sweep(tmp_path, LATER) == 1
