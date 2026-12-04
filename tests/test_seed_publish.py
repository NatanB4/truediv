"""Seed rename waits for whoever still holds the file (tools/packaging/seed_sync.py: _publish)."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
from threading import Timer
from time import sleep

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "packaging"))
import seed_sync  # noqa: E402


@pytest.fixture
def slept(monkeypatch):
    pauses = []
    monkeypatch.setattr(seed_sync, "sleep", pauses.append)
    monkeypatch.setattr(seed_sync, "_patience", [3.0])
    return pauses


@pytest.fixture
def files(tmp_path):
    source = tmp_path / "pacote" / "a.png"
    source.parent.mkdir()
    source.write_bytes(b"novo")
    return source, tmp_path / "data" / "a.png"


def _busy(monkeypatch, name: str, times: int):
    real, left = getattr(os, name), [times]

    def busy(a, b):
        if left[0]:
            left[0] -= 1
            raise PermissionError(13, "em uso")
        return real(a, b)
    monkeypatch.setattr(seed_sync.os, name, busy)


SWAPS = [(True, "replace")] + ([(False, "rename")] if os.name == "nt" else [(False, "link")])


@pytest.mark.parametrize("overwrite, name", SWAPS)
@pytest.mark.parametrize("times", [0, 1, 5])
def test_copy_waits_for_who_still_holds_the_file(monkeypatch, files, slept, overwrite, name, times):
    source, destination = files
    _busy(monkeypatch, name, times)
    seed_sync.atomic_copy(source, destination, overwrite=overwrite)
    assert destination.read_bytes() == b"novo" and len(slept) == times
    assert list(destination.parent.iterdir()) == [destination]


@pytest.mark.parametrize("overwrite, name", SWAPS)
def test_file_held_for_good_is_an_error_without_rest(monkeypatch, files, slept, overwrite, name):
    source, destination = files
    _busy(monkeypatch, name, 99)
    with pytest.raises(PermissionError):
        seed_sync.atomic_copy(source, destination, overwrite=overwrite)
    assert list(destination.parent.iterdir()) == [] and sum(slept) < 1


def test_other_errors_are_not_retried(monkeypatch, files, slept):
    source, destination = files
    calls = []

    def full(a, b):
        calls.append(1)
        raise OSError(28, "disco cheio")
    monkeypatch.setattr(seed_sync.os, "replace", full)
    with pytest.raises(OSError, match="disco cheio"):
        seed_sync.atomic_copy(source, destination)
    assert calls == [1] and slept == []


def test_existing_file_is_not_overwritten_nor_waited_for(files, slept):
    source, destination = files
    destination.parent.mkdir()
    destination.write_bytes(b"do jogador")
    with pytest.raises(FileExistsError):
        seed_sync.atomic_copy(source, destination, overwrite=False)
    assert destination.read_bytes() == b"do jogador" and slept == []


def test_denied_folder_does_not_hang_the_opening(monkeypatch, tmp_path, slept):
    """4,054 files denied permanently: the wait budget is process-wide, rather than per file."""
    source = tmp_path / "a.png"
    source.write_bytes(b"novo")
    _busy(monkeypatch, "replace", 10_000)
    for k in range(300):
        with pytest.raises(PermissionError):
            seed_sync.atomic_copy(source, tmp_path / "data" / f"{k}.png")
    assert 0 < sum(slept) <= 3.0 and list((tmp_path / "data").iterdir()) == []


def test_the_shipped_limit_of_waiting_is_three_seconds_for_the_whole_process(monkeypatch, tmp_path):
    """Use the production value in a freshly loaded module. No other test has spent or changed the budget."""
    spec = importlib.util.spec_from_file_location("seed_sync_shipped", ROOT / "tools/packaging/seed_sync.py")
    shipped = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = shipped  # dataclass looks up the module by name
    try:
        spec.loader.exec_module(shipped)
    finally:
        del sys.modules[spec.name]
    pauses, source = [], tmp_path / "a.png"
    source.write_bytes(b"novo")
    monkeypatch.setattr(shipped, "sleep", pauses.append)

    def denied(a, b):
        raise PermissionError(13, "em uso")
    monkeypatch.setattr(shipped.os, "replace", denied)
    first = None
    for k in range(400):
        with pytest.raises(PermissionError):
            shipped.atomic_copy(source, tmp_path / "data" / f"{k}.png")
        first = first or sum(pauses)
    assert 0.3 <= first <= 1.0  # a single file waits long enough for a dead engine to release it without exhausting the budget
    assert first < sum(pauses) <= 3.0


def test_stamp_that_fails_leaves_no_rest(monkeypatch, tmp_path, slept):
    _busy(monkeypatch, "replace", 10_000)
    (tmp_path / "estado.json").write_bytes(b"antigo")
    with pytest.raises(PermissionError):
        seed_sync._write_json_atomic(tmp_path / "estado.json", {"a": 1})
    assert [p.name for p in tmp_path.iterdir()] == ["estado.json"] and (tmp_path / "estado.json").read_bytes() == b"antigo"


def test_stamp_also_waits(monkeypatch, tmp_path, slept):
    _busy(monkeypatch, "replace", 2)
    seed_sync._write_json_atomic(tmp_path / "estado.json", {"a": 1})
    assert len(slept) == 2 and [p.name for p in tmp_path.iterdir()] == ["estado.json"]


FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@pytest.mark.skipif(os.name != "nt", reason="no Windows o arquivo aberto não troca de nome")
def test_file_still_open_in_another_process_is_waited_for(monkeypatch, files):
    """Real case: another process (e.g. antivirus) holds `.seed-tmp` for 0.3 s during replacement."""
    source, destination = files
    script = "import sys,time; f=open(sys.argv[1],'rb'); print('aberto',flush=True); time.sleep(0.3)"
    monkeypatch.setattr(seed_sync, "_patience", [30.0])
    monkeypatch.setattr(seed_sync, "_PAUSES", (0.1,) * 100)  # a slow machine cannot decide the test
    holders = []

    def copy(src, dst):
        dst.write(src.read())
        dst.flush()
        holders.append(subprocess.Popen([sys.executable, "-c", script, dst.name], stdout=subprocess.PIPE, text=True,
                                        creationflags=FLAGS))
        assert holders[0].stdout.readline().strip() == "aberto"
    try:
        seed_sync.atomic_copy(source, destination, copy=copy)
    finally:
        for holder in holders:
            holder.wait()
            holder.stdout.close()
    assert destination.read_bytes() == b"novo" and list(destination.parent.iterdir()) == [destination]
    assert seed_sync._patience[0] < 30.0  # really waited


# --- two engines at the same time --------------------------------------------------------------------------
def test_each_copy_has_its_own_temporary(monkeypatch, files):
    source, destination = files
    seen, replace = [], os.replace
    monkeypatch.setattr(seed_sync.os, "replace", lambda a, b: seen.append(Path(a)) or replace(a, b))
    for _ in range(20):
        seed_sync.atomic_copy(source, destination)
        seed_sync._write_json_atomic(destination.with_name("estado.json"), {})
    assert len(set(seen)) == 40 and all(p.parent == destination.parent for p in seen)
    assert all(p.name.endswith(seed_sync.TMP_SUFFIX) and f".{os.getpid()}-" in p.name for p in seen)


@pytest.mark.parametrize("size", [1, 60, 61, 250])
def test_temporary_name_fits_whatever_the_size_of_the_name(tmp_path, size):
    tmp = seed_sync._temporary(tmp_path / ("n" * size))
    assert len(tmp.name) <= 120 and tmp.parent == tmp_path and tmp.name.startswith("n" * min(size, 60) + ".")


def test_temporary_of_another_engine_is_never_truncated_nor_removed(monkeypatch, files):
    """Even with a duplicate name, the temporary file is created in exclusive mode."""
    source, destination = files
    other = destination.with_name("de_outro" + seed_sync.TMP_SUFFIX)
    other.parent.mkdir()
    other.write_bytes(b"metade de outro motor")
    monkeypatch.setattr(seed_sync, "_temporary", lambda path: other)
    for write in (lambda: seed_sync.atomic_copy(source, destination), lambda: seed_sync._write_json_atomic(destination, {})):
        with pytest.raises(FileExistsError):
            write()
        assert other.read_bytes() == b"metade de outro motor" and not destination.exists()


SECOND = """
import sys, time
from pathlib import Path
sys.path.insert(0, {packaging!r})
import seed_sync

