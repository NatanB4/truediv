"""Image by path (truediv/image_file.py): same pixels as cv2.imread, in any folder, and atomic writing."""
import ast
import errno
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
from PIL import Image, ImageCms, PngImagePlugin
import pytest

from truediv import gem_arts, image_file, money_catalog, unique_catalog_fixes
from truediv.divider import load_dataset
from truediv.image_file import read_image, write_atomic, write_png
from truediv.unique_catalog_fixes import fixed_icon, size_fixes
from truediv.unknown_cells import UnknownCell, save_crop

ROOT = Path(__file__).resolve().parents[1]
FOLDERS = ["ascii", "Usuário Ação", "Привет мир", "日本語ユーザー"]
FLAGS = [cv2.IMREAD_COLOR, cv2.IMREAD_UNCHANGED, cv2.IMREAD_GRAYSCALE]
RNG = np.random.default_rng(7)
RGBA = RNG.integers(0, 256, (31, 47, 4), dtype=np.uint8)
PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 5000


def _same(a, b) -> bool:
    if a is None or b is None:
        return a is b
    return a.dtype == b.dtype and a.shape == b.shape and a.tobytes() == b.tobytes()


def _saved(image: Image.Image, fmt: str = "PNG", **kw) -> bytes:
    out = io.BytesIO()
    image.save(out, format=fmt, **kw)
    return out.getvalue()


def _samples() -> dict[str, bytes]:
    """Every file type: alpha, palettes (with and without transparency), 16 bits, color profiles, gamma, EXIF, other formats."""
    rgba, rgb = Image.fromarray(RGBA, "RGBA"), Image.fromarray(RGBA[:, :, :3], "RGB")
    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    gamma = PngImagePlugin.PngInfo()
    gamma.add(b"gAMA", (45455).to_bytes(4, "big"))
    exif = Image.Exif()
    exif[0x0112] = 6
    out = {}
    for name, image in {"rgba": rgba, "rgb": rgb, "l": rgb.convert("L"), "la": rgba.convert("LA"), "1": rgb.convert("1"),
                        "p256": rgb.quantize(256), "p16": rgb.quantize(16), "p2": rgb.quantize(2)}.items():
        out[f"{name}.png"] = _saved(image)
        out[f"{name}_gama.png"] = _saved(image, pnginfo=gamma)
        if name in {"rgba", "rgb", "p256"}:  # sRGB is a color profile: a grayscale PNG with it is invalid
            out[f"{name}_perfil.png"] = _saved(image, icc_profile=icc)
    out["p_trns.png"] = _saved(rgb.quantize(32), transparency=bytes(range(0, 256, 8)))
    out["l_trns.png"] = _saved(rgb.convert("L"), transparency=10)
    out["rgb_trns.png"] = _saved(rgb, transparency=(1, 2, 3))
    out["exif.png"] = _saved(rgb, exif=exif.tobytes())
    for shape in ((31, 47), (31, 47, 3), (31, 47, 4)):
        data = cv2.imencode(".png", RNG.integers(0, 65536, shape, dtype=np.uint16))[1]
        out[f"16bits_{len(shape) if len(shape) < 3 else shape[2]}.png"] = data.tobytes()
    out |= {"q90.jpg": _saved(rgb, "JPEG", quality=90), "exif.jpg": _saved(rgb, "JPEG", exif=exif.tobytes()),
            "cmyk.jpg": _saved(rgb.convert("CMYK"), "JPEG"), "a.webp": _saved(rgba, "WEBP", lossless=True),
            "a.bmp": _saved(rgb, "BMP")}
    return out


SAMPLES = _samples()


# --- the same pixels as cv2.imread -----------------------------------------------------------------------
@pytest.mark.parametrize("name", sorted(SAMPLES))
def test_every_kind_of_file_has_the_same_pixels_as_imread(tmp_path, name):
    path = tmp_path / name
    path.write_bytes(SAMPLES[name])
    for flag in FLAGS:
        ours, theirs = read_image(path, flag), cv2.imread(str(path), flag)
        assert theirs is not None and _same(ours, theirs), (name, flag)
    assert _same(read_image(path), cv2.imread(str(path)))  # the default too
    assert _same(read_image(str(path)), cv2.imread(str(path)))


