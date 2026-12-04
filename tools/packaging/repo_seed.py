"""Versioned seed (`seed/`): what a clone needs and the app does not download itself at runtime.

    python tools/packaging/repo_seed.py check                  check the contents against seed/manifest.json
    python tools/packaging/repo_seed.py refresh --source DATA  update from a data/ directory (read-only there)

`seed/data` mirrors the paths under `data/` and includes only the 4 models in use and the 5 artwork catalogs (JSON index and
PNG icons). The database, captures, prices, checkpoints, `fixed/` (generated at runtime), and temporary files are excluded.
`refresh` is cumulative, like the catalogs: it adds and updates and never removes anything. The seed is used by
`truediv/dev_seed.py` (clone) and `tools/build_installer.ps1` (installer).
"""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import seed_sync  # noqa: E402

SEED = Path(__file__).resolve().parents[2] / "seed"
MODELS = ("mobilenetv2-features.onnx", "unique_head.npz", "unique_ensemble.npz", "unique_ensemble_classes.json")
# catalog: (index file, icon directory). build_installer.ps1 has the same list (the test checks it).
CATALOGS = {"bases": ("bases.json", "icons"), "uniques": ("uniques.json", "icons"), "gems": ("gem_index.json", "art"),
            "official_money": ("static.json", "icons"), "extra_arts": ("extra_arts.json", "icons")}
REQUIRED = [f"models/{name}" for name in MODELS] + [f"cache/.cache/{name}/{index}" for name, (index, _) in CATALOGS.items()]
_PNG_START, _PNG_END = b"\x89PNG\r\n\x1a\n", b"IEND\xaeB`\x82"


def allowed(rel: str) -> bool:
    """Only the models in use, the indexes, and the catalogs' PNG icons."""
    parts = rel.split("/")
    if rel in REQUIRED:
        return True
    return (len(parts) == 5 and parts[:2] == ["cache", ".cache"] and parts[2] in CATALOGS
            and parts[3] == CATALOGS[parts[2]][1] and parts[4].endswith(".png"))


def broken(path: Path) -> bool:
    raw = path.read_bytes()
    if path.suffix == ".json":
        try:
            return not json.loads(raw)
        except ValueError:
            return True
    return not raw or (path.suffix == ".png" and not (raw.startswith(_PNG_START) and raw.endswith(_PNG_END)))


def _files(data: Path) -> dict[str, Path]:
    return {path.relative_to(data).as_posix(): path for path in sorted(data.rglob("*")) if path.is_file()}


def problems(seed: Path = SEED) -> list[str]:
    """What is wrong with the seed (empty: all good)."""
    manifest = seed_sync.load_manifest(seed / seed_sync.MANIFEST_NAME)
    if manifest is None:
        return [f"{seed_sync.MANIFEST_NAME} ausente ou ilegível"]
    files, listed = _files(seed / "data"), manifest["files"]
    found = [f"{rel}: faltando" for rel in REQUIRED if rel not in files]
    found += [f"{rel}: fora da lista permitida" for rel in files if not allowed(rel)]
    found += [f"{rel}: no manifesto, mas não na semente" for rel in listed if rel not in files]
    for rel, path in files.items():
        entry = {"size": path.stat().st_size, "sha256": seed_sync.file_sha256(path)}
        if listed.get(rel) != entry:
            found.append(f"{rel}: diferente do manifesto" if rel in listed else f"{rel}: fora do manifesto")
        elif broken(path):
            found.append(f"{rel}: ilegível")
    return found


def refresh(source: Path, seed: Path = SEED) -> list[str]:
    """Copy what changed from `source` (a data/ directory) and rewrite the manifest. Return what was copied."""
    wanted = [source / "models" / name for name in MODELS]
    for name, (index, icons) in CATALOGS.items():
        folder = source / "cache" / ".cache" / name
        wanted += [folder / index, *sorted((folder / icons).glob("*.png"))]
    copied = []
    for path in wanted:
        rel = path.relative_to(source).as_posix()
        digest, target = seed_sync.file_sha256(path), seed / "data" / rel
        if target.is_file() and seed_sync.file_sha256(target) == digest:
            continue
        if not allowed(rel) or broken(path):
            raise ValueError(f"{rel}: fora da lista permitida ou ilegível na origem")
        seed_sync.atomic_copy(path, target)
        if seed_sync.file_sha256(target) != digest:
            raise ValueError(f"{rel}: mudou durante a cópia (o motor está rodando?); rode de novo")
        copied.append(rel)
    seed_sync.write_manifest(seed / "data", seed / seed_sync.MANIFEST_NAME, indent=0)
    return copied


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check")
    commands.add_parser("refresh").add_argument("--source", type=Path, required=True, help="pasta data/ de origem")
    args = parser.parse_args()
    if args.command == "refresh":
        print(f"{len(refresh(args.source))} arquivos copiados para {SEED}")
    found = problems()
    for problem in found[:20]:
        print(problem, file=sys.stderr)
    total = len(_files(SEED / "data"))
    print(f"semente com {len(found)} problemas" if found else f"semente certa: {total} arquivos")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
