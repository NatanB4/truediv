"""Retention and deletion of local diagnostic data (L12).

- Deleting a session also removes inventory readings, unread cells (with crops in
  `data/unknown_cells/`), session notices, and return captures (PNG/JSON) for its maps.
- Return capture retention can be indefinite (default) or 7, 14, or 30 days.
- Capture protection is on by default. With protection enabled, retention and session deletion preserve
  images. The player can still use "Delete captures now" with confirmation.
- Nothing that deletes captures runs without confirmation. The engine first returns `capture_preview` (how many
  captures, from how many maps and sessions, and when), then deletes only with `confirm: true` and the preview's
  marker (`mark`). If a file or row appears or disappears meanwhile, nothing is removed, and a new preview is returned.

Touches only files matching the app's naming pattern (`20261124T133058_416958Z_<seed>.png|json`).
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import hashlib
from pathlib import Path
import re
import sqlite3

from truediv.messages import MessageText, message_text
from truediv import pending_evidence
from truediv.db_schema import ACTIVE_SETTING
from truediv.run_check import aware

RETENTION_SETTING = "capture_retention_days"
RETENTION_CHOICES = (0, 7, 14, 30)  # 0 = keep everything.
PROTECT_SETTING = "capture_protect"  # "0" disables protection. Missing or any other value means enabled.
CAPTURE_NAME = re.compile(r"^(\d{8}T\d{6})_(\d{6})Z_(-?\d+)\.(png|json)$")
CAPTURE_SLACK = timedelta(minutes=10)  # The return capture is produced after the map ends.


@dataclass(frozen=True)
class CaptureFile:
    path: Path
    at: datetime
    seed: int


def capture_files(folder: Path) -> list[CaptureFile]:
    files = []
    try:
        entries = list(folder.iterdir())
    except OSError:
        return files
    for path in entries:
        match = CAPTURE_NAME.match(path.name)
        if not match or not path.is_file():
            continue
        at = datetime.strptime(f"{match[1]}{match[2]}", "%Y%m%dT%H%M%S%f").replace(tzinfo=UTC)
        files.append(CaptureFile(path, at, int(match[3])))
    return files


def is_protected(saved: str | None) -> bool:
    """Blind-test protection: on unless the player disabled it ("0")."""
    return saved != "0"


def retention_days(saved: str | None) -> int:
    """Saved retention days. Missing, unreadable, or outside the list means 0 (keep everything), never an error ("²" passes
    `isdigit` but breaks `int`)."""
    return {str(days): days for days in RETENTION_CHOICES}.get(saved, 0)


def capture_keys(db: sqlite3.Connection) -> dict[str, str]:
    """Capture settings saved in the database. Without the `settings` table, none exist, so the default deletes nothing."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'settings'").fetchone():
        return {}
    return dict(db.execute("SELECT key, value FROM settings WHERE key IN (?, ?)", (PROTECT_SETTING, RETENTION_SETTING)))


