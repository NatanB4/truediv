"""Local, crop-only evidence for a map return."""

from collections import defaultdict
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
import json
from math import isfinite
import os
from pathlib import Path
import re
import stat
from uuid import uuid4

import cv2

from truediv.app_version import APP_VERSION
from truediv.atomic_file import write_atomic
from truediv.confidence import Level, Reason
from truediv.contracts import UNIDENTIFIED_UNIQUE_KEY
from truediv.payloads import display_area
from truediv.reading_record_files import FILES as _FILES, create_stage, local_folder, plain as _plain, quota_lock, stage_usage
from truediv.reading_warning_text import CONFIDENCE_WARNINGS, WARNINGS
from truediv.return_view import expand_cover

MAX_RECORDS = 300
MAX_BYTES = 500_000_000
PREVIEWS = "reading-records"
_ID = re.compile(r"rr-([0-9a-f]{32})-([0-9a-f]{32})")
_RETIRED_PREFIX = ".rr-retired-"
_RETIRED = re.compile(r"\.rr-retired-[0-9a-f]{32}(?:-[0-9a-f]{32})?")
_AREA = re.compile(r"Map[A-Za-z0-9_]{1,100}")
_NAME = re.compile(r"[\w .,'’()+%&-]{1,160}")
_LANGUAGES = {"en", "pt-BR", "ja"}
_FORMAT = "truediv-reading-record-v1"
_HEADER = f'{{\n  "format": "{_FORMAT}",\n'.encode()
_FLAGS = frozenset(Reason)
_LEVELS = frozenset(Level)
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def developer_folder(env: Mapping[str, str] = os.environ) -> Path | None:
    value = os.path.expanduser(env.get("TRUEDIV_DEV_RECORDS", "").strip())
    if value:
        with suppress(OSError, ValueError):
            return local_folder(Path(value))
    return None


def _safe_developer(previews: Path, developer: Path | None) -> Path | None:
    if developer is None:
        return None
    reserved = (previews, previews.parent / "reports", previews.parent.parent / "reports")
    with suppress(OSError, ValueError):
        destination = local_folder(developer)
        if not any(destination.is_relative_to(folder) or folder.is_relative_to(destination) for folder in reserved):
            return destination
    return None


def ui_language(value: object) -> str:
    return value if isinstance(value, str) and value in _LANGUAGES else "pt-BR"


def _iso(value: datetime | None) -> str | None:
    return value.astimezone(UTC).isoformat() if value is not None else None


def _map_key(started_at: datetime, seed: int) -> str:
    return sha256(f"{_iso(started_at)}/{seed}".encode()).hexdigest()[:32]


def _quantity(value: object) -> int | None:
    return value if type(value) is int and 0 <= value <= 2**53 - 1 else None


def _number(value: object) -> int | float | None:
    return value if type(value) in (int, float) and isfinite(value) else None


def _name(value: object) -> str | None:
    return value if isinstance(value, str) and _NAME.fullmatch(value) else None


def _warnings(reason, flags, manual: bool, language: str) -> list[dict]:
    warnings = []
    if reason in WARNINGS and not flags.get(reason):
        warnings.append({"code": reason, "text": WARNINGS[reason][language]})
    for code, count in flags.items():
        if count:
            forms = CONFIDENCE_WARNINGS[code][language]
            text = forms[int(count > 1 or language == "ja")].format(n=count)
            warnings.append({"code": code, "text": text})
    if manual:
        warnings.append({"code": "manual_base", "text": CONFIDENCE_WARNINGS["manual_base"][language][0]})
    return warnings


