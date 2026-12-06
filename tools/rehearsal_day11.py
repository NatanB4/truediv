"""Run with python -m tools.rehearsal_day11 [--save-evidence]. Prints JSON checks and uses fresh temporary data."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta
import json
from math import isclose
import os
from pathlib import Path
from queue import Empty, Queue
from shutil import copyfile
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, build_opener

from tools.rehearsal_day11_fixture import HIDEOUT, NEW, OLD, PIT, QUANTITIES, ROOT, UNKNOWN, NoRedirect
from tools.rehearsal_day11_fixture import below_normal, prepare_art, price_server
from truediv.area_classification import AreaKind, classify_area

EVIDENCE = ROOT / ".delegar" / "ensaio-11"


class Dashboard:
    def __init__(self, process, trace):
        self.process, self.trace = process, trace
        self.messages = Queue()
        self.reader = Thread(target=self.read, daemon=True)
        self.reader.start()

    def read(self):
        try:
            for line in self.process.stdout:
                self.messages.put(json.loads(line))
        finally:
            self.messages.put(None)

    def send(self, cmd, **fields):
        message = {"cmd": cmd, **fields}
        self.trace.append({"command": message})
        print(json.dumps(message), file=self.process.stdin, flush=True)

    def wait(self, kind, accepts=lambda _message: True, *, timeout=12):
        deadline = monotonic() + timeout
        while (left := deadline - monotonic()) > 0:
            try:
                message = self.messages.get(timeout=left)
            except Empty:
                break
            if message is None:
                raise RuntimeError(f"Dashboard bridge exited before {kind}")
            self.trace.append(message)
            if message["type"] == kind and accepts(message):
                return message
        raise TimeoutError(f"Dashboard did not publish the requested {kind}")

    def state(self, accepts=lambda _message: True):
        self.send("state")
        return self.wait("state", accepts, timeout=22)

    def choose(self, league):
        self.send("league_set", league=league)
        return self.state(lambda state: state["league"]["id"] == league and state["league"]["confirmed"])

    def refresh(self):
        self.send("refresh_prices")
        reply = self.wait("price_refresh", lambda message: message["status"] != "running")
        return reply, self.state(lambda state: not state["prices"]["refreshing"])

    def history(self):
        self.send("history", range="all", session="all")
        return self.wait("history", lambda message: message["range"] == "all")

    def stats(self, league):
        self.send("stats", league=league)
        return self.wait("stats", lambda message: message["league"] == league)["periods"]["all"]


@contextmanager
def dashboard(folder, base, trace, log):
    environment = {**os.environ, "PYTHONPATH": str(ROOT), "PYTHONIOENCODING": "utf-8", "NODE_OPTIONS": ""}
    flags = subprocess.CREATE_NO_WINDOW | 0x4000 if os.name == "nt" else 0
    with (folder / log).open("w+", encoding="utf-8") as stderr:
        with subprocess.Popen(
            ["node", str(ROOT / "tools" / "rehearsal_day11_bridge.cjs"), sys.executable,
             str(ROOT / "tools" / "rehearsal_day11_fixture.py"), str(folder), base],
            cwd=folder, env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr,
            text=True, encoding="utf-8", creationflags=flags,
        ) as process:
            client = Dashboard(process, trace)
            try:
                client.wait("state", timeout=25)
                yield client
            finally:
                process.stdin.close()
                try:
                    code = process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                    raise
                finally:
                    client.reader.join(timeout=2)
                if code:
                    stderr.seek(0)
                    raise RuntimeError(f"Dashboard bridge exited with {code}: {stderr.read()}")


class Replay:
    def __init__(self, log):
        self.log = log
        self.at = None
        self.log.touch()

    def append(self, seconds, *lines):
        if self.at is None:
            self.at = datetime.now().astimezone().replace(microsecond=0) - timedelta(seconds=95)
        self.at += timedelta(seconds=seconds)
        with self.log.open("a", encoding="utf-8") as stream:
            prefix = f"{self.at:%Y/%m/%d %H:%M:%S} 123794375 2caa22f9 [DEBUG Client 34116] "
            stream.write("".join(f"{prefix}{line}\n" for line in lines))

    def area(self, seconds, area, seed, *, loading=False):
        scene = {HIDEOUT: "Saints End Monastery Hideout", PIT: "Pit"}.get(area, "Conqueror Vault")
        level = 65 if area == HIDEOUT else 79
        lines = [f'Generating level {level} area "{area}" with seed {seed}', f"[SCENE] Set Source [{scene}]"]
        self.append(seconds, *lines)
        if not loading:
            self.loaded(scene)

    def loaded(self, scene):
        self.append(0, f"[LOADING SCREEN] ({scene}) Duration = 2.50205 seconds")


def item_rows(run):
    return {row["id"]: {key: row[key] for key in ("quantity", "unit", "unpriced", "reason")} for row in run.get("loot", [])}


def expected_items(units):
    return {
        key: {"quantity": quantity, "unit": unit, "unpriced": quantity if unit is None else 0,
              "reason": "unpriced" if unit is None else "wide_range" if key in {"exalted", "chaos"} else None}
        for (key, quantity), unit in zip(QUANTITIES.items(), units, strict=True)
    }


def saved_runs(history):
    return {run["seed"]: {"league": run["league"], "deaths": run["deaths"], "items": item_rows(run),
                          "profit": run["profit_divine"]} for run in history["runs"]}


class Rehearsal:
    def __init__(self, folder, art):
        self.folder, self.art = folder, art
        self.replay = Replay(folder / "Client.txt")
        self.checks, self.trace = [], []

    def check(self, name, expected, actual, *, art=False):
        match = (isclose(actual, expected, rel_tol=1e-8)
                 if isinstance(expected, float) and isinstance(actual, (int, float)) else actual == expected)
        self.checks.append({"id": name, "status": "skipped" if art and not self.art else "passed" if match else "failed",
                            "art": art, "expected": expected, "actual": actual})

    def hideout(self, client, seed, seconds, *, baseline=False):
        self.replay.area(seconds, HIDEOUT, seed)
        return self.wait_hideout(client, baseline=baseline)

    def wait_hideout(self, client, *, baseline=False):
        phases = {"base"} if baseline else {"base", "done", "pending", "failed"}
        return client.state(lambda state: state["location"] == "hideout"
                            and (not self.art or (state["capture"] or {}).get("phase") in phases))

    def play(self, client, stage, seed, back_seed, duration, league, units, confidence):
        self.replay.area(2, PIT, seed)
        live = client.state(lambda state: state["location"] == "map" and (state["current"] or {}).get("seed") == seed)
        self.check(f"{stage}-map", ["waiting", league, True],
                   [live["current"]["state"], live["current"]["league"], live["current"]["league_confirmed"]])
        state = self.hideout(client, back_seed, duration)
        run = state["current"]
        capture = state["capture"] or {}
        self.check(f"{stage}-return", ["confirmed", "done", None], [run["state"], capture.get("phase"), capture.get("reason")], art=True)
        self.check(f"{stage}-items", expected_items(units), item_rows(run), art=True)
        self.check(f"{stage}-confidence", confidence, run["confidence"]["level"], art=True)
        expected = sum(count * (value or 0) for count, value in zip(QUANTITIES.values(), units, strict=True))
        self.check(f"{stage}-profit", expected, run["profit_divine"], art=True)
        return state

    def totals(self, stage, state, loot, counted_profit, counted_seconds):
        stats = state["stats"]["session"]
        self.check(f"{stage}-session-loot", loot, state["session"]["loot_divine"], art=True)
        self.check(f"{stage}-session-rate-seconds", counted_seconds, stats["rate_map_seconds"], art=True)
        self.check(f"{stage}-session-div-hour", counted_profit * 3600 / counted_seconds, stats["div_per_hour_map"], art=True)

    def run(self):
        with price_server() as server:
            base = server.base
            self.requests = server.requests
            with dashboard(self.folder, base, self.trace, "engine.stderr") as client:
                client.state(lambda state: [row["id"] for row in state["league"]["available"]] == [OLD])
                client.choose(OLD)
                old_prices = client.state(lambda state: state["prices"]["loaded"])["prices"]
                self.check("old-snapshot", OLD, old_prices["league"])
                self.hideout(client, 1, 0, baseline=True)
                state = self.play(client, "old", 101, 2, 65, OLD, (1, .02, .04, .08, .8), "approx")
                self.totals("old", state, 2.16, 2.16, 65)

                server.stage = "not_found"
                opener = build_opener(ProxyHandler({}), NoRedirect())
                try:
                    with opener.open(f"{base}/prices.json?{urlencode({'league': NEW})}", timeout=3) as response:
                        status = response.status
                except HTTPError as error:
                    status = error.code
                    error.close()
                client.send("league_set", league=NEW)
                rejected = client.wait("error")
                self.check("league-404", [404, "engine.league.not_listed"], [status, rejected["code"]])

                server.stage = "waiting_for_data"
                retired = client.state(lambda state: state["league"]["retired"])
                self.check("old-retired", [OLD, [NEW]],
                           [retired["league"]["id"], [row["id"] for row in retired["league"]["available"]]])
                # A still-pending return retains its old quotes until it is read or the player switches leagues.
                self.check("retired-price-suspension", retired["current"]["state"] == "waiting", retired["prices"]["loaded"])
                # The character is changing. Prevent the simulated desktop from offering old inventory after selection.
                self.replay.area(3, HIDEOUT, 3, loading=True)
                client.state(lambda state: state["location"] == "loading")
                client.choose(NEW)
                reply, state = client.refresh()
                self.check("waiting-notice", ["engine.price.awaiting_snapshot", "awaiting_snapshot", False],
                           [reply["code"], state["prices"]["updates"]["ninja"], state["prices"]["loaded"]])
                self.replay.loaded("Saints End Monastery Hideout")
                state = self.wait_hideout(client, baseline=True)
                self.check("new-character-baseline", 0, (state["capture"] or {}).get("items"), art=True)
                state = self.play(client, "waiting", 102, 4, 15, NEW, (1, None, None, None, None), "unknown")
                self.totals("waiting", state, 3.16, 2.16, 65)

                server.stage = "partial"
                _, state = client.refresh()
                self.check("partial-notice", ["UniqueAccessories"], state["prices"].get("pending_categories"))
                state = self.play(client, "partial", 103, 5, 15, NEW, (1, .01, .02, None, None), "approx")
                self.totals("partial", state, 4.30, 3.30, 80)

                server.stage = "ok"
                _, state = client.refresh()
                self.check("ok-notice", [True, None, None], [state["prices"]["loaded"], state["prices"].get("pending_categories"),
                                                            state["prices"]["updates"]["ninja"]])
                state = self.play(client, "ok", 104, 6, 15, NEW, (1, .01, .02, .04, .4), "approx")
                self.totals("ok", state, 5.88, 4.88, 95)
                self.check("read-confidence", [None, "wide_range"], [item_rows(state["current"]).get(item, {}).get("reason")
                                                                    for item in ("divine", "exalted")], art=True)
                old_stats = client.stats(OLD)
                new_stats = client.stats(NEW)
                self.check("old-div-hour", 2.16 * 3600 / 65, old_stats["by_map"][0]["div_per_hour_map"]
                           if old_stats["by_map"] else None, art=True)
                self.check("short-new-div-hour", [[15, None, None]],
                           [[row["map_seconds"], row["div_per_hour_map"], row["div_per_hour_real"]]
                            for row in new_stats["by_map"]], art=True)
                self.check("mixed-session-banner-input", {OLD: 1, NEW: 3}, {row["league"]: row["maps"]
                                                                           for row in state["league"]["session"]})

                self.transitions(client)
                before = saved_runs(client.history())
                self.check("waiting-prices-preserved", expected_items((1, None, None, None, None)), before[102]["items"], art=True)
                server.stage = "unavailable"
                reply, state = client.refresh()
                seen = any(row["league"] == NEW and row["status"] == 503 for row in server.requests)
                self.check("outage-503", [True, "engine.price.failed_cached", "failed", True],
                           [seen, reply["code"], state["prices"]["updates"]["ninja"], state["prices"]["loaded"]])
                server.shutdown()
                server.server_close()
                reply, _ = client.refresh()
                self.check("disconnected", "engine.price.failed_cached", reply["code"])
                self.check("saved-history", before, saved_runs(client.history()))
        with dashboard(self.folder, base, self.trace, "restart.stderr") as reopened:
            after = saved_runs(reopened.history())
            self.check("reopened-history", before, after)
            state = reopened.state()
            self.check("reopened-price-cache", [NEW, True], [state["prices"]["league"], state["prices"]["loaded"]])
        return {"art": self.art, "checks": self.checks}

    def transitions(self, client):
        self.replay.area(2, PIT, 105)
        client.state(lambda state: state["location"] == "map" and state["current"]["seed"] == 105)
        self.replay.area(5, UNKNOWN, 9001)
        unknown = client.state(lambda state: state["location"] == "other")
        self.check("unknown-area", [AreaKind.UNKNOWN, "waiting", "unclassified_transition", {}],
                   [classify_area(UNKNOWN), unknown["current"]["state"], unknown["capture"]["reason"], item_rows(unknown["current"])])
        self.replay.area(2, PIT, 106, loading=True)
        client.state(lambda state: state["location"] == "loading")
        self.replay.area(2, PIT, 107)
        state = client.state(lambda state: state["location"] == "map" and state["current"]["seed"] == 107)
        self.check("canceled-load", [107, 105, 104, 103, 102, 101], [row["seed"] for row in state["runs"]])
        uncertain = next(row for row in state["runs"] if row["seed"] == 105)
        self.check("unknown-no-credit", ["partial", {}, NEW], [uncertain["state"], item_rows(uncertain), uncertain["league"]])
        self.replay.append(5, ": RehearsalExile has been slain.")
        client.state(lambda state: state["current"]["deaths"] == 1)
        final = self.hideout(client, 7, 2)
        self.check("death", [1, NEW], [final["current"]["deaths"], final["current"]["league"]])
        self.check("death-return", ["partial", "no_base", {}],
                   [final["current"]["state"], (final["capture"] or {}).get("reason"), item_rows(final["current"])], art=True)
        self.check("replay-timestamps", 0, final["health"]["log"]["times_fixed"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--save-evidence", action="store_true", help=f"Write evidence under {EVIDENCE.relative_to(ROOT)}")
    art = parser.add_mutually_exclusive_group()
    art.add_argument("--without-art", action="store_true")
    art.add_argument("--with-art", action="store_true", help="Use the official art cache when available (default)")
    args = parser.parse_args()
    below_normal()
    with TemporaryDirectory(prefix="truediv-rehearsal-day11-") as temporary:
        folder = Path(temporary)
        rehearsal = Rehearsal(folder, not args.without_art and prepare_art(folder / "cache"))
        try:
            result = rehearsal.run()
        finally:
            if args.save_evidence:
                write_evidence(folder, rehearsal)
    print(json.dumps(result, allow_nan=False, indent=2))
    return int(any(case["status"] == "failed" for case in result["checks"]))


def write_evidence(folder, rehearsal):
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    for name in ("Client.txt", "capture_log.jsonl", "truediv.log", "engine.stderr", "restart.stderr"):
        source = folder / name
        if source.is_file():
            copyfile(source, EVIDENCE / name)
    for png in (folder / "captures").glob("*.png"):
        seed = png.stem.rsplit("_", 1)[-1]
        if seed.isdecimal():
            copyfile(png, EVIDENCE / f"inventory-{seed}.png")
    for name, content in (("api.json", rehearsal.trace), ("requests.json", getattr(rehearsal, "requests", [])),
                          ("checks.json", rehearsal.checks)):
        (EVIDENCE / name).write_text(json.dumps(content, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
