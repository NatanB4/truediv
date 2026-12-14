"""Temporary files from write_atomic: unique names, exclusive mode, and cleanup of a dead engine's leftovers."""
import ast
import contextlib
import errno
from io import BytesIO
import os
from pathlib import Path
import re
import subprocess
import sys
from threading import Thread
import time
from types import SimpleNamespace

from PIL import Image
import pytest

from truediv import gem_arts, image_file, money_catalog, unique_catalog_fixes
from truediv.image_file import sweep_partials, write_atomic, write_png

ROOT = Path(__file__).resolve().parents[1]
OURS = "td-parcial-4242-0123456789abcdef.tmp"
PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 5000


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(image_file, "_swept", set())


def _old(path: Path, hours: float = 2, content: bytes = b"meio") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    when = time.time() - hours * 3600
    os.utime(path, (when, when))
    return path


# --- unique names and exclusive mode -----------------------------------------------------------------------
def test_each_write_has_its_own_name_and_the_sweep_knows_it(tmp_path, monkeypatch):
    seen, replace = [], os.replace
    monkeypatch.setattr(image_file.os, "replace", lambda a, b: seen.append(Path(a).name) or replace(a, b))
    for _ in range(50):
        write_atomic(tmp_path / "a.png", PNG)
    assert len(set(seen)) == 50 and all(image_file._PARTIAL.fullmatch(name) for name in seen)
    assert all(f"-{os.getpid()}-" in name for name in seen)


def test_file_that_is_already_there_is_never_truncated(tmp_path, monkeypatch):
    """Even with a duplicate name, open in exclusive mode and leave files it did not create alone."""
    monkeypatch.setattr(image_file, "token_hex", lambda n: "0" * 2 * n)
    other = tmp_path / f"td-parcial-{os.getpid()}-{'0' * 16}.tmp"
    other.write_bytes(b"de outro")
    with pytest.raises(FileExistsError):
        write_atomic(tmp_path / "a.png", PNG)
    assert other.read_bytes() == b"de outro" and list(tmp_path.iterdir()) == [other]


