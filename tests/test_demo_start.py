"""The demo (`TRUEDIV_DEMO=1 npm start`) opens in a clone even when the repository's catalog has expired."""

import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Timer
import time

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("age", ["current", "expired"])
def test_demo_starts_and_shows_values_whatever_the_catalog_age(tmp_path, age):
    cache = json.loads((ROOT / "data/cache/catalog.json").read_bytes())
    if age == "expired":
        cache["snapshot"]["fetched_at"] = "2026-01-01T00:00:00+00:00"
        for row in cache["items"]:
            row.pop("price_updated_at", None)
    (tmp_path / "data" / "cache").mkdir(parents=True)
    (tmp_path / "data" / "cache" / "catalog.json").write_text(json.dumps(cache), encoding="utf-8")
    process = subprocess.Popen([sys.executable, "-u", "-m", "truediv.demo"], cwd=tmp_path, text=True, encoding="utf-8",
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               env={**os.environ, "PYTHONPATH": str(ROOT), "PYTHONIOENCODING": "utf-8",
                                    # the demo creates temporary folders in the test's folder, outside the user's %TEMP%
                                    "TEMP": str(tmp_path), "TMP": str(tmp_path), "TMPDIR": str(tmp_path)})
    guard = Timer(60, process.kill)
    guard.start()
    try:
        process.stdin.write("".join(json.dumps({"cmd": cmd}) + "\n" for cmd in ("catalog", "history")))
        process.stdin.flush()
        messages = {}
        while not {"state", "catalog", "history"} <= messages.keys() and (line := process.stdout.readline()):
            message = json.loads(line)
            messages[message["type"]] = message
        _, errors = process.communicate(json.dumps({"cmd": "quit"}) + "\n")
    finally:
        guard.cancel()
    assert process.returncode == 0, errors
    runs, totals = messages["history"]["runs"], messages["history"]["totals"]  # the period totals, as in the engine (G1)
    live = totals["open"]
    assert live and live["seed"] == runs[0]["seed"] and runs[0]["active"], "o mapa em andamento vem à parte dos totais"
    assert totals["runs"] + 1 == len(runs) == messages["history"]["total"]
    for total, field in (("gross_divine", "loot_divine"), ("cost_divine", "cost_divine"), ("deaths", "deaths")):
        assert totals[total] + live[field] == pytest.approx(sum(run[field] for run in runs))
    assert totals["known"] == len(messages["state"]["runs"]) and totals["active"] == messages["state"]["session_info"]["id"]
    assert any(item["value_divine"] for item in messages["catalog"]["items"])
    assert any(run["loot_divine"] for run in messages["history"]["runs"])
    assert not list(tmp_path.glob("truediv-demo-*"))  # this run's temporary folder is deleted when the demo exits


def _demo(tmp_path):
    (tmp_path / "data" / "cache").mkdir(parents=True, exist_ok=True)
    (tmp_path / "data" / "cache" / "catalog.json").write_bytes((ROOT / "data/cache/catalog.json").read_bytes())
    return subprocess.Popen([sys.executable, "-u", "-m", "truediv.demo"], cwd=tmp_path, text=True, encoding="utf-8",
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                            env={**os.environ, "PYTHONPATH": str(ROOT), "PYTHONIOENCODING": "utf-8",
                                 "TEMP": str(tmp_path), "TMP": str(tmp_path), "TMPDIR": str(tmp_path)})


def _answers(process, *kinds):
    """The messages until all requested ones arrive."""
    found = {}
    while not set(kinds) <= found.keys() and (line := process.stdout.readline()):
        message = json.loads(line)
        found[message["type"]] = message
    return found