def describe(*, area, seed, returned_at, language, resolution, result, pieces, name, quality,
             reason, base_at, base_used, base_inventory, payload, return_loot=None) -> dict:
    """Only fields from the positioned reader, parsed map identity and the numeric UI payload."""
    language = ui_language(language)
    confidence = payload.get("confidence") or {}
    flags = {entry["code"]: _quantity(entry.get("count")) for entry in confidence.get("reasons", [])
             if entry.get("code") in _FLAGS}
    level = confidence.get("level")
    manual = confidence.get("manual_base") is True
    scores = {(item.row, item.col): item for item in result.items}
    items, unreadable = [], set(quality.unreadable)
    tooltip = expand_cover(quality.tooltip, pieces)
    for piece in pieces:
        if piece.cells & tooltip:
            continue
        detected = scores.get(min(piece.cells)) if len(piece.cells) == 1 else None
        key = piece.key or (piece.pending[0] if piece.pending else None)
        if not key:
            continue
        matches = detected and key in (detected.item_id, detected.pending_item_id)
        label = _name(name(key)) if key != UNIDENTIFIED_UNIQUE_KEY else None
        quantity = _quantity(piece.quantity) if piece.key else None
        if quantity is None or label is None:
            unreadable.update(piece.cells)
        items.append({"name": label, "quantity": quantity,
                      "confidence": _number(detected.confidence) if matches else None, "cells": sorted(piece.cells)})
    # JSON numbers beyond JavaScript's exact range must reach the issue form intact.
    seed = seed if abs(seed) <= 2**53 - 1 else str(seed)
    return {
        "format": _FORMAT, "version": APP_VERSION, "language": language, "resolution": resolution,
        "map": {"area": display_area(area) if _AREA.fullmatch(area) else None, "seed": seed},
        "returned_at": _iso(returned_at), "items": items,
        "excluded_cells": {"tooltip": sorted(tooltip), "unreadable": sorted(unreadable - tooltip)},
        "base": {"used": bool(base_used), "read_at": _iso(base_at) if base_used else None,
                 "items": [{"name": _name(name(key)), "quantity": _quantity(count)}
                           for key, count in base_inventory.items()] if base_used else []},
        "loot": {"divine": _number(payload.get("loot_divine")),
                 "items": [{"name": _name(item.get("name")), "quantity": _quantity(item.get("quantity"))}
                           for item in payload.get("loot", [])],
                 "return_divine": _number(return_loot[0]) if return_loot is not None else None,
                 "return_items": [{"name": _name(name(key)), "quantity": _quantity(stack.quantity)}
                                  for key, stack in return_loot[1].items()] if return_loot is not None else []},
        "cost_divine": _number(payload.get("cost_divine")), "profit_divine": _number(payload.get("profit_divine")),
        "confidence": {"level": level if level in _LEVELS else None, "flags": sorted(flags), "manual_base": manual},
        "warnings": _warnings(reason, flags, manual, language),
    }


def _owned_json(path: Path, storage: str) -> bool:
    with path.open("rb") as stream:
        if stream.read(len(_HEADER)) != _HEADER:
            return False
        marker = stream.readline(128)
    if marker.startswith(b'  "storage":'):
        return marker == f'  "storage": "{storage}",\n'.encode("ascii")
    # Legacy records are reportable in previews and counted without eviction rights in developer storage.
    return storage in ("preview", "legacy")


def _own_record(path: Path, *, storage: str = "preview") -> bool:
    return (_ID.fullmatch(path.name) is not None and _plain(path, stat.S_ISDIR)
            and {file.name for file in path.iterdir()} == _FILES
            and all(_plain(path / name, stat.S_ISREG) for name in _FILES)
            and _owned_json(path / "reading.json", storage))


def _records(folder: Path, *, storage: str = "preview", strict: bool = False):
    for path in folder.iterdir():
        try:
            if _own_record(path, storage=storage):
                yield path
        except FileNotFoundError:
            continue
        except OSError:
            if strict:
                raise  # A locked record may still occupy space.


def _retired_files(path: Path, storage: str) -> set[str] | None:
    if not _plain(path, stat.S_ISDIR):
        return None
    files = {file.name for file in path.iterdir()}
    if files and (not files <= _FILES or "reading.json" not in files
                  or not all(_plain(path / f, stat.S_ISREG) for f in files)
                  or not _owned_json(path / "reading.json", storage)):
        return None
    return files