def half(src, dst):
    dst.write(src.read(150_000))
    dst.flush()
    print("meio", flush=True)
    time.sleep(60)

seed_sync.atomic_copy(Path(sys.argv[1]), Path(sys.argv[2]), copy=half)
"""


def test_second_engine_that_dies_mid_copy_does_not_spoil_the_first(monkeypatch, tmp_path):
    """A copies and awaits replacement. B begins copying the same file and dies halfway. With a shared temporary name,
    B truncated A's file, and A published a partial file stamped verified. Subsequent startups never rebuilt it."""
    seed, target = tmp_path / "seed", tmp_path / "data"
    source, destination = seed / "models" / "m.npz", target / "models" / "m.npz"
    source.parent.mkdir(parents=True)
    source.write_bytes(os.urandom(400_000))
    manifest = seed_sync.build_manifest(seed)
    script = SECOND.format(packaging=str(ROOT / "tools" / "packaging"))
    fsync, second = os.fsync, []

    def start_second(fd):
        fsync(fd)
        if not second:  # A already wrote everything and is about to rename: B starts now
            second.append(subprocess.Popen([sys.executable, "-c", script, str(source), str(destination)],
                                           stdout=subprocess.PIPE, text=True, creationflags=FLAGS))
            assert second[0].stdout.readline().strip() == "meio"
            Timer(0.12, second[0].kill).start()
    monkeypatch.setattr(seed_sync.os, "fsync", start_second)
    monkeypatch.setattr(seed_sync, "_patience", [30.0])
    try:
        report = seed_sync.sync_seed(seed, manifest, target)
    finally:
        for process in second:
            process.kill()
            process.wait()
            process.stdout.close()
    assert report.copied == ["models/m.npz"] and report.errors == []
    assert destination.read_bytes() == source.read_bytes()
    monkeypatch.setattr(seed_sync.os, "fsync", fsync)
    for _ in range(50):  # the system releases the dead process's file when it chooses
        report = seed_sync.sync_seed(seed, manifest, target)
        assert report.copied == [] and report.errors == [] and destination.read_bytes() == source.read_bytes()
        if not list(target.rglob("*" + seed_sync.TMP_SUFFIX)):
            break
        sleep(0.1)
    assert [p.name for p in destination.parent.iterdir()] == ["m.npz"]  # B's leftovers were removed on the next startup


