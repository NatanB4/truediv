"""Semente versionada (seed/): manifesto, o que pode estar no git e o que o instalador e o servidor levam."""

import ast
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "packaging"))
import repo_seed  # noqa: E402
import seed_sync  # noqa: E402

TRAINING_ONLY = {"torch", "torchvision", "onnx"}  # preparo e treino: fora do motor (EXCLUDES do .spec)
DISTRIBUTION = {"cv2": "opencv-python", "PIL": "Pillow"}  # módulo -> nome no pip


def _git(*args: str) -> list[str]:
    if shutil.which("git") is None or not (ROOT / ".git").exists():
        pytest.skip("fora de um checkout do git")
    result = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stderr
    return result.stdout.splitlines()


def test_versioned_seed_is_complete_and_matches_the_manifest():
    assert repo_seed.problems() == []


def test_every_icon_listed_by_the_catalogs_is_in_the_seed():
    from truediv.base_catalog import BaseCatalog
    from truediv.extra_arts import ExtraArtCatalog
    from truediv.gem_arts import GemArtLibrary
    from truediv.money_catalog import OfficialMoneyCatalog
    from truediv.unique_catalog import UniqueCatalog

    cache = ROOT / "seed" / "data" / "cache"
    uniques, extras = UniqueCatalog("https://example.com", cache), ExtraArtCatalog("https://example.com", cache)
    bases, official, gems = BaseCatalog(cache), OfficialMoneyCatalog(cache), GemArtLibrary(cache)
    assert len(uniques.items) >= 735 and uniques.missing_icons() == []
    assert len(extras.items) >= 58 and extras.missing_icons() == []
    assert len(bases.items) >= 3822 and [i.name for i in bases.items.values() if not bases.icon_path(i).exists()] == []
    assert len(official.arts()) == len(official.rows) >= 771
    assert len(gems.arts()) == len(gems._index()) >= 766


def test_data_in_use_is_never_tracked_and_the_whole_seed_is():
    assert _git("ls-files", "data/models", "data/cache/.cache") == []
    manifest = seed_sync.load_manifest(ROOT / "seed" / seed_sync.MANIFEST_NAME)
    expected = {f"seed/data/{rel}" for rel in manifest["files"]} | {f"seed/{seed_sync.MANIFEST_NAME}"}
    assert set(_git("-c", "core.quotepath=off", "ls-files", "seed")) == expected  # o .gitignore não pode engolir nada


@pytest.mark.parametrize("rel", ["seed/manifest.json", "seed/data/cache/.cache/bases/bases.json",
                                 "seed/data/models/unique_ensemble_classes.json"])
def test_git_keeps_the_seed_bytes(rel):
    assert _git("check-attr", "text", "--", rel) == [f"{rel}: text: unset"]  # senão o core.autocrlf muda o hash


def test_refresh_takes_only_the_allowed_files_and_check_finds_each_damage(tmp_path):
    source, seed = tmp_path / "data", tmp_path / "seed"
    png = b"\x89PNG\r\n\x1a\n....IEND\xaeB`\x82"
    wanted = {rel: b'{"a": 1}' if rel.endswith(".json") else b"PK modelo" for rel in repo_seed.REQUIRED}
    wanted |= {f"cache/.cache/{name}/{icons}/a.png": png for name, (_, icons) in repo_seed.CATALOGS.items()}
    private = {"truediv.db": b"x", "models/unique_head_source.pt": b"x", "models/unique_classifier.npz": b"x",
               "cache/.cache/uniques/fixed/f.png": png, "cache/.cache/feed-1.json": b"{}", "cache/catalog.json": b"{}",
               "cache/.cache/bases/icons/a.png.seed-tmp": b"x", "cache/.cache/bases/b.tmp": b"x"}
    for rel, content in {**wanted, **private}.items():
        path = source / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    assert sorted(repo_seed.refresh(source, seed)) == sorted(wanted)
    assert repo_seed.problems(seed) == [] and repo_seed.refresh(source, seed) == []

    head, icon = seed / "data/models/unique_head.npz", seed / "data/cache/.cache/gems/art/a.png"
    head.write_bytes(b"PK mudado!")
    icon.unlink()
    (seed / "data" / "truediv.db").write_bytes(b"banco")
    assert repo_seed.problems(seed) == [
        "truediv.db: fora da lista permitida", "cache/.cache/gems/art/a.png: no manifesto, mas não na semente",
        "models/unique_head.npz: diferente do manifesto", "truediv.db: fora do manifesto"]


