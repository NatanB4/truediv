"""Packaged engine entry point (PyInstaller).

    truediv-engine.exe engine <Client.txt> --json   engine (line-delimited JSON protocol with Electron)
    truediv-engine.exe demo                         engine with simulated data
    truediv-engine.exe repair                       "Reparar dados" (with TrueDiv closed): verify the seed against its hash
    truediv-engine.exe db-status                    database status and restorable copies (F6)
    truediv-engine.exe restore [NAME]               restore the newest restorable copy (or the named one)
    truediv-engine.exe new-db                       save the current database and start a new one on the next launch

Packaged Electron launches this executable with the user data directory (%APPDATA%\\TrueDiv) as the
working directory, so the engine's relative paths (`data/cache`, `data/truediv.db`, `data/models`...) resolve there, never
in the program directory. Before launching, sync the package seed (catalog, icons, and models) to `data/`
(`seed_sync.py`: atomic copy, manifest with SHA-256, and stamp tracking what has already been copied). No database is copied.
"""

import argparse
from importlib import import_module
import json
import os
from pathlib import Path
import shutil
import sys

import seed_sync

if not getattr(sys, "frozen", False):  # when run from the repository (tests), the package already includes truediv
    sys.path.append(str(Path(__file__).resolve().parents[2]))
from truediv import engine_lock  # noqa: E402
from truediv.messages import MessageText, message_text, say  # noqa: E402

BUNDLE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
SEED = BUNDLE / "seed" / "data"
MANIFEST = BUNDLE / "seed" / seed_sync.MANIFEST_NAME
DATA = Path("data")
# Modes for a database that will not open (truediv/db_recovery.py). Run with TrueDiv closed.
DB_MODES = {"db-status": "status", "restore": "restore", "new-db": "new"}
ANNOUNCE_MIN = 20  # less than this copies in an instant
FREE_MIN = 2 * 1024 * 1024  # less free space than this: the copy failed for lack of space
SEED_FULL = message_text("engine.seed.disk_full")
MEDIA_FEATURE_PACK_EXIT = 78  # overlay/electron/engine-supervisor.cjs
_SYSTEM32_ONLY = 0x800  # LOAD_LIBRARY_SEARCH_SYSTEM32
_DLL_NOT_FOUND = 126


def _program_folder() -> Path | None:
    if not getattr(sys, "frozen", False):
        return None
    location = Path(sys.executable).resolve().parent
    if location.name.casefold() == "engine" and location.parent.name.casefold() == "resources":
        return location.parent.parent
    return location


def _check_target(target: Path) -> Path:
    target = target.resolve()
    program = _program_folder()
    if program and target.is_relative_to(program):
        raise ValueError("data cannot be stored inside the program folder")
    return target


def _data_folder(override: Path | None) -> Path:
    configured = override or os.environ.get("TRUEDIV_USER_DATA_DIR")
    appdata = os.environ.get("APPDATA")
    if not configured and not appdata:
        raise ValueError("the user data folder is unavailable")
    root = Path(configured) if configured else Path(appdata) / "TrueDiv"
    if not root.is_absolute():
        raise ValueError("the user data folder must be an absolute path")
    return _check_target(root / "data")


def _recovery(mode: str, argv: list[str]) -> int:
    repair = mode in {"repair", "--repair"}
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--user-data-dir", type=Path)
    if not repair:
        parser.add_argument("--db", type=Path)
    options, args = parser.parse_known_args(argv)
    result_type = "seed_repair" if repair else f"db_{DB_MODES[mode]}"
    try:
        db = getattr(options, "db", None)
        target = _check_target(db) if db is not None else _data_folder(options.user_data_dir)
    except (OSError, ValueError, RuntimeError):
        _say({"type": result_type, "ok": False, **say("engine.recovery.data_folder")})
        return 2
    if repair:
        if args:
            parser.error("argumentos desconhecidos")
        return _repair(target)
    from truediv import db_recovery

    return db_recovery.main(["--db", str(target if db is not None else target / "truediv.db"), DB_MODES[mode], *args])


def sync_user_data(repair: bool = False, *, target: Path | None = None) -> seed_sync.SyncReport | None:
    """Copy the package seed to `data/`. Without a manifest (incomplete package), copy nothing and warn on stderr."""
    manifest = seed_sync.load_manifest(MANIFEST)
    if manifest is None:
        print("semente: manifesto ausente ou ilegível no pacote; nada copiado", file=sys.stderr)
        return None
    report = seed_sync.sync_seed(SEED, manifest, DATA if target is None else target, repair=repair)
    # Only on stderr (goes to logs\engine.log) when something changed: normal startup writes nothing.
    if report.copied or report.kept or report.swept or report.bad_bundle or report.errors:
        print(f"semente: {json.dumps(report.summary(), ensure_ascii=False)}", file=sys.stderr)
    return report


