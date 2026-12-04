"""Packaged engine seed: catalog, icons, and models copied from the package into `%APPDATA%\\TrueDiv\\data`.

- The build writes a manifest (`seed/manifest.json`) with the size and SHA-256 of each file in `cache/` and `models/`.
- The copy is atomic: write `<file>.<process>-<random>.seed-tmp` in the same directory, then run `os.replace`. An
  engine that dies mid-copy leaves at most the `.seed-tmp` (the next launch deletes it unless its process is still
  alive), never a partial file in place of the real one. The name is unique to each copy: with a common name, a second engine truncated the first one's temporary file and, if it died,
  the first published half a file and stamped it as verified.
- `fsync` (to protect against power loss) for every file at least `FSYNC_MIN_BYTES` long; with the default of 0, every file. A
  file copied without `fsync` would be stamped as unverified and its hash checked once on the next launch: in a power
  outage, the stamp can reach the disk before the data, and a zeroed icon with the correct size
  and timestamp would pass the `stat` check. Measured with the build seed and antivirus enabled: `fsync` on all files takes 11.4 s
  on the initial copy and 1 s later; `fsync` only at 1 MB and above takes 8.5 s, but the check takes 20.2 s on
  the next launch.
- After each successful copy, a stamp (`data/.seed-state.json`) stores the size, timestamp, and SHA-256 of
  what was copied. At launch, a verified file whose size and timestamp match the stamp is not read (just a `stat`);
  the hash is only computed when they differ, when the file is unverified, when there is no stamp (older installs),
  or in "Reparar dados" mode. The stamp is only rewritten when something has changed.
- Every manifest entry is validated (`safe_destination`): nothing outside `cache/` and `models/` within `data/`.
- Only a seed or corrupted file is recopied. The engine updates the catalog JSON (`catalog.json`,
  `uniques.json`...): a valid JSON file that differs from the seed belongs to the engine and is kept. The engine never rewrites icons or models,
  so a binary differing from the manifest is corrupt.
- All of the above applies to the installed app. In development, the engine only uses `fill_missing` (`truediv/dev_seed.py`): it creates
  what is missing in `data/` and never overwrites, deletes, or writes a stamp.
"""

from contextlib import suppress
import ctypes
from dataclasses import dataclass, field
import errno
import hashlib
import json
import os
from pathlib import Path
import re
from secrets import token_hex
import shutil
from time import sleep

SEED_FOLDERS = ("cache", "models")  # only catalog and models: nothing outside these directories goes into the user data
MANIFEST_NAME = "manifest.json"
STATE_NAME = ".seed-state.json"
TMP_SUFFIX = ".seed-tmp"
_OWNER = re.compile(r"\.([0-9]{1,10})-[0-9a-f]{12}" + re.escape(TMP_SUFFIX) + "$")  # the process in the name (_temporary)
MANIFEST_VERSION = 1
_CHUNK = 1 << 20
# Only valid as a pair: filling in a missing half alongside another version would silently swap the ensemble classes.
PAIRS = (("models/unique_ensemble.npz", "models/unique_ensemble_classes.json"),)
_PAUSES = (0.02, 0.05, 0.1, 0.2, 0.4)  # delay between attempts to retry a denied rename
_patience = [3.0]  # seconds to wait across the entire process: a persistently denied directory does not hold up startup for all 4,054 files
FSYNC_MIN_BYTES = 0  # fsync every file (decision on 2026-11-28): cheaper than checking the small files afterward


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(_CHUNK):
            digest.update(block)
    return digest.hexdigest()


def build_manifest(seed: Path) -> dict:
    """Size and SHA-256 of each file in the seed's `cache/` and `models/` directories (relative paths with `/`)."""
    files = {}
    for folder in SEED_FOLDERS:
        for path in sorted((seed / folder).rglob("*")):
            if path.is_file():
                files[path.relative_to(seed).as_posix()] = {"size": path.stat().st_size, "sha256": file_sha256(path)}
    return {"version": MANIFEST_VERSION, "files": files}


