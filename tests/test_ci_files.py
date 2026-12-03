"""O que o CI roda: nada fica de fora calado (gatilhos do Windows, um resultado por hash, lista de testes do overlay)."""
from fnmatch import fnmatch
import json
from pathlib import Path
import re
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
# Documentação e configuração da raiz ficam fora dos gatilhos de execução do Windows.
# Inclui documentos internos da raiz que acompanham o desenvolvimento.
NOT_WINDOWS = {"docs", "overlay", "AGENTS.md", "CLAUDE.md", "README.md", "LICENSE", "LICENSE-EXCEPTION", "README.pt-BR.md", "CHANGELOG.md", "CODE_OF_CONDUCT.md", "CONTRIBUTING.md", "SECURITY.md", "Dockerfile", "railway.json",
               "ruff.toml", ".dockerignore", ".env.example", ".gitignore", ".github"}


def _workflow(name: str) -> str:
    return (WORKFLOWS / name).read_text(encoding="utf-8")


def _tracked() -> list[str]:
    if shutil.which("git") is None or not (ROOT / ".git").exists():
        pytest.skip("fora de um checkout do git")
    p = subprocess.run(["git", "-C", str(ROOT), "-c", "core.quotepath=off", "ls-files"], capture_output=True, text=True,
                       encoding="utf-8")
    assert p.returncode == 0, p.stderr
    return p.stdout.splitlines()


def _blocks(text: str, section: str) -> dict[str, str]:
    """As chaves de primeiro nível de uma seção do YAML (`on`, `jobs`), qualquer que seja o nome, com o corpo de cada uma."""
    body = re.search(rf"^{section}:\n((?:(?:[ #].*)?\n)+)", text, re.M)[1]
    parts = re.split(r"^  (?=[^\s#])", body, flags=re.M)[1:]
    return {re.match(r"""["']?([^"':]+)""", part)[1]: part.split("\n", 1)[1] for part in parts}


# --- gatilhos ------------------------------------------------------------------------------------------
def test_ci_runs_on_every_push_and_pull_request():
    on = _blocks(_workflow("ci.yml"), "on")
    assert set(on) == {"push", "pull_request"} and all(body.strip() == "" for body in on.values()), "sem filtro nenhum"


def test_windows_runs_on_main_on_pull_requests_and_by_hand():
    on = {k: [x.strip() for x in body.splitlines() if x.strip()] for k, body in _blocks(_workflow("windows.yml"), "on").items()}
    assert set(on) == {"push", "pull_request", "workflow_dispatch"} and on["workflow_dispatch"] == []
    assert on["push"][:2] == ["branches: [main]", "paths: &code"] and all(x.startswith('- "') for x in on["push"][2:])
    assert on["pull_request"] == ["paths: *code"]  # os mesmos caminhos do push, de qualquer branch


@pytest.mark.parametrize("name", ["ci.yml", "windows.yml"])
def test_both_systems_run_the_whole_suite_but_the_timing(name):
    runs = re.findall(r"^\s+- run: (.*pytest.*)$", _workflow(name), re.M)
    assert runs == ['python -m pytest -m "not timing" -rs']


@pytest.mark.parametrize("extra", ["pos-teste", "job_2", "'com aspas'", "a.b"])
def test_job_of_any_name_is_seen(extra):
    text = f"on:\n  push:\n\njobs:\n  # um comentário\n  python:\n    timeout-minutes: 10\n\n  {extra}:  # nota\n    steps: []\n"
    assert list(_blocks(text, "jobs")) == ["python", extra.strip("'")] and list(_blocks(text, "on")) == ["push"]
    assert "timeout-minutes" not in _blocks(text, "jobs")[extra.strip("'")]


# --- gatilhos do Windows --------------------------------------------------------------------------------
def test_every_root_entry_triggers_windows_or_is_declared_out():
    paths = re.findall(r'^\s+- "([^"]+)"(?:\s+#.*)?$', _workflow("windows.yml"), re.M)
    assert {"data/**", ".gitattributes", ".github/workflows/windows.yml"} <= set(paths)
    root = {line.split("/")[0] for line in _tracked()}
    covered = {r for r in root if any(p == f"{r}/**" or fnmatch(r, p) for p in paths)}
    assert root - covered - NOT_WINDOWS == set() and covered & NOT_WINDOWS == set()