def test_demo_contract_for_unreadable_maps_and_inventory_quotes(tmp_path):
    process = _demo(tmp_path)
    guard = Timer(60, process.kill)
    guard.start()
    scope = {"session": 1, "range": "week", "league": "unknown"}
    actions = ("unreadable_preview", "unreadable_repair", "unreadable_delete")
    commands = [{"cmd": "unreadable_runs", **scope},
                *({"cmd": cmd, "key": "absent", "confirm": True, "maps": 1} for cmd in actions),
                {"cmd": "catalog", "scope": "label"},
                {"cmd": "sessions"}, {"cmd": "session_receipt", "session": 1}]
    try:
        state = _answers(process, "state")["state"]
        stdout, errors = process.communicate("".join(json.dumps(cmd) + "\n" for cmd in [*commands, {"cmd": "quit"}]))
    finally:
        guard.cancel()
        process.kill()
    assert process.returncode == 0, errors
    replies = {message.get("cmd", message["type"]): message for message in map(json.loads, stdout.splitlines())}
    assert state["inventory_unpriced"] is False
    assert state["session_prompt"]["unreadable"] == 0
    assert all("label" not in row for row in state["prices"]["categories"])
    items = {item["id"]: item for item in replies["catalog"]["items"]}
    assert items["tablet:Breach Precursor Tablet"]["category"] == "Tablets"
    sessions = replies["sessions"]["sessions"]
    assert sessions and all(row["unreadable"] == 0 for row in sessions)
    assert [row["name"] for row in sessions[1:]] == [
        "Runes of Aldur · T15 Waystones · Breach Tablets", "T15 Waystones", "Pit T15",
    ]
    assert [profile["name"] for profile in state["profiles"]] == ["T15 Breach"]
    all_stats = state["stats"]["periods"]["all"]
    assert {row["profile_name"] for row in all_stats["strategies"]} == {"T15 Breach", "Breach", None}
    assert {row["profile_name"] for row in all_stats["by_map"]} == {"T15 Breach", "Breach", None}
    assert [all_stats["noise"]["first_name"], all_stats["noise"]["second_name"]] == ["T15 Breach", "Breach"]
    assert replies["session_receipt"]["unreadable"] == 0
    assert replies["unreadable_runs"] == {"type": "unreadable_runs", **scope, "runs": []}
    for cmd in actions:
        assert replies[cmd] == {
            "type": "error", "cmd": cmd,
            "code": "engine.run.invalid", "params": {},
            "message": "Mapa inválido."
        }


@pytest.mark.parametrize("bad", ["[1, 2]", "7", "null", '"quit"', "nao e json", '{"sem": "cmd"}', '{"cmd": 5}', '{"cmd": ["x"]}',
                                 '{"cmd": null}', "[" * 5000])
def test_line_that_is_not_a_command_does_not_bring_the_demo_down(tmp_path, bad):
    process = _demo(tmp_path)
    guard = Timer(60, process.kill)
    guard.start()
    try:
        process.stdin.write(bad + "\n" + json.dumps({"cmd": "history"}) + "\n")
        process.stdin.flush()
        assert "history" in _answers(process, "history")  # the next command gets handled
        _, errors = process.communicate(json.dumps({"cmd": "quit"}) + "\n")
    finally:
        guard.cancel()
        process.kill()
    assert process.returncode == 0, errors


def test_error_of_the_demo_says_which_command_it_answers(tmp_path):
    process = _demo(tmp_path)
    guard = Timer(60, process.kill)
    guard.start()
    try:
        process.stdin.write(json.dumps({"cmd": "profile_delete", "id": True, "confirm": True}) + "\n" + json.dumps({"cmd": "history"}) + "\n")
        process.stdin.flush()
        found = _answers(process, "error", "history")
        process.communicate(json.dumps({"cmd": "quit"}) + "\n")
    finally:
        guard.cancel()
        process.kill()
    assert found["error"] == {
        "type": "error",
        "code": "engine.cost.profile_invalid", "params": {},
        "message": "Estratégia inválida.", "cmd": "profile_delete"
    }
    assert "cmd" not in found["history"]


def test_demo_that_is_killed_leaves_one_folder_and_the_next_one_does_not_touch_it_while_it_lives(tmp_path):
    from truediv import demo_folder

    first = _demo(tmp_path)
    guard = Timer(60, first.kill)
    guard.start()
    try:
        assert "state" in _answers(first, "state")
        mine, = tmp_path.glob("truediv-demo-*")  # previously: four folders per run
        later = os.stat(mine).st_mtime + demo_folder.GRACE_SECONDS + 60
        assert demo_folder.sweep(tmp_path, later) == 0 and (mine / "demo.db").exists()  # live: nobody deletes it
        first.kill()
        first.wait(30)
        assert mine.exists()  # force-killed, so it did not delete its own folder
        deadline = time.monotonic() + 20
        while mine.exists() and time.monotonic() < deadline:  # antivirus may still hold a file of the process that just died
            demo_folder.sweep(tmp_path, later)
            time.sleep(0.1)
        assert not mine.exists()
    finally:
        guard.cancel()
        first.kill()
        first.communicate()