def _temporary(path: Path) -> Path:
    """Temporary name no other copy uses, with the suffix that `sweep_temporaries` deletes."""
    return path.with_name(f"{path.name[:60]}.{os.getpid()}-{token_hex(6)}{TMP_SUFFIX}")


def _publish(swap, tmp: Path, destination: Path) -> None:
    """Rename with a wait for whoever still holds the file. On Windows, an engine that just died (or antivirus)
    still has the `.seed-tmp` open, and the rename raises `PermissionError`: the next launch used to lack the file."""
    for pause in _PAUSES:
        if _patience[0] < pause:
            break
        try:
            return swap(tmp, destination)
        except PermissionError:
            _patience[0] -= pause
            sleep(pause)
    swap(tmp, destination)


def _write_json_atomic(path: Path, payload: dict, indent: int | None = None) -> None:
    tmp = _temporary(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = tmp.open("x", encoding="utf-8", newline="\n")  # outside the try: delete only the temporary file it created
    try:
        with stream:
            json.dump(payload, stream, ensure_ascii=False, indent=indent)
            stream.flush()
            os.fsync(stream.fileno())
        _publish(os.replace, tmp, path)
    except BaseException:
        with suppress(OSError):  # propagate the write error
            tmp.unlink()
        raise


def write_manifest(seed: Path, out: Path, indent: int | None = None) -> dict:
    manifest = build_manifest(seed)
    _write_json_atomic(out, manifest, indent)
    return manifest


def _publish_new(tmp: Path, destination: Path) -> None:
    """Rename without ever overwriting: `FileExistsError` if the destination exists, even if just created."""
    if os.name == "nt":
        os.rename(tmp, destination)  # on Windows a rename rejects an existing destination
    else:
        os.link(tmp, destination)
        tmp.unlink()


def atomic_copy(source: Path, destination: Path, copy=shutil.copyfileobj, overwrite: bool = True) -> bool:
    """Copy to a temporary file unique to this copy, then `os.replace` (with `fsync` first, at `FSYNC_MIN_BYTES` and up). If it fails
    partway through, the destination stays as it was. Return whether `fsync` ran (data confirmed on disk).
    `overwrite` False: create only; `FileExistsError` if the destination already exists."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    tmp = _temporary(destination)
    with source.open("rb") as src:
        dst = tmp.open("xb")  # outside the try: delete only the temporary file it created
        try:
            with dst:
                copy(src, dst)
                dst.flush()
                synced = dst.tell() >= FSYNC_MIN_BYTES
                if synced:
                    os.fsync(dst.fileno())
            _publish(os.replace if overwrite else _publish_new, tmp, destination)
        except BaseException:
            with suppress(OSError):  # propagate the copy error
                tmp.unlink()
            raise
    return synced


def safe_destination(rel: object, target: Path, resolved: dict[Path, Path] | None = None) -> Path | None:
    """Destination for a manifest entry, or None if it leaves the seed directories: no `..`, absolute
    path, drive letter, backslash, or first directory outside `SEED_FOLDERS`, and the resolved destination
    (including junctions and links) stays within `target`. `resolved`: cache of already resolved directories (Windows
    `resolve` opens the directory; doing it once per file cost seconds for the seed's 4,054 files)."""
    if not isinstance(rel, str) or not rel or "\\" in rel or ":" in rel or rel.startswith("/"):
        return None
    parts = rel.split("/")
    if parts[0] not in SEED_FOLDERS or len(parts) < 2 or any(part in ("", ".", "..") for part in parts):
        return None
    destination = target / Path(*parts)
    cache = {} if resolved is None else resolved
    for folder in (target, destination.parent):
        if folder not in cache:
            cache[folder] = folder.resolve()
    if not (cache[destination.parent] / destination.name).is_relative_to(cache[target]):
        return None
    return destination


def _alive(pid: int) -> bool:
    """Does the process exist and has it not ended? When in doubt (permission to check denied), it exists."""
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except (ProcessLookupError, OverflowError):
            return False
        except OSError:
            pass
        return True
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        return ctypes.get_last_error() == 5  # access denied: it exists and belongs to another user
    try:
        return kernel.WaitForSingleObject(ctypes.c_void_p(handle), 0) != 0  # 0: already ended
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))