def _finish_retired(path: Path, storage: str) -> None:
    files = _retired_files(path, storage)
    if files is None:
        raise OSError("Invalid retired record")
    for name in ("grid.png", "reading.json"):  # Keep the ownership header until the crop is gone.
        if name in files:
            (path / name).unlink()
    path.rmdir()


def _retired(path: Path) -> Path:
    return path.with_name(_RETIRED_PREFIX + path.name[3:])


def _remove(path: Path, *, storage: str = "preview", retired_callback=None) -> None:
    if not _own_record(path, storage=storage):
        raise OSError("Invalid reading record")
    retired = _retired(path)
    path.rename(retired)  # Remove the public directory entry before removing either file.
    if retired_callback is not None:
        retired_callback(path.name)
    _finish_retired(retired, storage)


def _record_bytes(path: Path) -> int:
    return sum((path / name).stat().st_size for name in _FILES)


def _retain(folder: Path, *, storage: str = "preview", incoming: int | None = None,
            replaces: str | None = None, retired_callback=None) -> None:
    if incoming is not None and (incoming > MAX_BYTES or MAX_RECORDS < 1):
        raise OSError("Reading record exceeds retention limit")
    try:
        retired = [path for path in folder.iterdir() if _RETIRED.fullmatch(path.name)]
    except FileNotFoundError:
        return
    for path in retired:
        _finish_retired(path, storage)  # A locked crop still counts until removed.
    count, size = stage_usage(folder, storage)
    count += int(incoming is not None)
    size += incoming or 0
    if storage == "developer":
        # Old developer copies and old confirmed reports are indistinguishable.
        for path in _records(folder, storage="legacy", strict=True):
            size += _record_bytes(path)
            count += 1
    if incoming is not None and (size > MAX_BYTES or count > MAX_RECORDS):
        raise OSError("Unverified reading records or stages occupy the retention budget")
    for path in sorted(_records(folder, storage=storage, strict=True), key=lambda p: p.name.rsplit("-", 1)[1], reverse=True):
        used = _record_bytes(path)
        if path.name == replaces or count >= MAX_RECORDS or size + used > MAX_BYTES:
            _remove(path, storage=storage, retired_callback=retired_callback)
            if path.name != replaces:
                count = MAX_RECORDS  # Keep only a contiguous sequence of the latest readings.
        else:
            size += used
            count += 1


def _write(folder: Path, key: str, png: bytes, reading: bytes, *, storage: str) -> None:
    with create_stage(folder, storage) as temp:
        write_atomic(temp / "grid.png", png)
        write_atomic(temp / "reading.json", reading)
        temp.rename(folder / key)


