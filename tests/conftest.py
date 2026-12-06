from datetime import UTC, datetime
import functools
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

import pytest


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    shard = os.environ.get("TRUEDIV_SHARD")
    if shard is None:
        return

    try:
        index, count = map(int, shard.split("/"))
        if not 1 <= index <= count:
            raise ValueError
    except ValueError as error:
        raise pytest.UsageError("TRUEDIV_SHARD must be k/n with 1 <= k <= n") from error

    selected, deselected = [], []
    for item in items:
        # Pytest's file node ID is relative to the root and uses forward slashes.
        path = item.nodeid.split("::", 1)[0]
        digest = hashlib.sha256(path.encode("utf-8")).digest()
        bucket = int.from_bytes(digest, "big") % count
        (selected if bucket == index - 1 else deselected).append(item)
    items[:] = selected
    if deselected:
        config.hook.pytest_deselected(items=deselected)


@pytest.fixture
def deny_windows_file_creation():
    """Deny writes for the current token and return the action that removes the deny rule."""
    def deny(folder: Path):
        system32 = Path(os.environ["SystemRoot"]) / "System32"
        run = functools.partial(subprocess.run, check=True, capture_output=True,
                                creationflags=subprocess.CREATE_NO_WINDOW, timeout=10)
        account = run([system32 / "whoami.exe", "/user", "/fo", "csv", "/nh"])
        sid = re.search(rb'"(S-1-(?:[0-9]+-)*[0-9]+)"', account.stdout)
        assert sid is not None, "whoami did not report the current user's SID"
        trustee = "*" + sid[1].decode("ascii")
        icacls = system32 / "icacls.exe"
        run([icacls, folder, "/deny", f"{trustee}:(WD,AD)"])
        return lambda: run([icacls, folder, "/remove:d", trustee])

    return deny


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


@pytest.fixture
def feed_market_clock(monkeypatch):
    """Use the same November 2026 clock as the synthetic market overviews."""
    from truediv import quote_age

    monkeypatch.setattr(quote_age, "now", lambda: datetime(2026, 11, 27, 12, tzinfo=UTC))
