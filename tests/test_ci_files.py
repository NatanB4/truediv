"""Protect the delivery workflow and the overlay test list."""
import json
from pathlib import Path
import re
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"


def _tracked() -> list[str]:
    if shutil.which("git") is None or not (ROOT / ".git").exists():
        pytest.skip("fora de um checkout do git")
    p = subprocess.run(["git", "-C", str(ROOT), "-c", "core.quotepath=off", "ls-files"], capture_output=True, text=True,
                       encoding="utf-8")
    assert p.returncode == 0, p.stderr
    return p.stdout.splitlines()


def _section(text: str, name: str) -> list[str]:
    body = re.search(rf"^{name}:\n((?:[ \t].*\n|\n)*)", text, re.M)
    assert body, name
    return [line for line in body[1].splitlines() if line.strip() and not line.lstrip().startswith("#")]


def test_ci_triggers_for_main_delivery_pushes_pull_requests_and_manual_runs():
    workflow = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
    assert _section(workflow, "on") == [
        "  push:",
        '    branches: ["main", "ci/**"]',
        "  pull_request:",
        "  workflow_dispatch:",
    ]


def test_ci_cancels_superseded_runs_per_ref_with_read_only_access():
    workflow = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
    assert _section(workflow, "permissions") == ["  contents: read"]
    assert _section(workflow, "concurrency") == [
        "  group: ci-${{ github.ref }}",
        "  cancel-in-progress: true",
    ]


def _jobs() -> dict[str, str]:
    workflow = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
    jobs = re.split(r"^  (\w+):\n", "\n".join(_section(workflow, "jobs")), flags=re.M)
    return dict(zip(jobs[1::2], jobs[2::2], strict=True))


def _steps(job: str) -> list[list[str]]:
    return [step.splitlines() for step in re.split(r"^      - ", job, flags=re.M)[1:]]


def test_ci_has_two_windows_jobs():
    assert {path.name for path in WORKFLOWS.glob("*.y*ml")} == {"ci.yml"}
    assert (WORKFLOWS / "ci.yml").read_text(encoding="utf-8").startswith("name: CI\n")
    jobs = _jobs()
    assert set(jobs) == {"lint", "pytest"}
    assert all("    runs-on: windows-latest" in job.splitlines() for job in jobs.values())


def test_lint_caches_dependencies_and_checks_ruff_before_the_overlay():
    steps = _steps(_jobs()["lint"])
    assert [step[0] for step in steps] == [
        "uses: actions/checkout@v4",
        "uses: actions/setup-python@v5",
        "run: pip install -r requirements-dev.txt",
        "run: ruff check .",
        "uses: actions/setup-node@v4",
        "run: npm ci",
        "run: npm run format:check",
        "run: npm run lint",
        "run: npm test",
        "run: npm run build",
    ]
    assert steps[1][2:] == [
        '          python-version: "3.12"',
        "          cache: pip",
        "          cache-dependency-path: requirements-dev.txt",
    ]
    assert steps[4][2:] == [
        "          node-version: 22",
        "          cache: npm",
        "          cache-dependency-path: overlay/package-lock.json",
    ]
    assert all("        working-directory: overlay" in step for step in steps[5:])
    assert '          HUSKY: "0"' in steps[5]


def test_pytest_runs_all_three_shards_without_cancelling_on_a_failure():
    job = _jobs()["pytest"]
    assert job.splitlines()[1:6] == [
        "    timeout-minutes: 25",
        "    strategy:",
        "      fail-fast: false",
        "      matrix:",
        '        shard: ["1/3", "2/3", "3/3"]',
    ]
    steps = _steps(job)
    assert [step[0] for step in steps] == [
        "uses: actions/checkout@v4",
        "uses: actions/setup-python@v5",
        "run: pip install -r requirements.txt -r requirements-feed.txt",
        'run: python -m pytest -m "not timing" -rs --durations=15',
    ]
    assert steps[1][2:] == [
        '          python-version: "3.12"',
        "          cache: pip",
        "          cache-dependency-path: |",
        "            requirements.txt",
        "            requirements-feed.txt",
    ]
    assert steps[-1][1:] == [
        "        env:",
        "          TRUEDIV_SHARD: ${{ matrix.shard }}",
    ]


def test_every_overlay_test_file_is_in_the_npm_test_list():
    """The `npm test` command lists files individually. A `tools/*_test.mjs` outside that line was silently ignored."""
    script = json.loads((ROOT / "overlay/package.json").read_text(encoding="utf-8"))["scripts"]["test"]
    listed = re.findall(r"\.\./tools/(\S+\.mjs)", script)
    on_disk = {p.name for p in (ROOT / "tools").glob("*_test.mjs")}
    assert on_disk and script.startswith("node --test ") and len(listed) == len(set(listed))
    assert on_disk - set(listed) == set(), "arquivo de teste fora da linha `test` do overlay/package.json"
    assert set(listed) - on_disk == set(), "a linha `test` aponta para arquivo que não existe"


def test_no_overlay_test_lives_outside_tools():
    names = [f for f in _tracked() if re.search(r"(_test|\.test|\.spec)\.(mjs|cjs|js|ts)$", f)]
    assert names and [f for f in names if not re.fullmatch(r"tools/[^/]+_test\.mjs", f)] == []