def test_shipped_arts_have_the_same_pixels_as_imread(monkeypatch):
    """Sample (1 in 25) of seed and versioned catalog. The comparison with all files is in the change report."""
    monkeypatch.chdir(ROOT)  # relative path: imread opens it even if the repository folder has accented characters
    arts = sorted(p for folder in ("seed/data/cache/.cache", "data/cache/icons") for p in Path(folder).rglob("*.png"))
    assert len(arts) > 3500
    different = [str(p) for p in arts[::25] for flag in FLAGS if not _same(read_image(p, flag), cv2.imread(str(p), flag))]
    assert different == []


@pytest.mark.parametrize("content", [None, b"", b"\x89", b"nao e imagem" * 9, SAMPLES["rgba.png"][:200]])
def test_what_imread_cannot_read_is_none(tmp_path, content):
    path = tmp_path / "x.png"
    if content is not None:
        path.write_bytes(content)
    assert read_image(path) is None and cv2.imread(str(path)) is None


@pytest.mark.parametrize("path", [None, "", "a\0b.png", "\0", "a\ud800.png", "pasta/inexistente/a.png"])
def test_path_that_is_not_a_path_is_none(path):
    assert read_image(path) is None and read_image(path, cv2.IMREAD_UNCHANGED) is None


def test_folder_is_none_like_imread(tmp_path):
    assert read_image(tmp_path) is None and cv2.imread(str(tmp_path)) is None


# --- any folder -----------------------------------------------------------------------------------------
@pytest.fixture(params=["absolute", "relative"])
def place(request, tmp_path, monkeypatch):
    """Folder with the requested name, by absolute path or relative to the current folder."""
    monkeypatch.chdir(tmp_path)

    def make(name: str) -> Path:
        (tmp_path / name).mkdir()
        return tmp_path / name if request.param == "absolute" else Path(name)
    return make


@pytest.mark.parametrize("folder", FOLDERS)
def test_reads_and_writes_in_any_folder(place, folder):
    path = place(folder) / "ícone 日本.png"
    write_png(path, RGBA)
    assert _same(read_image(path, cv2.IMREAD_UNCHANGED), RGBA)
    assert [p.name for p in path.parent.iterdir()] == [path.name]


@pytest.mark.parametrize("folder", FOLDERS)
def test_unread_cell_is_saved_and_dataset_is_read_in_any_folder(place, folder):
    base = place(folder)
    crop = RGBA[:, :, :3].copy()
    saved = save_crop(UnknownCell(0, 0, 1, crop, crop), base, "celula")
    assert _same(read_image(saved), crop)
    write_png(base / "inv.png", np.zeros((262, 630, 3), np.uint8))
    (base / "labels.json").write_text(json.dumps({"_doc": "", "inv": {"items": [[0, 0, 1, 1]]}}), encoding="utf-8")
    assert list(load_dataset(base / "labels.json", base)) == ["inv"]


@pytest.mark.parametrize("folder", FOLDERS)
def test_fixed_icon_is_written_in_any_folder(place, folder):
    base, fix = place(folder), size_fixes()[0]
    source = base / "icone.png"
    write_png(source, np.full((fix.size[1] * 10, fix.size[0] * 10, 4), 200, np.uint8))
    path = fixed_icon(source, fix, base / "fixed")
    assert path is not None and read_image(path, cv2.IMREAD_UNCHANGED).shape[2] == 4


