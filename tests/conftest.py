import json
from pathlib import Path

import pytest


@pytest.fixture(scope="session")
def package_version():
    manifest = Path(__file__).resolve().parents[1] / "overlay" / "package.json"
    return json.loads(manifest.read_text(encoding="utf-8"))["version"]