def test_installer_uses_the_seed_and_checks_the_same_catalogs():
    script = (ROOT / "tools" / "build_installer.ps1").read_text(encoding="utf-8-sig")
    block = re.search(r"\$CATALOGS = \[ordered\]@\{(.*?)\}", script, re.S).group(1)
    assert dict(re.findall(r"(\w+) = '([^']+)'", block)) == {name: index for name, (index, _) in repo_seed.CATALOGS.items()}
    models = re.search(r"^\$MODELS = (.+)$", script, re.M).group(1)
    assert tuple(re.findall(r"'([^']+)'", models)) == repo_seed.MODELS
    assert r"'seed\data\models'" in script and r"'seed\data\cache\.cache'" in script


def test_price_server_image_does_not_take_the_seed():
    rules = [line.strip() for line in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines() if line.strip()]
    assert rules[0] == "*" and {r for r in rules if r.startswith("!")} == {
        "!requirements-feed.txt", "!truediv/", "!truediv/**", "!overlay/", "!overlay/package.json",
    }
    assert rules.index("!overlay/") < rules.index("overlay/**") < rules.index("!overlay/package.json")
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "COPY overlay/package.json ./overlay/package.json" in dockerfile.splitlines()
    patterns = json.loads((ROOT / "railway.json").read_text(encoding="utf-8"))["build"]["watchPatterns"]
    assert "overlay/package.json" in patterns
    assert not any(pattern.startswith(("seed", "**")) for pattern in patterns)


def _engine_imports() -> set[str]:
    """Módulos de terceiros alcançáveis a partir do motor, do demo e da entrada do pacote (imports dentro de
    função também)."""
    todo = [ROOT / "tools/packaging/engine_entry.py", ROOT / "truediv/engine.py", ROOT / "truediv/demo.py"]
    seen, third_party = set(), set()
    while todo:
        path = todo.pop()
        if path in seen or not path.is_file():
            continue
        seen.add(path)
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                package = "truediv" if node.level else ""
                base = ".".join(part for part in (package, node.module or "") if part)
                names = [base, *(f"{base}.{alias.name}" for alias in node.names)]
            else:
                continue
            for name in names:
                top = name.split(".")[0]
                if top == "truediv":
                    todo.append(ROOT / (name.replace(".", "/") + ".py"))
                elif (ROOT / "tools/packaging" / f"{top}.py").is_file():
                    todo.append(ROOT / "tools/packaging" / f"{top}.py")
                elif top not in sys.stdlib_module_names:
                    third_party.add(top)
    assert ROOT / "truediv/unique_ml.py" in seen  # chegou ao leitor de únicos
    return third_party


def _pinned(requirements: str) -> dict[str, str]:
    """Nome -> linha inteira (nome e versão) de cada dependência do arquivo."""
    lines = [line.strip() for line in (ROOT / requirements).read_text(encoding="utf-8").splitlines()]
    return {re.split(r"[=<>~!\[ ]", line)[0].lower(): line for line in lines if line and not line.startswith("#")}


def test_clone_and_installer_use_exactly_the_same_library_versions():
    """Quem roda do repositório e quem instala leem com as mesmas bibliotecas."""
    clone, engine = _pinned("requirements.txt"), _pinned("tools/packaging/requirements-engine.txt")
    tools = {"pytest"}, {"pyinstaller"}  # só de teste e só de build: não entram em tempo de uso
    assert {k: v for k, v in clone.items() if k not in tools[0]} == {k: v for k, v in engine.items() if k not in tools[1]}
    assert all(re.fullmatch(r"[\w-]+==[\d.]+", line) for name, line in clone.items() if name not in tools[0])


@pytest.mark.parametrize("requirements", ["requirements.txt", "tools/packaging/requirements-engine.txt"])
def test_everything_the_engine_imports_is_installed(requirements):
    listed = {re.split(r"[=<>~!\[ ]", line)[0] for line in (ROOT / requirements).read_text(encoding="utf-8").splitlines()}
    needed = {DISTRIBUTION.get(name, name) for name in _engine_imports() - TRAINING_ONLY}
    assert needed == {"opencv-python", "numpy", "mss", "Pillow", "onnxruntime"}
    assert needed <= listed
    spec = (ROOT / "tools/packaging/truediv-engine.spec").read_text(encoding="utf-8")
    excluded = set(re.findall(r'"([^"]+)"', re.search(r"EXCLUDES = \[(.*?)\]", spec, re.S).group(1)))
    assert TRAINING_ONLY <= excluded and not excluded & {"cv2", "numpy", "mss", "PIL", "onnxruntime"}