def announce(manifest: dict | None, target: Path) -> int:
    """Before copying: count missing or changed files. Many files can hold up startup for up to a minute, and the
    overlay is notified (D12): `preparing` for the screen, and `log`, which every screen already shows. Only checks names and the stamp."""
    if manifest is None:
        return 0
    stamps = seed_sync._load_state(target / seed_sync.STATE_NAME)["files"]
    try:
        missing = set(seed_sync.missing_entries(manifest, target))
    except OSError:  # directory that cannot be listed: the copy reports the failure
        return 0
    changed = {rel for rel, entry in manifest["files"].items() if rel not in missing and isinstance(stamps.get(rel), dict)
               and stamps[rel].get("owner") != "engine" and isinstance(entry, dict)
               and stamps[rel].get("sha256") != entry.get("sha256")}
    count, first = len(missing) + len(changed), not stamps
    if count < ANNOUNCE_MIN:
        return 0
    text = say("engine.seed.first_time", files=count) if first else say("engine.seed.updating", files=count)
    _say({"type": "preparing", "done": False, "first": first, "files": count, **text})
    _say({"type": "log", **text})
    return count


def _say(message: dict) -> None:
    print(json.dumps(message, ensure_ascii=False), flush=True)


def _prepare() -> MessageText | None:
    """Seed before launching the engine. If another engine is running, leave the files it is reading alone: the engine's
    `main` reports that one is already running and exits. Return what the player needs to know if anything failed to copy."""
    lock = engine_lock.hold()
    if lock is None:
        return None
    try:
        count = announce(seed_sync.load_manifest(MANIFEST), DATA)
        report = sync_user_data()
    finally:
        lock.release()
    failed = len(report.errors) if report else 0
    if count:
        _say({"type": "preparing", "done": True, "files": count, "failed": failed})
    if not failed:
        return None
    full = shutil.disk_usage(DATA if DATA.exists() else Path()).free < FREE_MIN
    return SEED_FULL if full else message_text("engine.seed.files_failed", files=failed)


def _reconfigure_streams() -> None:
    # The frozen executable ignores `-u` and PYTHONIOENCODING: the protocol is line-delimited JSON in UTF-8.
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", line_buffering=True)
    sys.stdin.reconfigure(encoding="utf-8")


def _repair(target: Path) -> int:
    lock = engine_lock.hold()
    if lock is None:  # the engine is reading those same files
        _say({"type": "seed_repair", "ok": False, **say("engine.recovery.engine_open")})
        return 2
    try:
        report = sync_user_data(repair=True, target=target)
    finally:
        lock.release()
    summary = report.summary() if report else {"error": "manifesto ausente"}
    _say({"type": "seed_repair", **summary})
    return 0 if report and not report.bad_bundle and not report.errors else 1


def _missing_media_dll() -> bool:
    import ctypes

    for dll in ("mf.dll", "mfplat.dll", "mfreadwrite.dll"):
        try:
            ctypes.WinDLL(dll, winmode=_SYSTEM32_ONLY)
        except OSError as error:
            if error.winerror == _DLL_NOT_FOUND:
                return True
    return False


def main() -> int:
    _reconfigure_streams()
    mode, sys.argv = (sys.argv[1] if len(sys.argv) > 1 else ""), [sys.argv[0], *sys.argv[2:]]
    if mode in DB_MODES or mode in {"repair", "--repair"}:
        return _recovery(mode, sys.argv[1:])
    if mode not in ("engine", "demo"):
        from truediv.db_recovery import shell_commands

        for command in ("db-status", "restore", "new-db", "repair"):
            print(shell_commands(Path(sys.executable), [command]), file=sys.stderr)
        return 2
    try:
        _check_target(DATA)
    except (OSError, ValueError, RuntimeError):
        _say({"type": "error", **say("engine.recovery.data_folder")})
        return 2
    try:
        import_module("cv2")
    except ImportError as error:
        if sys.platform != "win32" or isinstance(error, ModuleNotFoundError) or not _missing_media_dll():
            raise
        return MEDIA_FEATURE_PACK_EXIT
    trouble = _prepare()
    from truediv import dev_seed

    dev_seed.packaged = [(trouble, True)] if trouble else []  # the engine reports it after the startup messages
    if mode == "demo":
        from truediv import demo

        return demo.main()
    from truediv import engine

    return engine.main()


if __name__ == "__main__":
    raise SystemExit(main())
