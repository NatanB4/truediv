"""Exercise file-based sharding through pytest's collection entry point."""
from collections import Counter
import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
SAMPLE = [
    "test_app_version.py",
    "test_area_level_loading.py",
    "test_ci_files.py",
    "test_db_busy.py",
    "test_layout.py",
    "test_runs.py",
]


def _collect(shard: str | None = None) -> list[str]:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    if shard is None:
        env.pop("TRUEDIV_SHARD", None)
    else:
        env["TRUEDIV_SHARD"] = shard
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-o", "addopts=", "--collect-only", "-q",
         *(f"tests/{name}" for name in SAMPLE)],
        cwd=ROOT, env=env, capture_output=True, encoding="utf-8", timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return [line for line in result.stdout.splitlines() if line.startswith("tests/") and "::" in line]


def test_shards_partition_collection_without_splitting_files():
    full = _collect()
    shards = [_collect(f"{index}/3") for index in range(1, 4)]
    assert len(full) > len(SAMPLE)
    assert all(shards)
    assert Counter(node for shard in shards for node in shard) == Counter(full)

    files = {node.split("::", 1)[0] for node in full}
    assert files == {f"tests/{name}" for name in SAMPLE}
    assert sum(len({node.split("::", 1)[0] for node in shard}) for shard in shards) == len(files)
