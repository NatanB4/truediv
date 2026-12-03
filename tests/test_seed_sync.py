"""Semente do motor empacotado (tools/packaging/seed_sync.py e engine_entry.py): cópia atômica, manifesto com
sha256, carimbo do que foi copiado, arquivo do motor preservado e "Reparar dados"."""

import json
import os
from pathlib import Path
import subprocess
import sys
import textwrap
import time

import pytest

PACKAGING = Path(__file__).resolve().parents[1] / "tools" / "packaging"
sys.path.insert(0, str(PACKAGING))
import engine_entry  # noqa: E402
import seed_sync  # noqa: E402


def _seed(root: Path) -> Path:
    seed = root / "seed" / "data"
    (seed / "cache" / "icons").mkdir(parents=True)
    (seed / "cache" / "catalog.json").write_text('{"items": [1, 2]}', encoding="utf-8")
    (seed / "cache" / "icons" / "a.png").write_bytes(b"\x89PNG" + b"a" * 4000)
    (seed / "models").mkdir()
    (seed / "models" / "head.npz").write_bytes(b"PK" + bytes(range(256)) * 64)
    (seed / "outra").mkdir()
    (seed / "outra" / "x.json").write_text("{}", encoding="utf-8")  # fora de cache/ e models/: nunca copiado
    return seed


def _sync(seed: Path, target: Path, repair: bool = False) -> seed_sync.SyncReport:
    return seed_sync.sync_seed(seed, seed_sync.build_manifest(seed), target, repair=repair)


def _corrupt_keeping_size(path: Path) -> None:
    """Como o CopyFile2 interrompido: tamanho cheio, conteúdo errado e data nova."""
    size = path.stat().st_size
    path.write_bytes(b"\0" * size)
    later = time.time() + 3600
    os.utime(path, (later, later))


def test_manifest_lists_only_cache_and_models_with_size_and_hash(tmp_path):
    manifest = seed_sync.build_manifest(_seed(tmp_path))
    assert sorted(manifest["files"]) == ["cache/catalog.json", "cache/icons/a.png", "models/head.npz"]
    entry = manifest["files"]["models/head.npz"]
    assert entry["size"] == 2 + 256 * 64 and len(entry["sha256"]) == 64


def test_first_sync_copies_everything_and_the_next_one_only_stats(tmp_path):
    seed, target = _seed(tmp_path), tmp_path / "data"
    first = _sync(seed, target)
    assert len(first.copied) == 3 and not first.errors
    assert (target / "models" / "head.npz").read_bytes() == (seed / "models" / "head.npz").read_bytes()
    assert not (target / "outra").exists()
    stamps = json.loads((target / seed_sync.STATE_NAME).read_text(encoding="utf-8"))["files"]
    assert all(stamp["verified"] for stamp in stamps.values())  # fsync em todos: tudo confirmado na cópia
    second = _sync(seed, target)
    assert second.copied == [] and second.hashed == 0  # carimbo bate: nenhum arquivo lido


def test_copy_interrupted_by_an_exception_leaves_no_partial_file(tmp_path):
    source, destination = tmp_path / "big.npz", tmp_path / "data" / "big.npz"
    source.write_bytes(b"novo" * 100_000)
    destination.parent.mkdir()
    destination.write_bytes(b"certo")

    def half_then_fail(src, dst):
        dst.write(src.read(1000))
        raise OSError("disco cheio")

    with pytest.raises(OSError):
        seed_sync.atomic_copy(source, destination, copy=half_then_fail)
    assert destination.read_bytes() == b"certo"
    assert list(destination.parent.iterdir()) == [destination]  # nem .seed-tmp sobra



def test_fsync_on_every_copy_by_default(tmp_path, monkeypatch):
    synced = []
    real_fsync = os.fsync
    monkeypatch.setattr(seed_sync.os, "fsync", lambda fd: synced.append(fd) or real_fsync(fd))
    small = tmp_path / "icon.png"
    small.write_bytes(b"icone" + b"i" * 5000)
    assert seed_sync.atomic_copy(small, tmp_path / "out" / "icon.png") is True
    assert len(synced) == 1


def test_fsync_only_for_large_files_when_a_threshold_is_set(tmp_path, monkeypatch):
    monkeypatch.setattr(seed_sync, "FSYNC_MIN_BYTES", 1 << 20)
    synced = []
    real_fsync = os.fsync
    monkeypatch.setattr(seed_sync.os, "fsync", lambda fd: synced.append(fd) or real_fsync(fd))
    small, large = tmp_path / "icon.png", tmp_path / "model.onnx"
    small.write_bytes(b"icone" + b"i" * 5000)
    large.write_bytes(b"m" * seed_sync.FSYNC_MIN_BYTES)
    seed_sync.atomic_copy(small, tmp_path / "out" / "icon.png")
    assert synced == []
    seed_sync.atomic_copy(large, tmp_path / "out" / "model.onnx")
    assert len(synced) == 1
    assert (tmp_path / "out" / "model.onnx").read_bytes() == large.read_bytes()