def _ended() -> int:
    """PID of a process that already exited."""
    process = subprocess.Popen([sys.executable, "-c", ""], stdin=subprocess.DEVNULL, creationflags=FLAGS)
    process.wait()
    return process.pid


def test_alive_tells_a_running_process_from_one_that_ended():
    script = [sys.executable, "-c", "print('vivo', flush=True); input()"]
    process = subprocess.Popen(script, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, creationflags=FLAGS)
    try:
        assert process.stdout.readline().strip() == "vivo" and seed_sync._alive(process.pid) and seed_sync._alive(os.getpid())
    finally:
        process.communicate("\n")
    assert not seed_sync._alive(process.pid) and not seed_sync._alive(_ended()) and not seed_sync._alive(4_294_967_294)


@pytest.mark.parametrize("pid", [7, 12345, 999_999_999, 4_294_967_295])
def test_owner_of_any_size_of_pid_is_asked_about(monkeypatch, tmp_path, pid):
    """1 to 10 digits: a PID the scan failed to recognize counted as a leftover and the live engine lost its file."""
    asked = []
    monkeypatch.setattr(seed_sync, "_alive", lambda p: asked.append(p) or True)
    rest = tmp_path / "models" / f"m.npz.{pid}-0123456789ab.seed-tmp"
    rest.parent.mkdir()
    rest.write_bytes(b"x")
    assert seed_sync.sweep_temporaries(tmp_path) == 0 and rest.exists() and asked == [pid]