def test_no_module_opens_an_image_by_path_with_opencv():
    """`cv2.imread`/`imwrite` fails silently in folders with accented characters. All path access goes through image_file."""
    found = []
    for path in sorted((ROOT / "truediv").rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            name = node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else ""
            names = [a.name for a in node.names] if isinstance(node, ast.ImportFrom) else [name]
            found += [f"{path.name}:{node.lineno}" for n in names if n.startswith(("imread", "imwrite"))]
    assert found == []


# --- atomic writes --------------------------------------------------------------------------------------
@pytest.fixture
def synced(monkeypatch):
    """Folder contents at fsync: the destination has not changed yet, and the temporary file is already complete."""
    seen, fsync = [], os.fsync

    def spy(fd):
        fsync(fd)
        seen.append(os.fstat(fd).st_size)
    monkeypatch.setattr(image_file.os, "fsync", spy)
    return seen


@pytest.mark.parametrize("image", [RGBA, RGBA[:, :, :3], RGBA[:, :, 0]])
def test_png_has_the_same_bytes_as_imwrite(tmp_path, image):
    write_png(tmp_path / "a.png", image)
    cv2.imwrite(str(tmp_path / "b.png"), image)
    assert (tmp_path / "a.png").read_bytes() == (tmp_path / "b.png").read_bytes()


def test_write_confirms_on_disk_before_the_swap(tmp_path, synced, monkeypatch):
    path, replace = tmp_path / "a.png", os.replace
    path.write_bytes(b"antigo")

    def check(source, target):
        assert synced == [len(PNG)] and path.read_bytes() == b"antigo"
        replace(source, target)
    monkeypatch.setattr(image_file.os, "replace", check)
    write_atomic(path, PNG)
    assert path.read_bytes() == PNG and list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("where", ["write", "flush", "fsync", "close", "flush and close", "replace"])
def test_failed_write_keeps_the_old_file_and_leaves_no_rest(tmp_path, monkeypatch, where):
    path = tmp_path / "a.png"
    path.write_bytes(b"antigo")

    def full(*_):
        raise OSError(errno.ENOSPC, "disco cheio")
    if where in ("fsync", "replace"):
        monkeypatch.setattr(image_file.os, where, full)
    else:
        real = image_file._create

        def broken(partial):
            handle = real(partial)

            def close_and_fail():  # like CPython: close releases the file before returning the flush error
                handle.close()
                full()
            steps = {step: getattr(handle, step) for step in ("write", "flush", "fileno", "close")}
            return SimpleNamespace(**steps | {s: close_and_fail if s == "close" else full for s in where.split(" and ")})
        monkeypatch.setattr(image_file, "_create", broken)
    with pytest.raises(OSError, match="disco cheio"):
        write_atomic(path, PNG)
    assert path.read_bytes() == b"antigo" and list(tmp_path.iterdir()) == [path]


def test_rest_that_cannot_be_removed_does_not_hide_the_error(tmp_path, monkeypatch):
    def full(*_):
        raise OSError(errno.ENOSPC, "disco cheio")

    def locked(self, missing_ok=False):
        raise PermissionError(13, "em uso")
    monkeypatch.setattr(image_file.os, "replace", full)
    monkeypatch.setattr(image_file.Path, "unlink", locked)
    with pytest.raises(OSError, match="disco cheio"):
        write_atomic(tmp_path / "a.png", PNG)


@pytest.mark.parametrize("error", [KeyboardInterrupt, SystemExit, MemoryError, ValueError])
def test_any_interruption_leaves_no_rest(tmp_path, monkeypatch, error):
    """Beyond disk errors, engine shutdown mid-write also leaves no temporary file."""
    def stop(*_):
        raise error
    monkeypatch.setattr(image_file.os, "replace", stop)
    with pytest.raises(error):
        write_atomic(tmp_path / "a.png", PNG)
    assert list(tmp_path.iterdir()) == []


def test_temporary_is_in_the_same_folder(tmp_path, monkeypatch):
    """In another folder, `os.replace` stops being atomic (or fails entirely if on a different disk)."""
    seen, replace = [], os.replace
    monkeypatch.setattr(image_file.os, "replace", lambda a, b: seen.append((Path(a).parent, Path(a).suffix)) or replace(a, b))
    write_atomic(tmp_path / "a.png", PNG)
    assert seen == [(tmp_path, ".tmp")]


@pytest.mark.skipif(os.name != "nt", reason="trava de trecho do Windows")
def test_flush_and_close_that_fail_for_real_leave_no_rest(tmp_path, monkeypatch):
    """Without a test double: another descriptor locks the range (LockFileEx), and temp file flush and close really fail."""
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                wintypes.DWORD, wintypes.HANDLE]
    real, held = image_file._create, []

    def locking(partial):
        handle = real(partial)
        other = k32.CreateFileW(handle.name, 0xC0000000, 7, None, 3, 0x80, None)  # allow read, write, and delete
        held.append(wintypes.HANDLE(other))
        overlapped = (ctypes.c_byte * 32)()
        assert k32.LockFileEx(held[-1], 3, 0, 0x7FFFFFFF, 0, ctypes.byref(overlapped)), ctypes.get_last_error()
        return handle
    monkeypatch.setattr(image_file, "_create", locking)
    try:
        with pytest.raises(PermissionError):
            write_atomic(tmp_path / "a.png", PNG)
    finally:
        for other in held:
            k32.CloseHandle(other)
    assert held and list(tmp_path.iterdir()) == []


def test_swap_waits_while_another_thread_reads_the_target(tmp_path, monkeypatch):
    path, replace, busy = tmp_path / "a.png", os.replace, [1, 1]

    def locked(source, target):
        if busy:
            busy.pop()
            raise PermissionError(13, "em uso")
        replace(source, target)
    monkeypatch.setattr(image_file.os, "replace", locked)
    monkeypatch.setattr(image_file, "sleep", lambda s: None)
    write_atomic(path, PNG)
    assert path.read_bytes() == PNG and busy == []
    busy += [1] * 50
    with pytest.raises(PermissionError):
        write_atomic(path, b"novo")
    assert path.read_bytes() == PNG and list(tmp_path.iterdir()) == [path]