_KILLED_COPY = """
import sys, time
from pathlib import Path
sys.path.insert(0, {packaging!r})
import seed_sync

def slow(src, dst):
    dst.write(src.read(1 << 20))
    dst.flush()
    print("meio", flush=True)
    time.sleep(60)

seed_sync.atomic_copy(Path(sys.argv[1]), Path(sys.argv[2]), copy=slow)
"""


def test_process_killed_mid_copy_never_leaves_a_partial_file_and_the_next_open_finishes(tmp_path):
    seed, target = _seed(tmp_path), tmp_path / "data"
    big = seed / "models" / "big.onnx"
    big.write_bytes(os.urandom(4 << 20))
    destination = target / "models" / "big.onnx"
    script = textwrap.dedent(_KILLED_COPY.format(packaging=str(PACKAGING)))
    child = subprocess.Popen([sys.executable, "-c", script, str(big), str(destination)],
                             stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == "meio"
    finally:
        child.kill()  # TerminateProcess no Windows: sem finally nem limpeza no filho
        child.wait()
        child.stdout.close()
    assert not destination.exists()  # só o .seed-tmp ficou
    report = _sync(seed, target)
    assert "models/big.onnx" in report.copied
    assert destination.read_bytes() == big.read_bytes()
    assert not destination.with_name("big.onnx" + seed_sync.TMP_SUFFIX).exists()


def test_legacy_install_with_a_truncated_copy_and_newer_date_is_redone(tmp_path):
    """Instalação feita pela versão antiga (sem carimbo) com o arquivo da F1: tamanho cheio, data nova."""
    seed, target = _seed(tmp_path), tmp_path / "data"
    _sync(seed, target)
    (target / seed_sync.STATE_NAME).unlink()
    for rel in ("models/head.npz", "cache/catalog.json"):
        _corrupt_keeping_size(target / rel)
    report = _sync(seed, target)
    assert sorted(report.copied) == ["cache/catalog.json", "models/head.npz"]
    assert (target / "models" / "head.npz").read_bytes() == (seed / "models" / "head.npz").read_bytes()


def test_corrupted_file_is_redone_on_the_next_open(tmp_path):
    seed, target = _seed(tmp_path), tmp_path / "data"
    _sync(seed, target)
    _corrupt_keeping_size(target / "cache" / "icons" / "a.png")
    (target / "cache" / "catalog.json").write_text('{"items": [1, 2', encoding="utf-8")  # JSON truncado
    report = _sync(seed, target)
    assert sorted(report.copied) == ["cache/catalog.json", "cache/icons/a.png"]
    assert (target / "cache" / "catalog.json").read_text(encoding="utf-8") == '{"items": [1, 2]}'


def test_catalog_updated_by_the_engine_is_never_overwritten(tmp_path):
    seed, target = _seed(tmp_path), tmp_path / "data"
    _sync(seed, target)
    updated = '{"items": [1, 2, 3], "atualizado": true}'
    (target / "cache" / "catalog.json").write_text(updated, encoding="utf-8")
    report = _sync(seed, target)
    assert report.kept == ["cache/catalog.json"] and report.copied == []
    # Versão nova do pacote com outro catalog.json: o do motor continua, e sem reler o arquivo.
    (seed / "cache" / "catalog.json").write_text('{"items": [9]}', encoding="utf-8")
    again = _sync(seed, target)
    assert again.copied == [] and again.hashed == 0
    assert (target / "cache" / "catalog.json").read_text(encoding="utf-8") == updated


def test_new_package_replaces_files_that_still_match_the_previous_seed(tmp_path):
    seed, target = _seed(tmp_path), tmp_path / "data"
    _sync(seed, target)
    (seed / "models" / "head.npz").write_bytes(b"PK modelo novo")
    (seed / "cache" / "catalog.json").write_text('{"items": [1, 2, 3, 4]}', encoding="utf-8")
    report = _sync(seed, target)
    assert sorted(report.copied) == ["cache/catalog.json", "models/head.npz"]
    assert (target / "models" / "head.npz").read_bytes() == b"PK modelo novo"


def test_repair_finds_damage_that_kept_size_and_date(tmp_path):
    seed, target = _seed(tmp_path), tmp_path / "data"
    _sync(seed, target)
    _sync(seed, target)  # daqui em diante, a abertura só faz stat
    model = target / "models" / "head.npz"
    stat = model.stat()
    model.write_bytes(b"X" * stat.st_size)
    os.utime(model, ns=(stat.st_atime_ns, stat.st_mtime_ns))  # tamanho e data iguais ao carimbo
    assert _sync(seed, target).copied == []  # a abertura barata não lê o arquivo
    report = _sync(seed, target, repair=True)
    assert report.copied == ["models/head.npz"] and report.hashed == 3
    assert model.read_bytes() == (seed / "models" / "head.npz").read_bytes()


def test_repair_reports_a_damaged_package_instead_of_copying_it(tmp_path):
    seed, target = _seed(tmp_path), tmp_path / "data"
    manifest = seed_sync.build_manifest(seed)
    (seed / "models" / "head.npz").write_bytes(b"pacote estragado")
    report = seed_sync.sync_seed(seed, manifest, target, repair=True)
    assert report.bad_bundle == ["models/head.npz"]
    assert not (target / "models" / "head.npz").exists()


def test_entry_without_manifest_copies_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(engine_entry, "MANIFEST", tmp_path / "nao-existe.json")
    monkeypatch.setattr(engine_entry, "DATA", tmp_path / "data")
    assert engine_entry.sync_user_data() is None
    assert "manifesto ausente" in capsys.readouterr().err
    assert not (tmp_path / "data").exists()


def _zero_keeping_size_and_date(path: Path) -> None:
    """Queda de energia depois do os.replace sem fsync: arquivo zerado com o tamanho e a data do carimbo."""
    stat = path.stat()
    path.write_bytes(bytes(stat.st_size))
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))


