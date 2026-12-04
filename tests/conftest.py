import functools
import json
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def simulated_game_process():
    """The synthetic PIDs from Client.txt exist by default regardless of the machine's processes."""
    from truediv import engine

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(engine, "Health", functools.partial(engine.Health, alive=lambda pid: True if pid else None))
        yield


@pytest.fixture(scope="session")
def package_version():
    manifest = Path(__file__).resolve().parents[1] / "overlay" / "package.json"
    return json.loads(manifest.read_text(encoding="utf-8"))["version"]