def _in_use(path: Path) -> bool:
    owner = _OWNER.search(path.name)
    return owner is not None and int(owner[1]) < 2**32 and _alive(int(owner[1]))  # above this is not a PID: ctypes rejects it


def sweep_temporaries(target: Path) -> int:
    """Delete `.seed-tmp` files left behind by an engine that died mid-copy. Keep those of a living engine: deleting one between
    the end of its copy and its rename left the other engine without the file."""
    removed = 0
    leftovers = list(target.glob(STATE_NAME + "*" + TMP_SUFFIX))
    leftovers += [path for folder in SEED_FOLDERS for path in (target / folder).rglob("*" + TMP_SUFFIX)]
    for path in leftovers:
        try:
            if path.is_file() and not _in_use(path):
                path.unlink()
                removed += 1
        except OSError:
            continue
    return removed


def _valid_json(path: Path) -> bool:
    try:
        json.loads(path.read_bytes())
    except (OSError, ValueError):  # UnicodeDecodeError and JSONDecodeError are ValueError
        return False
    return True


def _corrupt(path: Path, rel: str) -> bool:
    """Contents already known to differ from the seed: valid JSON belongs to the engine; everything else is corrupted."""
    return not rel.endswith(".json") or not _valid_json(path)


@dataclass
class SyncReport:
    copied: list[str] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)  # JSON updated by the engine: keep it
    hashed: int = 0
    swept: int = 0  # .seed-tmp files from an interrupted copy, deleted
    bad_bundle: list[str] = field(default_factory=list)  # file from the package itself differs from the manifest
    errors: list[str] = field(default_factory=list)

    def summary(self) -> dict:
        return {"copied": len(self.copied), "kept": len(self.kept), "hashed": self.hashed, "swept": self.swept,
                "bad_bundle": self.bad_bundle, "errors": self.errors}


def _load_state(path: Path) -> dict:
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"files": {}}
    return state if isinstance(state, dict) and isinstance(state.get("files"), dict) else {"files": {}}


def _stamp(destination: Path, sha256: str, owner: str, verified: bool = True) -> dict:
    """`verified` False: copied without `fsync`; check the hash once on the next launch (a power outage
    can leave a zeroed file with the right size and timestamp, and the stamp already on disk)."""
    stat = destination.stat()
    return {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns, "sha256": sha256, "owner": owner,
            "verified": verified}


def _decide(destination: Path, rel: str, entry: dict, stamp: dict | None, repair: bool, report: SyncReport):
    """('copy' | 'ok' | 'engine', destination SHA-256 or None)."""
    if not destination.is_file():
        return "copy", None
    stat = destination.stat()
    untouched = (bool(stamp) and stamp.get("verified", False) and stamp.get("size") == stat.st_size
                 and stamp.get("mtime_ns") == stat.st_mtime_ns)
    if untouched and not repair:
        if stamp.get("owner") == "engine" or stamp.get("sha256") == entry["sha256"]:
            return "ok", None
        return "copy", None  # new seed and the file still matches the previous one
    report.hashed += 1
    digest = file_sha256(destination)
    if digest == entry["sha256"]:
        return "ok", digest
    if stamp and stamp.get("owner") == "seed" and digest == stamp.get("sha256"):
        return "copy", digest  # still the previous seed (only the timestamp changed, or it was unverified)
    if _corrupt(destination, rel):
        return "copy", digest
    return "engine", digest


