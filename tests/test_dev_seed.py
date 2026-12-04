"""First development startup (truediv/dev_seed.py and seed_sync.fill_missing): fill missing files in `data/`
from the versioned seed and never overwrite or delete what exists."""

import errno
import os
from pathlib import Path
import sys

import pytest

from truediv import dev_seed, engine

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "packaging"))
import seed_sync  # noqa: E402

FILES = {
    "cache/.cache/uniques/uniques.json": b'{"items": [1]}',
    "cache/.cache/uniques/icons/a.png": b"\x89PNG" + b"a" * 3000,
    "cache/.cache/gems/gem_index.json": b'{"g": []}',
    "models/unique_head.npz": b"PK" + bytes(range(256)) * 16,
    "models/unique_ensemble.npz": b"PK-ensemble",
    "models/unique_ensemble_classes.json": b'[{"name": "A"}]',
}


@pytest.fixture
def repo(tmp_path, monkeypatch) -> Path:
    """Fake repository with the complete seed and a `data/` containing only what git provides."""
    for rel, content in FILES.items():
        path = tmp_path / "seed" / "data" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    seed_sync.write_manifest(tmp_path / "seed" / "data", tmp_path / "seed" / seed_sync.MANIFEST_NAME)
    (tmp_path / "data" / "cache").mkdir(parents=True)
    (tmp_path / "data" / "cache" / "catalog.json").write_bytes(b"{}")
    monkeypatch.setattr(dev_seed, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "path", list(sys.path))
    return tmp_path


def _complete(repo: Path, announced: list | None = None) -> dev_seed.Messages:
    return dev_seed.complete(repo / "data" / "cache", (announced if announced is not None else []).append)


def _snapshot(folder: Path) -> dict[str, tuple[bytes, int]]:
    return {path.relative_to(folder).as_posix(): (path.read_bytes(), path.stat().st_mtime_ns)
            for path in folder.rglob("*") if path.is_file()}


def _fill(repo: Path) -> seed_sync.FillReport:
    manifest = seed_sync.load_manifest(repo / "seed" / seed_sync.MANIFEST_NAME)
    return seed_sync.fill_missing(repo / "seed" / "data", manifest, repo / "data")


def test_first_open_creates_everything_that_is_missing_and_announces_it(repo):
    announced = []
    messages = _complete(repo, announced)
    after = {rel: content for rel, (content, _) in _snapshot(repo / "data").items()}
    assert after == {**FILES, "cache/catalog.json": b"{}"}  # no stamp or .seed-tmp
    assert len(announced) == 1 and str(len(FILES)) in announced[0]
    assert [show for _, show in messages] == [False] and str(len(FILES)) in messages[0][0]


def test_existing_files_are_never_touched_even_when_different(repo):
    mine = {"models/unique_head.npz": b"meu modelo", "cache/.cache/uniques/uniques.json": b'{"items": [1, 2, 3]}',
            "cache/.cache/uniques/icons/a.png": b"", "cache/.cache/gems/gem_index.json": b"{ quebrado",
            "models/extra.pt": b"treino", "truediv.db": b"banco"}
    for rel, content in mine.items():
        path = repo / "data" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        os.utime(path, (1_700_000_000, 1_700_000_000))
    before = _snapshot(repo / "data")
    _complete(repo)
    after = _snapshot(repo / "data")
    assert {rel: after[rel] for rel in before} == before  # contents and timestamp
    assert sorted(after.keys() - before.keys()) == ["models/unique_ensemble.npz", "models/unique_ensemble_classes.json"]


def test_with_nothing_missing_no_file_is_opened_and_nothing_is_said(repo, monkeypatch):
    _complete(repo)
    before, announced = _snapshot(repo / "data"), []

    def forbidden(*args, **kwargs):
        raise AssertionError("nada falta: não pode ler nem copiar arquivo")

    monkeypatch.setattr(seed_sync, "file_sha256", forbidden)
    monkeypatch.setattr(seed_sync, "atomic_copy", forbidden)
    assert _complete(repo, announced) == [] and announced == []
    assert _snapshot(repo / "data") == before


def test_file_that_appears_during_the_copy_stays(repo, monkeypatch):
    real, target = seed_sync.file_sha256, repo / "data" / "cache" / ".cache" / "uniques" / "uniques.json"

    def slow_hash(path: Path) -> str:
        if path.name == target.name and not target.exists():  # the catalog was downloaded between the check and the replacement
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"baixado agora")
        return real(path)

    monkeypatch.setattr(seed_sync, "file_sha256", slow_hash)
    report = _fill(repo)
    assert target.read_bytes() == b"baixado agora" and report.errors == []
    assert len(report.copied) == len(FILES) - 1
    assert not list((repo / "data").rglob("*" + seed_sync.TMP_SUFFIX))


def test_create_only_copy_refuses_an_existing_destination(tmp_path):
    source, destination = tmp_path / "novo", tmp_path / "atual"
    source.write_bytes(b"novo")
    destination.write_bytes(b"atual")
    with pytest.raises(FileExistsError):
        seed_sync.atomic_copy(source, destination, overwrite=False)
    assert destination.read_bytes() == b"atual" and sorted(p.name for p in tmp_path.iterdir()) == ["atual", "novo"]
    assert seed_sync.atomic_copy(source, destination) and destination.read_bytes() == b"novo"  # the installed app


