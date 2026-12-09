"""App version shared by HTTP and the support bundle."""

import json
from pathlib import Path
import re

# PyInstaller bundles the same manifest alongside the modules at the same relative path.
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


def release_version(value: object) -> str | None:
    """Only stable MAJOR.MINOR.PATCH versions may be advertised to installed apps."""
    pattern = r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}"
    if isinstance(value, str) and len(value) <= 128 and re.fullmatch(pattern, value):
        return value
    return None


APP_VERSION = read_app_version()
USER_AGENT = f"TrueDiv/{APP_VERSION or 'unknown'} (+https://github.com/NatanB4/truediv)"