@pytest.mark.skipif(os.name != "nt", reason="OpenProcess do Windows")
def test_process_that_cannot_be_looked_at_counts_as_alive():
    assert seed_sync._alive(4)  # the System process: it exists and denies access


@pytest.mark.parametrize("where", ["copying", "waiting for the swap"])
def test_sweep_of_a_second_engine_leaves_the_temporary_of_the_first(monkeypatch, files, tmp_path, where):
    """If deleted between copy completion and replacement, the first engine lost the file."""
    source, target = files[0], tmp_path / "data"
    destination, swept = target / "models" / "m.npz", []
    sweep = lambda: swept.append(seed_sync.sweep_temporaries(target))  # noqa: E731
    monkeypatch.setattr(seed_sync, "_patience", [3.0])
    monkeypatch.setattr(seed_sync, "sleep", lambda s: sweep())
    if where == "waiting for the swap":
        _busy(monkeypatch, "replace", 2)
        seed_sync.atomic_copy(source, destination)
    else:
        seed_sync.atomic_copy(source, destination, copy=lambda a, b: (b.write(a.read()), b.flush(), sweep()))
    assert destination.read_bytes() == b"novo" and swept and set(swept) == {0}


@pytest.mark.parametrize("name", ["m.npz.seed-tmp", "m.npz.{pid}-0123456789ab.x.seed-tmp", "m.npz.{pid}-0123456789.seed-tmp",
                                  "m.npz.{pid}x-0123456789ab.seed-tmp", "m.npz.{pid}-0123456789ab.seed-tmp.seed-tmp",
                                  "m.npz.99999999999-0123456789ab.seed-tmp",
                                  # fits the name but is not a PID (32 bits): ctypes rejected it and the engine failed to open
                                  "m.npz.4294967296-0123456789ab.seed-tmp", "m.npz.9999999999-0123456789ab.seed-tmp"])
def test_rest_without_an_owner_in_the_name_is_swept(tmp_path, name):
    rest = tmp_path / "data" / "models" / name.format(pid=os.getpid())
    rest.parent.mkdir(parents=True)
    rest.write_bytes(b"x")
    assert seed_sync.sweep_temporaries(tmp_path / "data") == 1 and not rest.exists()


def test_every_kind_of_rest_is_swept_and_nothing_else(monkeypatch, tmp_path):
    target, dead = tmp_path / "data", _ended()
    monkeypatch.setattr(seed_sync.os, "getpid", lambda: dead)
    ours = [seed_sync._temporary(p) for p in (target / "cache" / "icons" / "a.png", target / "models" / ("n" * 100 + ".npz"),
                                              target / seed_sync.STATE_NAME)]
    legacy = [p.with_name(p.name + seed_sync.TMP_SUFFIX) for p in (target / "models" / "m.npz", target / seed_sync.STATE_NAME)]
    others = [target / "truediv.db", target / "cache" / "a.tmp", target / "fora.seed-tmp", target / "models" / "m.npz"]
    for path in [*ours, *legacy, *others]:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
    assert seed_sync.sweep_temporaries(target) == len(ours) + len(legacy)
    assert not any(p.exists() for p in [*ours, *legacy]) and all(p.exists() for p in others)


@pytest.mark.parametrize("write", ["copy", "stamp"])
def test_rest_that_cannot_be_removed_does_not_hide_the_error(monkeypatch, files, write):
    """`fill_missing` stops on full disk based on errno. Cleanup failure must not replace the error."""
    source, destination = files

    def full(a, b):
        raise OSError(28, "disco cheio")

    def locked(self, missing_ok=False):
        raise PermissionError(13, "em uso")
    monkeypatch.setattr(seed_sync.os, "replace", full)
    monkeypatch.setattr(Path, "unlink", locked)
    with pytest.raises(OSError, match="disco cheio"):
        seed_sync.atomic_copy(source, destination) if write == "copy" else seed_sync._write_json_atomic(destination, {})