def test_copy_that_dies_in_the_middle_leaves_no_partial_file_and_the_next_open_completes(repo, monkeypatch):
    real = seed_sync.atomic_copy

    def dies(source, destination, **options):
        def half(src, dst):
            dst.write(src.read(5))
            raise KeyboardInterrupt

        return real(source, destination, copy=half, **options)

    monkeypatch.setattr(seed_sync, "atomic_copy", dies)
    with pytest.raises(KeyboardInterrupt):
        _fill(repo)
    assert list(_snapshot(repo / "data")) == ["cache/catalog.json"]
    monkeypatch.setattr(seed_sync, "atomic_copy", real)
    assert len(_fill(repo).copied) == len(FILES)


def test_damaged_seed_file_is_not_copied_and_the_player_is_warned(repo, capsys):
    (repo / "seed" / "data" / "models" / "unique_head.npz").write_bytes(b"PK estragado")
    messages = _complete(repo)
    assert not (repo / "data" / "models" / "unique_head.npz").exists()
    assert (repo / "data" / "models" / "unique_ensemble.npz").exists()
    assert (dev_seed._FAILED, True) in messages and any("unique_head.npz: diferente" in text for text, _ in messages)
    assert dev_seed._FAILED in capsys.readouterr().err


def test_ensemble_and_its_classes_are_only_completed_with_the_same_version(repo):
    (repo / "data" / "models").mkdir()
    (repo / "data" / "models" / "unique_ensemble.npz").write_bytes(b"ensemble treinado aqui")
    report = _fill(repo)
    assert report.skipped == ["models/unique_ensemble_classes.json"] and report.errors == []
    assert not (repo / "data" / "models" / "unique_ensemble_classes.json").exists()
    (repo / "data" / "models" / "unique_ensemble.npz").write_bytes(FILES["models/unique_ensemble.npz"])
    assert _fill(repo).copied == ["models/unique_ensemble_classes.json"]


@pytest.mark.parametrize("linked", ["data/models", "data"])
def test_nothing_is_written_through_a_junction(repo, tmp_path_factory, linked):
    """Worktree with `data/models` (or `data`) linked to the main tree: the seed does not write to that tree's data."""
    outside = tmp_path_factory.mktemp("principal")
    link = repo / linked
    if linked == "data":
        (repo / "data" / "cache" / "catalog.json").unlink()
        (repo / "data" / "cache").rmdir()
        (repo / "data").rmdir()
    try:
        if sys.platform == "win32":
            import _winapi

            _winapi.CreateJunction(str(outside), str(link))
        else:
            os.symlink(outside, link, target_is_directory=True)
    except OSError:
        pytest.skip("sem permissão para criar a ligação")
    try:
        messages = _complete(repo)
        assert list(outside.iterdir()) == []
        assert messages and not any(show for _, show in messages)  # expected: the folder is in a different tree
    finally:
        os.rmdir(link) if sys.platform == "win32" else link.unlink()


def test_another_data_folder_and_the_installed_app_are_left_alone(repo, tmp_path_factory, monkeypatch):
    other = tmp_path_factory.mktemp("staging")
    assert dev_seed.complete(other / "cache", print) == [] and list(other.iterdir()) == []
    monkeypatch.setattr(sys, "frozen", True, raising=False)  # engine_entry copies the files in the installed app
    assert _complete(repo) == []
    assert list(_snapshot(repo / "data")) == ["cache/catalog.json"]


def test_missing_manifest_or_unexpected_error_never_raises(repo, monkeypatch, capsys):
    (repo / "seed" / seed_sync.MANIFEST_NAME).unlink()
    assert (dev_seed._FAILED, True) in _complete(repo)

    def explode(path):
        raise RuntimeError("inesperado")

    monkeypatch.setattr(seed_sync, "load_manifest", explode)
    messages = _complete(repo)
    assert (dev_seed._FAILED, True) in messages
    assert any("RuntimeError" in text and "Traceback" in text and not show for text, show in messages)
    capsys.readouterr()


def test_full_disk_stops_the_copy_with_one_warning(repo, monkeypatch, capsys):
    calls = []

    def full(source, destination, **options):
        calls.append(destination)
        raise OSError(errno.ENOSPC, "disco cheio")

    monkeypatch.setattr(seed_sync, "atomic_copy", full)
    messages = _complete(repo)
    assert len(calls) == 1 and (dev_seed._FAILED, True) in messages
    capsys.readouterr()


def test_engine_completes_the_seed_before_building_the_readers(tmp_path, monkeypatch, capsys):
    order = []
    monkeypatch.setattr(engine.EngineLock, "acquire", lambda self: True)
    monkeypatch.setattr(engine.EngineLock, "release", lambda self: None)
    monkeypatch.setattr(engine.dev_seed, "complete", lambda cache, announce: order.append(("semente", cache)) or [])

    def feeds(*args):  # the first step that reads the catalogs
        order.append(("catálogos", None))
        raise OSError("para aqui")

    monkeypatch.setattr(engine, "Feeds", feeds)
    monkeypatch.setattr(sys, "argv", ["engine", str(tmp_path / "Client.txt"), "--json", "--cache", str(tmp_path / "cache")])
    assert engine.main() == 1
    assert order == [("semente", tmp_path / "cache"), ("catálogos", None)]
    capsys.readouterr()
