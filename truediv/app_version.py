"""Versão do app compartilhada pelo HTTP e pelo pacote de suporte."""

import json
from pathlib import Path
import re

# O PyInstaller inclui o mesmo manifesto junto aos módulos, no mesmo caminho relativo.
APP_PACKAGE = Path(__file__).resolve().parents[1] / "overlay" / "package.json"
_VERSION = re.compile(r"[0-9]+(?:\.[0-9]+){2}(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?")


def read_app_version(package: Path = APP_PACKAGE) -> str | None:
    try:
        manifest = json.loads(package.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    version = manifest.get("version") if isinstance(manifest, dict) else None
    if isinstance(version, str) and len(version) <= 128 and _VERSION.fullmatch(version):
        return version
    return None


APP_VERSION = read_app_version()
USER_AGENT = f"TrueDiv/{APP_VERSION or 'unknown'} (+https://github.com/NatanB4/truediv)"