def test_png_that_does_not_encode_is_an_error_and_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(image_file.cv2, "imencode", lambda *a: (False, None))
    with pytest.raises(OSError):
        write_png(tmp_path / "a.png", RGBA)
    assert list(tmp_path.iterdir()) == []


def _gems(tmp_path, monkeypatch):
    row = {"name": "Ice Nova", "item_class": "Active Skill Gem", "release_state": "released",
           "visual_identity": {"dds_file": "Art/IceNova.dds"}}
    monkeypatch.setattr(gem_arts, "get_json", lambda *a, **k: ({"a": row}, None))
    monkeypatch.setattr(gem_arts, "get_bytes", lambda *a, **k: (PNG, None))
    lib = gem_arts.GemArtLibrary(tmp_path)
    return lib, lib.art_dir / "IceNova.png", lib.index_path, lambda: lib.sync()


def _official(tmp_path, monkeypatch):
    payload = {"result": [{"id": "Currency", "label": "Currency", "entries": [
        {"id": "chaos", "text": "Chaos Orb", "image": "/gen/image/abc/chaos.png"}]}]}
    monkeypatch.setattr(money_catalog, "get_json", lambda *a, **k: (payload, "etag"))
    monkeypatch.setattr(money_catalog, "get_bytes", lambda *a, **k: (PNG, None))
    catalog = money_catalog.OfficialMoneyCatalog(tmp_path)
    return catalog, catalog.icons / money_catalog.icon_file("/gen/image/abc/chaos.png"), catalog.path, lambda: catalog.sync()


@pytest.mark.parametrize("library", [_gems, _official])
def test_icon_and_list_are_written_atomically(tmp_path, monkeypatch, synced, library):
    _, icon, index, sync = library(tmp_path, monkeypatch)
    sync()
    assert icon.read_bytes() == PNG and json.loads(index.read_text(encoding="utf-8"))
    assert sorted(synced) == sorted([len(PNG), index.stat().st_size])  # both passed through fsync already complete
    assert [p for p in tmp_path.rglob("*") if p.suffix == ".tmp"] == []


@pytest.mark.parametrize("library", [_gems, _official])
def test_icon_that_did_not_fit_on_disk_does_not_stay_half_written(tmp_path, monkeypatch, library):
    """Previously the truncated icon stayed in the folder, and because the file existed, nobody fetched it again."""
    _, icon, _, sync = library(tmp_path, monkeypatch)
    replace = os.replace

    def full(source, target):
        if Path(target).suffix == ".png":
            raise OSError(errno.ENOSPC, "disco cheio")
        replace(source, target)
    monkeypatch.setattr(image_file.os, "replace", full)
    try:
        sync()
    except OSError as error:
        assert error.errno == errno.ENOSPC
    assert [p for p in tmp_path.rglob("*") if p.suffix in (".png", ".tmp")] == []
    monkeypatch.setattr(image_file.os, "replace", replace)
    sync()
    assert icon.read_bytes() == PNG


def test_fixed_icon_that_cannot_be_written_is_left_for_the_next_round(tmp_path, monkeypatch, caplog):
    fix = size_fixes()[0]
    source = tmp_path / "icone.png"
    write_png(source, np.full((fix.size[1] * 10, fix.size[0] * 10, 4), 200, np.uint8))

    def full(*_):
        raise OSError(errno.ENOSPC, "disco cheio")
    monkeypatch.setattr(unique_catalog_fixes, "_NOT_WRITTEN", set())
    monkeypatch.setattr(unique_catalog_fixes, "write_png", full)
    folders = [tmp_path / "fixed", tmp_path / "outra"]
    for _ in range(3):  # the reader tries every minute: one warning per icon, not per minute
        assert [fixed_icon(source, fix, folder) for folder in folders] == [None, None]
    assert len(caplog.records) == 2 and all(fix.name in r.getMessage() for r in caplog.records)
    monkeypatch.setattr(unique_catalog_fixes, "write_png", write_png)
    path = fixed_icon(source, fix, folders[0])
    assert path.exists()
    path.unlink()
    monkeypatch.setattr(unique_catalog_fixes, "write_png", full)
    assert fixed_icon(source, fix, folders[0]) is None and len(caplog.records) == 3  # failed again: warn again