def _encoded(reading: dict, storage: str) -> bytes:
    body = {"format": _FORMAT, "storage": storage}
    body.update((key, value) for key, value in reading.items() if key not in body)
    return (json.dumps(body, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode()


@dataclass(frozen=True)
class Publication:
    preview: str | None = None
    developer: str | None = None
    errors: tuple[tuple[str, str], ...] = ()


class ReadingRecords:
    def __init__(self, previews: Path, developer: Path | None = None):
        self.previews = previews
        self.developer = None
        self.revision = 0
        self._by_map: dict[str, list[str]] = defaultdict(list)
        try:
            folder = local_folder(previews)
            self.developer = _safe_developer(folder, developer)
            if _plain(folder, stat.S_ISDIR):
                with suppress(OSError), quota_lock(folder):
                    _retain(folder)
                for path in _records(folder):
                    self._by_map[path.name[3:35]].append(path.name)
            for ids in self._by_map.values():
                ids.sort(reverse=True)
        except OSError:
            pass  # A missing or unavailable local preview folder must not stop the engine.

    def for_map(self, started_at: str, seed: int) -> list[str]:
        try:
            return list(self._by_map.get(_map_key(datetime.fromisoformat(started_at), seed), ()))
        except (ValueError, OverflowError, OSError):
            return []

    def preview_targets(self, maps) -> tuple[str, ...]:
        keys = set()
        for started_at, seed in maps:
            try:
                keys.add(_map_key(datetime.fromisoformat(started_at), seed))
            except (ValueError, TypeError, OverflowError, OSError):
                continue
        if not keys:
            return ()
        return tuple(sorted({key for key, _, _ in self._preview_files(keys)}))

    def preview_inventory(self) -> dict[str, int]:
        """Owned preview IDs and their sizes, including previews awaiting physical deletion."""
        sizes: dict[str, int] = defaultdict(int)
        for key, path, files in self._preview_files():
            with suppress(FileNotFoundError):
                sizes[key] += sum((path / name).stat().st_size for name in files)
        return dict(sizes)

    def _preview_files(self, keys: set[str] | None = None):
        folder = local_folder(self.previews)
        try:
            if not _plain(folder, stat.S_ISDIR):
                raise NotADirectoryError("Invalid reading preview folder")
        except FileNotFoundError:
            if self._by_map and (keys is None or keys.intersection(self._by_map)):
                raise  # A previously indexed preview folder is temporarily unavailable.
            return
        for path in folder.iterdir():
            retired = path.name.startswith(_RETIRED_PREFIX)
            key = f"rr-{path.name.removeprefix(_RETIRED_PREFIX)}" if retired else path.name
            match = _ID.fullmatch(key)
            if match is None or (keys is not None and match[1] not in keys):
                continue
            with suppress(FileNotFoundError):
                files = _retired_files(path, "preview") if retired else _FILES if _own_record(path) else None
                if files:
                    yield key, path, files

    def remove_preview(self, key: str) -> bool:
        if _ID.fullmatch(key) is None:
            return False
        try:
            path = local_folder(self.previews) / key
            self._forget(key)
            with suppress(FileNotFoundError):
                _remove(path)
            with suppress(FileNotFoundError):
                _finish_retired(_retired(path), "preview")
        except OSError:
            return False
        return True

    def _forget(self, key: str) -> None:
        map_key = key[3:35]
        ids = self._by_map.get(map_key)
        if ids and key in ids:
            ids.remove(key)
            self.revision += 1
            if not ids:
                del self._by_map[map_key]

    def save(self, crop, reading: dict, *, started_at: datetime, replaces: Publication = Publication()) -> Publication:
        ok, png = cv2.imencode(".png", crop)
        if not ok:
            raise OSError("Unable to encode reading grid")
        area = reading["map"]
        map_key = _map_key(started_at, int(area["seed"]))
        elapsed = datetime.fromisoformat(reading["returned_at"]) - _EPOCH
        micros = elapsed // datetime.resolution
        key = f"rr-{map_key}-{micros:016x}{uuid4().hex[:16]}"
        for old_id in (replaces.preview, replaces.developer):
            if old_id is not None and (_ID.fullmatch(old_id) is None or old_id[3:35] != map_key):
                raise ValueError("Replacement belongs to a different map")
        pixels = png.tobytes()
        published, errors = {}, []
        for storage, folder, previous in (("preview", self.previews, replaces.preview), ("developer", self.developer, replaces.developer)):
            if folder is None:
                continue
            try:
                folder = local_folder(folder)
                data = _encoded(reading, storage)
                with quota_lock(folder):
                    _retain(folder, storage=storage, incoming=len(pixels) + len(data), replaces=previous,
                            retired_callback=self._forget if storage == "preview" else None)
                    _write(folder, key, pixels, data, storage=storage)
            except OSError as error:
                errors.append((storage, error))
                continue
            published[storage] = key
            if storage == "preview":
                self._by_map[map_key].insert(0, key)
                self.revision += 1
        if not published:
            raise errors[0][1]
        return Publication(**published, errors=tuple((storage, type(error).__name__) for storage, error in errors))