def sync_seed(seed: Path, manifest: dict, target: Path, repair: bool = False) -> SyncReport:
    """Bring `target` (the user's `data` directory) up to date with the package seed without touching engine updates.
    `repair`: check all hashes, including files from the package itself."""
    report = SyncReport(swept=sweep_temporaries(target))
    state_path = target / STATE_NAME
    entries = manifest.get("files", {})
    old = _load_state(state_path)["files"]
    stamps = {rel: stamp for rel, stamp in old.items() if rel in entries and isinstance(stamp, dict)}
    dirty = len(stamps) != len(old)  # entries removed from the manifest disappear from the stamp
    resolved: dict[Path, Path] = {}
    for rel, entry in entries.items():
        destination = safe_destination(rel, target, resolved)
        if destination is None or not isinstance(entry, dict) or not isinstance(entry.get("sha256"), str):
            report.errors.append(f"{rel!r}: entrada inválida no manifesto")
            continue
        source = seed / rel
        try:
            action, digest = _decide(destination, rel, entry, stamps.get(rel), repair, report)
            if action in ("ok", "engine"):
                if action == "engine":
                    report.kept.append(rel)
                if digest is not None:
                    stamp = _stamp(destination, digest, "seed" if action == "ok" else "engine")
                    dirty = dirty or stamp != stamps.get(rel)
                    stamps[rel] = stamp
                continue
            if repair and file_sha256(source) != entry["sha256"]:
                report.bad_bundle.append(rel)
                continue
            synced = atomic_copy(source, destination)
            stamps[rel] = _stamp(destination, entry["sha256"], "seed", verified=synced)
            report.copied.append(rel)
            dirty = True
        except OSError as error:
            report.errors.append(f"{rel}: {type(error).__name__}")
    if dirty:  # startup with no changes does not rewrite the stamp
        try:
            _write_json_atomic(state_path, {"version": MANIFEST_VERSION, "files": stamps})
        except OSError as error:
            report.errors.append(f"{STATE_NAME}: {type(error).__name__}")
    return report


@dataclass
class FillReport:
    copied: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)  # outside data/ (junction) or part of another version's pair: leave it alone
    errors: list[str] = field(default_factory=list)


def missing_entries(manifest: dict, target: Path) -> list[str]:
    """Manifest entries with nothing of that name in `target`. Only list the directories (one `scandir` each), without
    opening files: with everything in place, this takes milliseconds."""
    folders: dict[str, list[str]] = {}
    for rel in manifest["files"]:
        folder, _, name = rel.rpartition("/")
        folders.setdefault(folder, []).append(name)
    missing = []
    for folder, names in folders.items():
        try:
            with os.scandir(target / folder) as entries:
                present = {entry.name for entry in entries}
        except (FileNotFoundError, NotADirectoryError):
            present = set()
        missing += [f"{folder}/{name}" for name in names if name not in present]
    return missing


def _pair_of_another_version(rel: str, entries: dict, target: Path) -> bool:
    other = next((b if rel == a else a for a, b in PAIRS if rel in (a, b)), None)
    if other is None or not (target / other).is_file():
        return False
    return file_sha256(target / other) != entries.get(other, {}).get("sha256")


def fill_missing(seed: Path, manifest: dict, target: Path, on_start=None) -> FillReport:
    """Development: only create what is missing in `target`. Never overwrite or delete what already exists, even
    if it differs from the seed, or if the file appears during the copy. `on_start(n)`: notify before copying."""
    report = FillReport()
    entries = manifest["files"]
    missing = missing_entries(manifest, target)
    if missing and on_start:
        on_start(len(missing))
    resolved: dict[Path, Path] = {}
    for rel in missing:
        entry, destination = entries[rel], safe_destination(rel, target, resolved)
        source = seed / rel
        try:
            if destination is None or _pair_of_another_version(rel, entries, target):
                report.skipped.append(rel)
            elif not isinstance(entry, dict) or file_sha256(source) != entry.get("sha256"):
                report.errors.append(f"{rel}: diferente do manifesto")  # no one will redo it later: reject a bad file
            else:
                atomic_copy(source, destination, overwrite=False)
                report.copied.append(rel)
        except OSError as error:
            if isinstance(error, FileExistsError) and os.path.lexists(destination):
                continue  # appeared mid-copy: keep what is there
            report.errors.append(f"{rel}: {type(error).__name__}")
            if error.errno == errno.ENOSPC:
                break
    return report


def load_manifest(path: Path) -> dict | None:
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return manifest if isinstance(manifest, dict) and isinstance(manifest.get("files"), dict) else None