def test_small_files_copied_without_fsync_are_hashed_once_on_the_next_open(tmp_path, monkeypatch):
    """O mecanismo do `verified: false` continua valendo para quem configurar um limite de fsync."""
    monkeypatch.setattr(seed_sync, "FSYNC_MIN_BYTES", 1 << 20)
    seed, target = _seed(tmp_path), tmp_path / "data"
    (seed / "models" / "big.onnx").write_bytes(b"m" * seed_sync.FSYNC_MIN_BYTES)
    _sync(seed, target)
    stamps = json.loads((target / seed_sync.STATE_NAME).read_text(encoding="utf-8"))["files"]
    assert stamps["cache/icons/a.png"]["verified"] is False
    assert stamps["models/big.onnx"]["verified"] is True  # 1 MB ou mais: fsync na cópia
    _zero_keeping_size_and_date(target / "cache" / "icons" / "a.png")
    report = _sync(seed, target)
    assert report.copied == ["cache/icons/a.png"] and report.hashed == 3  # os 3 pequenos, o grande não
    assert (target / "cache" / "icons" / "a.png").read_bytes() == (seed / "cache" / "icons" / "a.png").read_bytes()
    _sync(seed, target)  # confere a cópia refeita
    stamps = json.loads((target / seed_sync.STATE_NAME).read_text(encoding="utf-8"))["files"]
    assert all(stamp["verified"] for stamp in stamps.values())
    assert _sync(seed, target).hashed == 0


@pytest.mark.parametrize("rel", ["cache/../../evil.txt", "../evil.txt", "/abs/evil.txt", "C:/evil.txt",
                                 r"cache\..\..\evil.txt", "outra/x.json", "cache", "cache//a.png",
                                 "cache/./a.png", "models/c:evil"])
def test_manifest_entries_outside_the_seed_folders_are_refused(tmp_path, rel):
    seed, target = _seed(tmp_path), tmp_path / "data"
    (tmp_path / "seed" / "evil.txt").write_text("fora", encoding="utf-8")  # seed/cache/../../evil.txt
    manifest = {"version": 1, "files": {rel: {"size": 4, "sha256": "0" * 64}}}
    report = seed_sync.sync_seed(seed, manifest, target)
    assert report.copied == [] and len(report.errors) == 1
    assert not (tmp_path / "evil.txt").exists()
    assert seed_sync.safe_destination(rel, target) is None


def test_safe_destination_accepts_normal_entries(tmp_path):
    assert seed_sync.safe_destination("cache/.cache/uniques/x.png", tmp_path) == tmp_path / "cache" / ".cache" / "uniques" / "x.png"


def test_leftover_temporaries_are_swept_on_open(tmp_path):
    seed, target = _seed(tmp_path), tmp_path / "data"
    _sync(seed, target)
    leftovers = [target / "cache" / "icons" / ("a.png" + seed_sync.TMP_SUFFIX),
                 target / "models" / ("velho.npz" + seed_sync.TMP_SUFFIX),
                 target / (seed_sync.STATE_NAME + seed_sync.TMP_SUFFIX)]
    for path in leftovers:
        path.write_bytes(b"meio")
    report = _sync(seed, target)
    assert report.swept == 3
    assert not any(path.exists() for path in leftovers)


def test_state_is_not_rewritten_when_nothing_changed_and_drops_old_entries(tmp_path):
    seed, target = _seed(tmp_path), tmp_path / "data"
    _sync(seed, target)
    _sync(seed, target)
    state = target / seed_sync.STATE_NAME
    before = state.stat().st_mtime_ns
    time.sleep(0.05)
    _sync(seed, target)
    assert state.stat().st_mtime_ns == before
    (seed / "cache" / "icons" / "a.png").unlink()  # versão nova do pacote sem este ícone
    _sync(seed, target)
    stamps = json.loads(state.read_text(encoding="utf-8"))["files"]
    assert "cache/icons/a.png" not in stamps and len(stamps) == 2