# --- um resultado por hash ------------------------------------------------------------------------------
def _concurrency(name: str, event: str, ref: str, sha: str) -> tuple[str, bool]:
    """(grupo, cancela o que está rodando?) que o GitHub calcularia: as expressões são só `&&`, `||` e `==`."""
    text = re.search(r"^concurrency:\n((?:  .+\n)+)", _workflow(name), re.M)[1]
    values = {"github.event_name": event, "github.ref": ref, "github.sha": sha}

    def expand(raw: str) -> str:
        def one(m):
            expr = m[1]
            for k, v in values.items():
                expr = expr.replace(k, repr(v))
            return str(eval(expr.replace("&&", " and ").replace("||", " or "), {"__builtins__": {}}))  # noqa: S307
        return re.sub(r"\$\{\{(.+?)\}\}", one, raw)

    group = expand(re.search(r"group: (.+)", text)[1])
    cancel = re.search(r"cancel-in-progress: (.+)", text)
    return group, bool(cancel) and expand(cancel[1]).strip().lower() == "true"


@pytest.mark.parametrize("name", ["ci.yml", "windows.yml"])
def test_every_push_on_main_gets_its_own_result(name):
    """Mesmo sem `cancel-in-progress`, o GitHub só guarda UMA execução à espera por grupo: a do meio era cancelada."""
    groups = {_concurrency(name, "push", "refs/heads/main", sha)[0] for sha in ("a1", "b2", "c3")}
    assert len(groups) == 3


def test_manual_windows_runs_do_not_cancel_each_other():
    groups = {_concurrency("windows.yml", "workflow_dispatch", "refs/heads/x", sha)[0] for sha in ("a1", "b2", "c3")}
    assert len(groups) == 3


@pytest.mark.parametrize("name", ["ci.yml", "windows.yml"])
def test_new_push_on_a_pull_request_cancels_the_old_one(name):
    """Minuto de repositório privado: no PR, só o último hash importa."""
    runs = {_concurrency(name, "pull_request", "refs/pull/1/merge", sha) for sha in ("a1", "b2")}
    assert len(runs) == 1 and runs.pop()[1] is True


# --- minutos --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name", sorted(p.name for p in WORKFLOWS.glob("*.yml")))
def test_every_job_has_a_short_timeout(name):
    """Sem `timeout-minutes`, um teste travado gasta 360 minutos do repositório privado (o dobro no Windows)."""
    jobs = _blocks(_workflow(name), "jobs")
    assert jobs
    for job, body in jobs.items():
        limit = re.search(r"^    timeout-minutes: (\d+)\b", body, re.M)
        assert limit and int(limit[1]) <= 15, job


# --- testes do overlay ----------------------------------------------------------------------------------
def test_every_overlay_test_file_is_in_the_npm_test_list():
    """O `npm test` lista arquivo por arquivo: um `tools/*_test.mjs` fora da linha era ignorado sem aviso."""
    script = json.loads((ROOT / "overlay/package.json").read_text(encoding="utf-8"))["scripts"]["test"]
    listed = re.findall(r"\.\./tools/(\S+\.mjs)", script)
    on_disk = {p.name for p in (ROOT / "tools").glob("*_test.mjs")}
    assert on_disk and script.startswith("node --test ") and len(listed) == len(set(listed))
    assert on_disk - set(listed) == set(), "arquivo de teste fora da linha `test` do overlay/package.json"
    assert set(listed) - on_disk == set(), "a linha `test` aponta para arquivo que não existe"


def test_no_overlay_test_lives_outside_tools():
    names = [f for f in _tracked() if re.search(r"(_test|\.test|\.spec)\.(mjs|cjs|js|ts)$", f)]
    assert names and [f for f in names if not re.fullmatch(r"tools/[^/]+_test\.mjs", f)] == []