def keep_after_restore(restored: sqlite3.Connection, current: dict[str, str] | None) -> None:
    """The capture folder does not come back with the backup. The next launch can delete only what both the current
    database's settings (`current`, None = unknown) and the backup's settings would delete. Enable protection if either protects
    (or if the current database is unreadable). Retention is 0 if either keeps everything, otherwise the longer period. Writes to `restored` without committing."""
    copy = capture_keys(restored)
    unknown = current is None
    current = current or {}
    changes = {}
    if not is_protected(copy.get(PROTECT_SETTING)) and (unknown or is_protected(current.get(PROTECT_SETTING))):
        changes[PROTECT_SETTING] = "1"
    days, mine = retention_days(copy.get(RETENTION_SETTING)), retention_days(current.get(RETENTION_SETTING))
    if days and (unknown or not mine or mine > days):
        changes[RETENTION_SETTING] = "0" if unknown or not mine else str(mine)
    if changes:  # A backup without the settings or the table already deletes nothing.
        restored.executemany("INSERT INTO settings VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                             changes.items())


def _remove(paths) -> int:
    removed = 0
    for path in paths:
        try:
            Path(path).unlink()
            removed += 1
        except OSError:
            continue
    return removed


def _owner_runs(db: sqlite3.Connection, files: list[CaptureFile]) -> dict[Path, tuple[str, int]]:
    """Each capture belongs to one run only: the latest run across all sessions with the same seed that
    started before it, provided the capture occurred by the end of the run plus the grace period. This keeps a new session
    on the same map (same seed) from taking the capture of the next run."""
    owners: dict[Path, tuple[str, int]] = {}
    by_seed: dict[int, list[tuple[datetime, datetime, str]]] = {}
    for seed in {f.seed for f in files}:
        rows = db.execute("SELECT started_at, ended_at FROM runs WHERE seed = ?", (seed,)).fetchall()
        spans = []
        for started_at, ended_at in rows:
            try:
                start = aware(started_at).astimezone(UTC)
                end = aware(ended_at).astimezone(UTC) if ended_at else datetime.now(UTC)
            except (ValueError, TypeError, OverflowError, OSError):
                spans = []  # Capture ownership for this seed is unknown. Keep all those captures and still allow sessions to be deleted.
                break
            spans.append((start, end, started_at))
        by_seed[seed] = sorted(spans)
    for f in files:
        before = [span for span in by_seed.get(f.seed, []) if span[0] <= f.at]
        if before and f.at <= before[-1][1] + CAPTURE_SLACK:
            owners[f.path] = (before[-1][2], f.seed)
    return owners


@dataclass(frozen=True)
class SessionTargets:
    """What is removed with the session. The confirmation count, marker, and deletion all use this same list."""
    runs: list
    cells: list
    reads: list
    picks: list
    notices: list
    images: list[Path]
    captures: list[Path]
    previews: tuple[str, ...]
    counts: dict
    mark: str


UNCHECKED = object()  # Skips marker validation only for direct callers, never for a UI request.


def _mark(*parts) -> str:
    """Short marker for what confirmation showed. Changes if anything to be deleted changes."""
    return hashlib.sha256(repr(parts).encode("utf-8", "backslashreplace")).hexdigest()[:32]


def _inside(folder: Path, image) -> bool:
    try:
        return Path(image).resolve().parent == folder
    except (OSError, ValueError, TypeError):
        return False


def session_targets(db: sqlite3.Connection, session_id: int, crops: Path, captures: Path, *, protect: bool = False,
                    unsaved=(), reading_records=None) -> SessionTargets:
    """Everything belonging to the session. A cell with an unreadable map is included via its reading, since leaving it would show
    it as visible in other sessions. A cell from another session's map stays because only its `read_id` is wrong. `unsaved`:
    session maps still only in memory. The marker includes each row's identity, map cost, and cell label,
    but excludes elapsed map time, which changes every second while open."""
    present = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    runs = db.execute("SELECT started_at, seed, cost_json FROM runs WHERE session_id = ? ORDER BY started_at, seed",
                      (session_id,)).fetchall()
    keys = {(started_at, seed) for started_at, seed, _ in runs}
    waiting = sorted({key for key in unsaved if key not in keys}, key=repr)
    ours = "EXISTS (SELECT 1 FROM runs WHERE runs.started_at = run_started_at AND runs.seed = run_seed AND runs.session_id = ?)"

    def ids(table: str, where: str, values: tuple) -> list[tuple[int]]:
        return db.execute(f"SELECT id FROM {table} WHERE {where} ORDER BY id", values).fetchall() if table in present else []

    cells = db.execute(f"""SELECT id, image, status, item_id FROM unknown_cells WHERE {ours}
        OR (read_id IN (SELECT id FROM inventory_reads WHERE session_id = ?)
            AND NOT EXISTS (SELECT 1 FROM runs WHERE runs.started_at = run_started_at AND runs.seed = run_seed
                            AND runs.session_id IS NOT ?)) ORDER BY id""", (session_id,) * 3).fetchall()
    reads = ids("inventory_reads", f"session_id = ? OR {ours}", (session_id, session_id))
    picks = ids("unique_picks", ours, (session_id,))
    notices = ids("notices", "session_id = ?", (session_id,))  # Session inbox (W1).
    root = crops.resolve()
    review_meta = pending_evidence.values_of(db, [cell[0] for cell in cells], [read[0] for read in reads])
    extra = [cell for key, raw in review_meta if key.startswith(pending_evidence.CELLS)
             for cell in pending_evidence.cells(raw)]
    paths = [cell[1] for cell in cells] + [cell.image for cell in extra]
    images = list(dict.fromkeys(Path(image) for image in paths if _inside(root, image)))
    seeds = {seed for _, seed in keys}
    files = [f for f in capture_files(captures) if f.seed in seeds]
    doomed = sorted(path for path, owner in _owner_runs(db, files).items() if owner in keys)
    # A PNG + JSON pair is one capture. With protection, `captures` counts the captures that stay. `maps`: the confirmation count is the count
    # to be deleted, including maps that cannot be summed (run_check.py). `crops`: each cell counts as a crop, whether its file exists or not.
    total = len(runs) + len(waiting)
    previews = reading_records.preview_targets(keys.union(waiting)) if reading_records is not None else ()
    counts = {"runs": total, "maps": total, "crops": len(cells) + len(extra),
              "captures": len({path.with_suffix("") for path in doomed}), "protected": protect}
    for name, prefix in (("review_returns", pending_evidence.RETURN), ("review_stacks", pending_evidence.STACK)):
        if count := sum(key.startswith(prefix) and not key.endswith(pending_evidence.ESTIMATED_RETURN) for key, _ in review_meta):
            counts[name] = count
    if previews:
        counts["previews"] = len(previews)
    mark = _mark("session", session_id, protect, runs, waiting, cells, reads, picks, notices, [path.name for path in doomed], previews)
    if review_meta:
        mark = _mark(mark, review_meta)
    return SessionTargets(runs, [(cell[0],) for cell in cells], reads, picks, notices, images, doomed, previews, counts, mark)


def forget_preview(db: sqlite3.Connection, session_id: int, crops: Path, captures: Path, *, protect: bool = False) -> dict:
    """What session deletion will remove, so confirmation can give the count."""
    return session_targets(db, session_id, crops, captures, protect=protect).counts


_PREVIEW_DELETE = "reading_preview_delete:"


def _pending_previews(db: sqlite3.Connection) -> set[str]:
    return {key.removeprefix(_PREVIEW_DELETE) for key, in
            db.execute("SELECT key FROM settings WHERE key GLOB ?", (_PREVIEW_DELETE + "*",))}


def _remove_pending_previews(db: sqlite3.Connection, records, pending: set[str]) -> set[str]:
    removed = {key for key in pending if records.remove_preview(key)}
    if removed:
        try:
            with db:
                db.executemany("DELETE FROM settings WHERE key = ?", ((_PREVIEW_DELETE + key,) for key in removed))
        except sqlite3.Error:
            return pending  # Keep the queue until the acknowledgement is durable.
    return pending - removed


def retry_preview_deletions(db: sqlite3.Connection, records) -> int:
    return len(_remove_pending_previews(db, records, _pending_previews(db)))


def _queue_preview_deletions(db: sqlite3.Connection, keys) -> None:
    db.executemany("INSERT OR IGNORE INTO settings (key, value) VALUES (?, '1')",
                   ((_PREVIEW_DELETE + key,) for key in keys))


def remove_reading_previews(db: sqlite3.Connection, records, keys: set[str]) -> tuple[int, int]:
    with db:
        _queue_preview_deletions(db, keys)
    remaining = _remove_pending_previews(db, records, keys)
    return len(keys) - len(remaining), len(_pending_previews(db))


def forget_session(db: sqlite3.Connection, session_id: int, crops: Path, captures: Path, *, protect: bool = False,
                   mark: object = UNCHECKED, unsaved=(), list_sessions: Callable[[], list[dict]] | None = None,
                   reading_records=None) -> dict | None:
    """Deletes the entire session in one transaction: readings, cells, notices, runs, and the session. Builds the list with
    the write lock held. If the marker differs from what was confirmed (`mark`), nothing is removed and the response is None.
    The files (listed crops and captures, without rescanning the folder) are removed only after commit. A file deletion failure
    does not roll back the database and is counted under `failed`. With protection enabled, return captures stay.
    On request, reads the list of remaining sessions before releasing the write lock."""
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    with db:
        found = session_targets(db, session_id, crops, captures, protect=protect, unsaved=unsaved, reading_records=reading_records)
        if mark is not UNCHECKED and mark != found.mark:
            return None
        for table, rows in (("unknown_cells", found.cells), ("inventory_reads", found.reads),
                            ("unique_picks", found.picks), ("notices", found.notices)):
            if rows:
                db.executemany(f"DELETE FROM {table} WHERE id = ?", rows)
        pending_evidence.delete_orphans(db)
        db.execute("DELETE FROM runs WHERE session_id = ?", (session_id,))
        db.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
        db.execute("DELETE FROM settings WHERE key = ? AND value = ?", (ACTIVE_SETTING, str(session_id)))
        if found.previews:
            _queue_preview_deletions(db, found.previews)
        pending = _pending_previews(db) if found.previews else set()
        remaining = list_sessions() if list_sessions is not None else None
    doomed = [] if protect else found.captures
    crops_removed, captures_removed = _remove(found.images), _remove(doomed)
    still_pending = _remove_pending_previews(db, reading_records, pending) if pending else set()
    previews_removed = len(found.previews) - len(still_pending.intersection(found.previews))
    result = {"runs": len(found.runs), "crops": crops_removed, "captures": captures_removed,
              "failed": len(found.images) + len(doomed) + len(found.previews) - crops_removed - captures_removed - previews_removed}
    if found.previews:
        result.update(previews=previews_removed, previews_pending=len(still_pending))
    if remaining is not None:
        result["sessions"] = remaining
    return result


def older_than(captures: Path, days: int, now: datetime) -> list[CaptureFile]:
    if days <= 0:
        return []
    limit = now.astimezone(UTC) - timedelta(days=days)
    return [f for f in capture_files(captures) if f.at < limit]


def prune_captures(captures: Path, days: int, now: datetime, *, protect: bool = False) -> int:
    """Deletes return captures older than `days` days (0 keeps everything, and enabled blind-test protection
    also deletes nothing)."""
    if protect:
        return 0
    return _remove(f.path for f in older_than(captures, days, now))


def captures_mark(files: list[CaptureFile], action: str, days: int | None, protected: bool, previews=()) -> str:
    """Bind confirmation to the action, displayed settings, and every capture and preview to delete."""
    return _mark("captures", action, days, protected, sorted(f.path.name for f in files), sorted(previews))


def remove_captures(files: list[CaptureFile]) -> list[CaptureFile]:
    """Deletes only the supplied files (those shown in confirmation) and returns those removed."""
    return [f for f in files if _remove([f.path])]


def capture_count(files: list[CaptureFile]) -> int:
    return len({f.path.with_suffix("") for f in files})  # PNG + JSON pair = one capture.


def capture_preview(db: sqlite3.Connection | None, captures: Path, days: int | None, now: datetime,
                    files: list[CaptureFile] | None = None) -> dict:
    """What would be removed: captures older than `days` days (None = all). A capture is a PNG + JSON
    pair from the same return. `files` counts files. Maps and sessions come from the runs that own the
    captures. Dates are ISO (UTC), displayed in the player's time zone."""
    if files is None:
        files = capture_files(captures) if days is None else older_than(captures, days, now)
    owners = set(_owner_runs(db, files).values()) if db is not None and files else set()
    sessions = set()
    for started_at, seed in owners:
        row = db.execute("SELECT session_id FROM runs WHERE started_at = ? AND seed = ?", (started_at, seed)).fetchone()
        if row and row[0] is not None:
            sessions.add(row[0])
    times = sorted(f.at for f in files)
    return {"captures": capture_count(files), "files": len(files), "runs": len(owners), "sessions": len(sessions),
            "oldest": times[0].isoformat() if times else None, "newest": times[-1].isoformat() if times else None}


def removed_text(files: int) -> MessageText:
    return (message_text("engine.data.capture_removed") if files == 1
            else message_text("engine.data.captures_removed", files=files))


def clear_captures(captures: Path) -> int:
    """Deletes all return captures without prompting (the UI command goes through confirmation)."""
    return len(remove_captures(capture_files(captures)))


def usage(captures: Path, crops: Path) -> dict:
    """File and byte counts for captures and crops."""
    def size(paths) -> tuple[int, int]:
        total = count = 0
        for path in paths:
            try:
                total += path.stat().st_size
                count += 1
            except OSError:
                continue
        return count, total

    files = capture_files(captures)
    capture_count, capture_bytes = size(f.path for f in files)
    capture_sets = len({f.path.with_suffix("") for f in files})  # PNG + JSON pair = one capture (as in the preview).
    try:
        crop_paths = [p for p in crops.iterdir() if p.suffix == ".png"]
    except OSError:
        crop_paths = []
    crop_count, crop_bytes = size(crop_paths)
    return {"captures": capture_count, "capture_sets": capture_sets, "capture_bytes": capture_bytes,
            "crops": crop_count, "crop_bytes": crop_bytes}