@pytest.mark.parametrize("rel", ["truediv/image_file.py", "tools/packaging/seed_sync.py"])
def test_the_writers_do_not_use_tempfile(rel):
    """Python 3.12's tempfile on Windows tries 2^31 names in a folder without write permission. The engine never returns."""
    tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
    names = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    names |= {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert "tempfile" not in names


def test_denied_folder_fails_at_the_first_try(tmp_path, monkeypatch):
    tries = []

    def denied(partial):
        tries.append(partial)
        raise PermissionError(13, "acesso negado")
    monkeypatch.setattr(image_file, "_create", denied)
    with pytest.raises(PermissionError):
        write_atomic(tmp_path / "a.png", PNG)
    assert len(tries) == 1 and list(tmp_path.iterdir()) == []


@pytest.mark.skipif(os.name != "nt", reason="ACL do Windows")
def test_folder_without_permission_returns_the_error_soon(tmp_path, deny_windows_file_creation):
    """Use a real ACL that denies file creation. Run in a thread so a hang only fails this test."""
    folder = tmp_path / "negada"
    folder.mkdir()
    (folder / "a.png").write_bytes(b"bom")
    result = []

    def write():
        for name in ("a.png", "novo.png"):
            try:
                write_atomic(folder / name, PNG)
                result.append("gravou")
            except OSError as error:
                result.append(type(error).__name__)
    restore = deny_windows_file_creation(folder)
    try:
        thread = Thread(target=write, daemon=True)
        thread.start()
        thread.join(5)
    finally:
        restore()
    assert not thread.is_alive(), "write_atomic hung with file creation denied"
    assert result == ["PermissionError"] * 2
    assert [p.name for p in folder.iterdir()] == ["a.png"] and (folder / "a.png").read_bytes() == b"bom"


# --- cleanup ----------------------------------------------------------------------------------------------
def test_rest_of_a_dead_engine_is_removed(tmp_path):
    rest = [_old(tmp_path / OURS), _old(tmp_path / "td-parcial-1-ffffffffffffffff.tmp", 1.01)]
    assert sweep_partials(tmp_path) == 2 and not any(p.exists() for p in rest)


@pytest.mark.parametrize("name", [
    "a.png", "a.png.tmp", "tmp123.tmp", "td-parcial.tmp", "td-parcial-4242-0123456789abcdef.png", "td-parcial-4242-0123.tmp",
    "td-parcial-٤٢-0123456789abcdef.tmp", "td-parcial-4242-0123456789ABCDEF.tmp", "td-parcial-x-0123456789abcdef.tmp", "td-parcial-4242-0123456789abcdef.tmp.bak",
    "x-td-parcial-4242-0123456789abcdef.tmp", "a.png.seed-tmp", "truediv.db", "planilha.tmp"])
def test_file_of_another_name_is_never_touched(tmp_path, name):
    other = _old(tmp_path / name, 1000, b"do jogador")
    assert sweep_partials(tmp_path) == 0 and other.read_bytes() == b"do jogador"


@pytest.mark.parametrize("hours", [0, 0.5, 0.99, -5])
def test_recent_temporary_is_of_someone_who_is_still_writing(tmp_path, hours):
    recent = _old(tmp_path / OURS, hours)  # -5: clock ahead
    assert sweep_partials(tmp_path) == 0 and recent.exists()


def test_folder_of_the_same_name_and_subfolders_are_left_alone(tmp_path, monkeypatch):
    inside = _old(tmp_path / OURS / "arquivo.txt")
    deep = _old(tmp_path / "sub" / OURS)
    os.utime(tmp_path / OURS, (1, 1))
    tried = []
    monkeypatch.setattr(image_file.os, "unlink", tried.append)
    assert sweep_partials(tmp_path) == 0 and tried == [] and inside.exists() and deep.exists()


def test_link_of_the_same_name_is_left_alone(tmp_path):
    target = _old(tmp_path / "alvo" / "importante.txt")
    try:
        (tmp_path / OURS).symlink_to(target)
    except OSError:
        pytest.skip("sem permissão para criar ligação")
    if os.utime in os.supports_follow_symlinks:
        os.utime(tmp_path / OURS, (1, 1), follow_symlinks=False)
    assert sweep_partials(tmp_path) == 0 and target.exists() and (tmp_path / OURS).is_symlink()


@pytest.mark.parametrize("linked", [True, False])
def test_sweep_asks_about_the_entry_and_never_about_what_it_points_to(monkeypatch, linked):
    """Avoid depending on permission to create links. The entry describes its own type and its target's type."""
    class Entry:
        name, path = OURS, f"pasta/{OURS}"

        def is_file(self, *, follow_symlinks=True):
            return follow_symlinks or not linked

        def stat(self, *, follow_symlinks=True):
            fresh_link = linked and not follow_symlinks
            return SimpleNamespace(st_mtime=time.time() if fresh_link else 1)
    gone = []
    monkeypatch.setattr(image_file.os, "scandir", lambda folder: contextlib.nullcontext([Entry()]))
    monkeypatch.setattr(image_file.os, "unlink", gone.append)
    assert sweep_partials(Path("pasta")) == (0 if linked else 1) and gone == ([] if linked else [Entry.path])


def test_old_link_is_not_removed_either(monkeypatch):
    class Entry:
        name, path = OURS, f"pasta/{OURS}"

        def is_file(self, *, follow_symlinks=True):
            return follow_symlinks

        def stat(self, *, follow_symlinks=True):
            return SimpleNamespace(st_mtime=1)
    gone = []
    monkeypatch.setattr(image_file.os, "scandir", lambda folder: contextlib.nullcontext([Entry()]))
    monkeypatch.setattr(image_file.os, "unlink", gone.append)
    assert sweep_partials(Path("pasta")) == 0 and gone == []


@pytest.mark.parametrize("path", ["a\0b", "\0", "pasta/inexistente", ""])
def test_sweep_of_a_path_that_is_not_a_folder_never_raises(path):
    assert sweep_partials(path) == 0


def test_sweep_is_once_per_folder_and_never_raises(tmp_path, monkeypatch):
    assert sweep_partials(tmp_path / "nao_existe") == 0
    (tmp_path / "nao_existe").mkdir()
    rest = _old(tmp_path / "nao_existe" / OURS)
    assert sweep_partials(tmp_path / "nao_existe") == 1  # a folder that did not exist does not count as scanned
    _old(rest)
    monkeypatch.chdir(tmp_path)
    assert sweep_partials(Path("nao_existe")) == 0 and rest.exists()  # the same folder via a relative path
    _old(tmp_path / "b" / OURS)

    def locked(path):
        raise PermissionError(13, "em uso")
    monkeypatch.setattr(image_file.os, "unlink", locked)
    assert sweep_partials(tmp_path / "b") == 0
    monkeypatch.setattr(image_file.os, "scandir", locked)
    assert sweep_partials(tmp_path / "c") == 0


def test_one_rest_that_cannot_be_removed_does_not_keep_the_others(tmp_path, monkeypatch):
    rest = sorted([_old(tmp_path / OURS), _old(tmp_path / "td-parcial-1-ffffffffffffffff.tmp")])
    unlink = os.unlink

    def one_locked(path):
        if Path(path) == rest[0]:
            raise PermissionError(13, "em uso")
        unlink(path)
    monkeypatch.setattr(image_file.os, "unlink", one_locked)
    assert sweep_partials(tmp_path) == 1 and [p.exists() for p in rest] == [True, False]


def test_process_killed_mid_write_leaves_only_what_the_next_opening_removes(tmp_path):
    script = ("import os,sys; sys.path.insert(0, sys.argv[1]); from truediv import image_file; from pathlib import Path\n"
              "image_file._replace = lambda a, b: os._exit(9)\n"
              "image_file.write_atomic(Path(sys.argv[2]) / 'a.png', b'novo')")
    (tmp_path / "a.png").write_bytes(b"antigo")
    done = subprocess.run([sys.executable, "-c", script, str(ROOT), str(tmp_path)], stdin=subprocess.DEVNULL,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    rest = [p for p in tmp_path.iterdir() if p.name != "a.png"]
    assert done.returncode == 9 and len(rest) == 1 and (tmp_path / "a.png").read_bytes() == b"antigo"
    write_atomic(tmp_path / "b.png", PNG)
    assert rest[0].exists()  # just created, so it could belong to a live engine
    _old(rest[0])
    image_file._swept.clear()  # the next startup
    write_atomic(tmp_path / "c.png", PNG)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.png", "b.png", "c.png"]


def test_gem_library_sweeps_when_the_app_opens(tmp_path, monkeypatch):
    lib = gem_arts.GemArtLibrary(tmp_path)
    rest = [_old(lib.directory / OURS), _old(lib.art_dir / OURS)]
    lib.stop.set()  # even the first sync need not happen (for instance, when offline)
    monkeypatch.setattr(lib, "sync", lambda: pytest.fail("não devia sincronizar"))
    lib._run(print)
    assert not any(p.exists() for p in rest)


def test_fixed_icon_folder_is_swept_even_when_nothing_is_written(tmp_path):
    fix = unique_catalog_fixes.size_fixes()[0]
    import numpy as np

    source = tmp_path / "icone.png"
    write_png(source, np.full((fix.size[1] * 10, fix.size[0] * 10, 4), 200, np.uint8))
    path = unique_catalog_fixes.fixed_icon(source, fix, tmp_path / "fixed")
    rest = _old(path.parent / OURS)
    image_file._swept.clear()
    assert unique_catalog_fixes.fixed_icon(source, fix, tmp_path / "fixed") == path and not rest.exists()


# --- failure to write one icon does not stop the others ----------------------------------------------------
class Official:
    """Official catalog with `count` icons. `net` and `disk` specify what fails (index -> error) and what happened."""

    def __init__(self, tmp_path, monkeypatch, count: int, net=None, disk=None) -> None:
        self.downloads, self.written, net, disk = [], [], net or {}, disk or {}
        entries = [{"id": str(k), "text": f"Orb {k}", "image": f"/gen/image/abc/{k:03}.png"} for k in range(count)]
        buffer = BytesIO()
        Image.new("RGB", (8, 8)).save(buffer, format="PNG")
        png = buffer.getvalue()

        def get_bytes(url, *args, **kwargs):
            k = int(url[-7:-4])
            self.downloads.append(k)
            if k in net:
                raise net[k]
            return png, None

        def write(path, data):
            if path.suffix == ".png":
                k = int(path.stem[-3:])
                if k in disk:
                    raise disk[k]
                self.written.append(k)
            write_atomic(path, data)
        monkeypatch.setattr(money_catalog, "get_json", lambda *a, **k: ({"result": [{"id": "Currency", "entries": entries}]}, "e"))
        monkeypatch.setattr(money_catalog, "get_bytes", get_bytes)
        monkeypatch.setattr(money_catalog, "write_atomic", write)
        self.net, self.disk, self.catalog = net, disk, money_catalog.OfficialMoneyCatalog(tmp_path)


DENIED, FULL = PermissionError(13, "negado"), OSError(errno.ENOSPC, "disco cheio")


def test_one_official_icon_that_cannot_be_written_does_not_stop_the_rest(tmp_path, monkeypatch, caplog):
    o = Official(tmp_path, monkeypatch, 5, disk={1: DENIED})
    assert o.catalog.sync() == 4 and o.written == [0, 2, 3, 4]
    assert len(caplog.records) == 1 and "001.png" in caplog.text and "PermissionError" in caplog.text and "13" in caplog.text
    o.disk.clear()
    assert o.catalog.sync() == 1 and o.written[-1] == 1  # only this one is retried on the next sync
    assert o.downloads == [0, 1, 2, 3, 4, 1]


def test_full_disk_stops_at_the_first_icon_and_says_so(tmp_path, monkeypatch, caplog):
    """When writing was inside the network except block, it downloaded all 300 without saying anything."""
    o = Official(tmp_path, monkeypatch, 300, disk={k: FULL for k in range(300)})
    with pytest.raises(OSError, match="disco cheio"):
        o.catalog.sync()
    assert o.downloads == [0] and len(caplog.records) == 1 and str(errno.ENOSPC) in caplog.text
    o = Official(tmp_path / "b", monkeypatch, 300, disk={7: FULL})  # disk filled up partway through
    with pytest.raises(OSError, match="disco cheio"):
        o.catalog.sync()
    assert o.downloads == list(range(8)) and o.written == list(range(7))


def test_denied_folder_stops_after_three_in_a_row(tmp_path, monkeypatch, caplog):
    o = Official(tmp_path, monkeypatch, 300, disk={k: DENIED for k in range(300)})
    with pytest.raises(PermissionError):
        o.catalog.sync()
    assert o.downloads == [0, 1, 2] and len(caplog.records) == 3


def test_only_failures_in_a_row_stop(tmp_path, monkeypatch, caplog):
    o = Official(tmp_path, monkeypatch, 12, disk={k: DENIED for k in (0, 1, 3, 4, 6, 7, 10, 11)})
    assert o.catalog.sync() == 4 and o.written == [2, 5, 8, 9] and len(caplog.records) == 8


def test_network_failure_neither_stops_nor_counts_as_disk(tmp_path, monkeypatch, caplog):
    net = {k: OSError(errno.ENOSPC, "erro da rede") for k in range(2, 290)}  # even with the same disk errno
    o = Official(tmp_path, monkeypatch, 300, net=net, disk={0: DENIED, 1: DENIED})
    assert o.catalog.sync() == 10 and len(o.downloads) == 300 and len(caplog.records) == 2


def test_network_failure_between_two_disk_failures_does_not_reset_the_count(tmp_path, monkeypatch):
    o = Official(tmp_path, monkeypatch, 300, net={k: TimeoutError() for k in range(1, 300, 2)}, disk={k: DENIED for k in range(300)})
    with pytest.raises(PermissionError):
        o.catalog.sync()
    assert o.downloads == [0, 1, 2, 3, 4]


@pytest.mark.parametrize("raw", [None, b"", b"<html>erro</html>"])
def test_answer_that_is_not_an_icon_is_not_written_nor_counted(tmp_path, monkeypatch, caplog, raw):
    o = Official(tmp_path, monkeypatch, 5)
    monkeypatch.setattr(money_catalog, "get_bytes", lambda *a, **k: (raw, None))
    assert o.catalog.sync() == 0 and o.written == [] and caplog.records == []


def test_the_names_of_the_writer_and_of_the_sweep_are_the_same():
    source = (ROOT / "truediv/image_file.py").read_text(encoding="utf-8")
    assert re.search(r'f"td-parcial-\{os\.getpid\(\)\}-\{token_hex\(8\)\}\.tmp"', source)
