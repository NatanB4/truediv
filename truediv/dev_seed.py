"""First launch in development: fills missing files in `data/` from the versioned seed (`seed/`).

Only applies to the engine when run from the repository (`npm start`, `python -m truediv.engine`) with its own `data/`.
For the installed app, `tools/packaging/engine_entry.py` copies files under different rules. Here, create missing files and
never overwrite or delete existing files, even when they differ from the seed (`seed_sync.fill_missing`).
A failure becomes a notice and a log entry, and the engine can still start.
"""

from pathlib import Path
import sys
import traceback
from typing import Callable

from truediv.messages import message_text
ROOT = Path(__file__).resolve().parents[1]
_FAILED = message_text("engine.seed.dev_failed")

Messages = list[tuple[str, bool]]  # (text, display to the player), for the engine log.
packaged: Messages = []  # Installed app: what engine_entry reports about copying the seed.


def complete(cache: Path, announce: Callable[[str], None]) -> Messages:
    """Fills in missing files under `data/` if `cache` is the repository's `data/cache`. Never raises. `announce` notifies before
    copying because the first launch takes a few seconds."""
    if getattr(sys, "frozen", False):
        return list(packaged)  # engine_entry copied the files before the engine started.
    try:
        messages = _complete(cache, announce)
    except Exception as error:  # noqa: BLE001 - Seeding must never block engine startup.
        stack = "".join(traceback.format_exception(type(error), error, error.__traceback__)).rstrip()
        messages = [(f"Semente: {type(error).__name__}\n{stack}", False), (_FAILED, True)]
    if any(show for _, show in messages):
        for text, _ in messages:
            print(text, file=sys.stderr)  # In development, Electron displays stderr in the console.
    return messages


def _complete(cache: Path, announce: Callable[[str], None]) -> Messages:
    data = ROOT / "data"
    if cache.resolve() != (data / "cache").resolve():
        return []  # Another data directory (test, staging).
    if data.resolve() != ROOT.resolve() / "data":
        return [("Semente: data/ é uma ligação para outra pasta; nada copiado.", False)]
    packaging = str(ROOT / "tools" / "packaging")
    if packaging not in sys.path:
        sys.path.append(packaging)
    import seed_sync  # Import here only because the price server ships truediv/ without tools/.

    manifest = seed_sync.load_manifest(ROOT / "seed" / seed_sync.MANIFEST_NAME)
    if manifest is None:
        return [("Semente: seed/manifest.json ausente ou ilegível.", False), (_FAILED, True)]
    report = seed_sync.fill_missing(
        ROOT / "seed" / "data", manifest, data,
        lambda count: announce(message_text("engine.seed.dev_preparing", files=count)))
    messages: Messages = []
    if report.copied:
        messages.append((f"Semente: {len(report.copied)} arquivos copiados para data/.", False))
    if report.skipped:
        messages.append((f"Semente: {len(report.skipped)} arquivos não copiados (pasta ligada por junção ou par de "
                         f"outra versão): {', '.join(report.skipped[:3])}", False))
    if report.errors:
        messages += [(f"Semente: {len(report.errors)} falhas: {'; '.join(report.errors[:3])}", False), (_FAILED, True)]
    return messages
