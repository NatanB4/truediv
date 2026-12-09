import subprocess
import sys
from pathlib import Path

from client_log_fixture import ClientLog, HIDEOUT, MAP, OTHER_MAP, TOWN

TOOL = Path(__file__).resolve().parents[1] / "tools" / "replay_client_log.py"
LOGIN = "Connected to synthetic-2.login.pathofexile2.com in 42ms."
BRANCH_COUNTS = """\
kept lines: 43
kept area generations: 11
kept scenes: 11
kept area loads: 11
kept game openings: 4
kept logins: 6
game openings: 4
logins after an opening: 4
relogs: 2
game exits inside a map: 3
next map same instance within 30 min: 1
next map same instance after 30 min: 1
next map other instance: 1
relogs inside a map: 2
relogs with next map same instance: 1
relogs with next map other instance: 1
held reads proven: 1
held reads unproven: 1
runs created: 4
cost charges: 4
runs with more than one entry: 1
"""


def make_log(path):
    log = ClientLog(path)
    log.append("Synthetic game opening")
    log.append(f"#SyntheticCharacter: {LOGIN}")
    log.append(LOGIN)
    log.visit(HIDEOUT)
    log.visit(MAP)
    log.pid += 1
    log.append("Synthetic game opening")
    log.append(LOGIN)
    log.visit(HIDEOUT)
    log.visit(MAP)
    log.append(LOGIN)
    log.visit(HIDEOUT)
    log.visit(MAP)
    log.append(LOGIN)
    log.visit(TOWN)
    log.visit(OTHER_MAP)
    log.pid += 1
    log.append("Synthetic game opening")
    log.append(LOGIN)
    log.visit(HIDEOUT)
    log.visit(OTHER_MAP, seconds=31 * 60)
    log.pid += 1
    log.append("Synthetic game opening")
    log.append(LOGIN)
    log.visit(MAP)


def invoke(*args):
    return subprocess.run([sys.executable, TOOL, *args], capture_output=True, text=True, check=False)


def test_replay_stream_reports_only_counts_and_numeric_boundaries(tmp_path):
    client, boundaries = tmp_path / "Client.txt", tmp_path / "boundaries.txt"
    make_log(client)
    before = client.read_bytes()
    result = invoke(client, "--boundaries", boundaries)
    assert (result.returncode, result.stdout, result.stderr) == (0, BRANCH_COUNTS, "")
    assert boundaries.read_text(encoding="ascii") == "8 23 3 2 1\n30 30 1 1 1\n38 38 1 1 1\n43 43 1 0 1\n"
    assert client.read_bytes() == before


def test_compare_counts_boundary_matches_merges_and_splits_in_both_directions(tmp_path):
    before, after = tmp_path / "before.txt", tmp_path / "after.txt"
    before.write_text("8 8 1 1 1\n16 23 2 1 1\n30 30 1 1 1\n", encoding="ascii")
    after.write_text("8 23 3 2 1\n30 30 1 1 1\n", encoding="ascii")
    result = invoke("--compare", before, after)
    assert (result.returncode, result.stdout, result.stderr) == (0, "matches: 1\nmerges: 1\nsplits: 0\n", "")
    result = invoke("--compare", after, before)
    assert (result.returncode, result.stdout, result.stderr) == (0, "matches: 1\nmerges: 0\nsplits: 1\n", "")


def test_replay_does_not_replace_input_or_echo_invalid_boundary_contents(tmp_path):
    client = tmp_path / "Client.txt"
    make_log(client)
    before = client.read_bytes()
    result = invoke(client, "--boundaries", client)
    assert result.returncode != 0 and client.read_bytes() == before
    assert "Client.txt" not in result.stderr and not result.stdout
    result = invoke("--compare", client, client)
    assert result.returncode != 0 and "Synthetic" not in result.stderr and not result.stdout


def test_unexpected_replay_failure_outputs_only_a_generic_message(monkeypatch, capsys, tmp_path):
    from tools import replay_client_log

    client = tmp_path / "Client.txt"
    make_log(client)

    def fail(*_):
        raise RuntimeError("2026/11/01 15:00:04 SyntheticCharacter MapPit seed 7")

    monkeypatch.setattr(replay_client_log.Replay, "consume", fail)
    monkeypatch.setattr(sys, "argv", [str(TOOL), str(client)])
    assert replay_client_log.main() == 1
    assert capsys.readouterr() == ("", "Could not read the input or create the boundary file.\n")
