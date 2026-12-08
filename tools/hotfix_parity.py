"""Compare the 1.1.13 hotfix with 1dd236f on the same synthetic map scenarios.

Set TRUEDIV_HOTFIX_CORPUS to a fresh directory, add tools to PYTHONPATH, and
run pytest -p hotfix_parity_capture. With overlay dependencies installed in
both working trees, run:
    python tools/hotfix_parity.py --baseline <1dd236f checkout> --corpus <directory>
The tool replays the curated matrix and recorded inventory pairs through the
live engine, including manual baseline selection and reset. It also runs the
two rehearsal modes and checks the stored and recorded dashboard views.
"""

import argparse
from contextlib import closing
from datetime import UTC, datetime, timedelta
import json
from itertools import chain
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
RATE_KEYS = ("rate_divine", "rate_map", "rate_real", "rate_map_seconds", "rate_real_seconds", "rate_level", "coverage")
SURFACES = ("map loot", "session receipt", "dashboard totals", "CSV", "Div/h")
FRONTEND = """
import { createInterface } from 'node:readline';
import { sumPeriod, periodRuns } from './overlay/src/dashboard/periodTotals.js';
for await (const line of createInterface({ input: process.stdin })) {
  const {history, live, newer} = JSON.parse(line);
  const {parts} = periodRuns(history, live, newer);
  console.log(JSON.stringify(sumPeriod(parts, history.totals)));
}
"""


def json_lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def figures(value):
    """Compare the displayed payload without checkout-specific icon URLs."""
    if isinstance(value, dict):
        return {key: figures(item) for key, item in value.items() if key != "icon"}
    if isinstance(value, list):
        return [figures(item) for item in value]
    return value


def dashboard(process, history, live=None, newer=False):
    from truediv.wire import dumps

    print(dumps({"history": history, "live": live or {}, "newer": newer}), file=process.stdin, flush=True)
    return json.loads(process.stdout.readline())


def replay_entries(engine):
    """Also run each saved entry's inputs through the checkout's loot arithmetic."""
    from truediv.runs import gained

    def inventory(read_id):
        try:
            read = engine.quality.read_inventory(read_id)
        except sqlite3.DataError:
            return None
        return read[1] if read is not None else None

    reads = engine.store.db.execute("""
        SELECT id, base_read_id, manual_read_id FROM inventory_reads
        WHERE run_started_at IS NOT NULL AND (base_read_id IS NOT NULL OR manual_read_id IS NOT NULL)
        ORDER BY id
    """)
    deltas = {}
    for returned_id, automatic, manual in reads:
        returned = inventory(returned_id)
        for base_id in dict.fromkeys((automatic, manual)):
            if base_id is None:
                continue
            base, entry_key = inventory(base_id), f"{returned_id}/{base_id}"
            if base is None or returned is None:
                deltas[entry_key] = None
            else:
                deltas[entry_key] = {
                    item_id: [stack.quantity, stack.value, [lot.to_json() for lot in stack.lots]]
                    for item_id, stack in gained(base, returned).items()
                }
    return deltas


def present(engine, frontend, now):
    if engine.store.db.execute("SELECT 1 FROM runs WHERE session_id IS NULL LIMIT 1").fetchone():
        session = engine.sessions.create("Fixture maps without a session", now)
        engine.store.db.execute("UPDATE runs SET session_id = ? WHERE session_id IS NULL", (session,))
        engine.store.db.commit()
    sessions = engine.sessions.list()
    results = {surface: {} for surface in SURFACES}
    results["map loot"]["replayed entries"] = replay_entries(engine)
    for scope in [None, *(session["id"] for session in sessions if session["maps"])]:
        key = str(scope)
        rows = engine._history_runs(None, scope)
        results["map loot"][key] = [{name: row[name] for name in (
            "seed", "loot", "loot_divine", "cost_divine", "profit_divine", "confidence", "state")} for row in rows]
        for days in (None, 1, 7, 30):
            since = (now - timedelta(days=days)).isoformat() if days else None
            view = engine._history_page(since, scope, now)
            numbers = dashboard(frontend, {**view, "session": "all" if scope is None else scope})
            period = f"{key}/{days}"
            results["dashboard totals"][period] = {"numbers": numbers, "confidence": view["totals"]["confidence"],
                                                   "older_loot": view["older"]["loot"]}
            results["Div/h"][period] = [view["totals"][name] for name in RATE_KEYS]
        if scope is not None:
            for command, surface in (("session_receipt", "session receipt"), ("session_csv", "CSV")):
                engine._receipt_command(command, {"session": scope})
                result = engine.messages.pop()
                del result["type"]
                if command == "session_csv":
                    del result["filename"]
                results[surface][key] = result
    return results


def project(source, folder, frontend, now):
    from pytest import MonkeyPatch
    from truediv import db_schema
    from truediv.engine import Engine
    from truediv.league_open import SETTING_OPEN_SINCE
    from truediv.store import RunStore

    original_setting = RunStore.setting

    def settled_setting(store, key):
        try:
            return original_setting(store, key)
        except sqlite3.DataError:
            if key != SETTING_OPEN_SINCE:
                raise
            # The fixture corrupts this date after the engine has opened. Replay
            # its in-memory default and leave the unreadable SQL value in place.
            return None

    class StoredEngine(Engine):
        # A fixture snapshot is history. Leave its saved sessions and open-map flags as captured.
        def _open_sessions(self):
            from truediv.sessions import SessionStore

            self.sessions = SessionStore(self.store)
            self.session_id = -1
            self.store.db.level.cells = self.quality.counts
            self.store.db.level.open_since = lambda: self.league.open_since

        def _tag_session(self):
            pass

        def _apply_initial_location(self):
            pass

        def keep_first_state(self):
            pass

    db = folder / source.name
    shutil.copyfile(source, db)
    if source.name != "upgrade-v17.db":
        # These disposable projections already have a source copy. Some fixtures
        # deliberately contain damage that would prevent making a migration backup.
        with closing(sqlite3.connect(db)) as clone:
            db_schema.migrate(clone)
    log = folder / "Client.txt"
    log.touch()
    messages = []
    with MonkeyPatch.context() as patch:
        patch.setattr("truediv.engine.InventoryReader", lambda _catalog: None)
        if source.name != "upgrade-v17.db":
            patch.setattr(RunStore, "setting", settled_setting)
        engine = StoredEngine(log, Path.cwd() / "data" / "cache", folder / "captures", db, messages.append, offline=True)
    engine.messages = messages
    try:
        return present(engine, frontend, now)
    finally:
        engine.store.close()


def fixture_views(frontend):
    fixture = json.loads(Path("tests/fixtures/history_totals.json").read_text(encoding="utf-8"))
    return {f"{index}: {scene['name']}": dashboard(frontend, scene["messages"][1], scene["messages"][0], scene["stale"])
            for index, scene in enumerate(fixture["scenes"])
            if all(not item.get("unknown_pending") for message in scene["messages"] for item in message.get("runs", ()))}


def save_upgrade(path):
    from truediv.quality_store import QualityStore
    from truediv.quotes import Stack, stamped
    from truediv.runs import Run
    from truediv.sessions import SessionStore
    from truediv.store import RunStore

    instant = datetime(2026, 12, 1, tzinfo=UTC)
    store = RunStore(path)
    try:
        assert store.db.execute("PRAGMA user_version").fetchone() == (17,)
        session = SessionStore(store).create("Saved on 1.1.12", instant - timedelta(minutes=1))
        quality = QualityStore(store.db)
        for seed in (1, 2):
            begin = instant + timedelta(minutes=seed * 12)
            end = begin + timedelta(minutes=10)
            run = Run(seed, "MapPit", seed, begin, end, map_seconds=600, league="Test League", league_confirmed=True,
                      loot={"exalted": stamped(seed, 0.5, "manual")})
            store.save(run, session)
            reading = quality.add_read(end, "volta", session, {}, quantities={"divine": "Divine Orb"})
            key = (begin.isoformat(), seed)
            quality.add_unknowns(reading, key, 1, [(0, 0, 0, "")], suggestions=[("divine", "Divine Orb")])
            if seed == 1:
                cell, = quality.cells(key)
                run.loot["divine"] = Stack(3, 1.0)
                quality.label_cell(cell["id"], end, "divine", 3, 1.0, lambda: store.save(run, session))
        store.db.execute("""INSERT INTO price_confirmations
            (league, item_id, unit, feed_unit, quote_source, confirmation_id, observed_source, observed_unit, observation_open)
            VALUES ('Test League', 'divine', '1', '1', 'ninja', 'synthetic', 'ninja', '1', 0)""")
        store.db.commit()
    finally:
        store.close()


def save_rehearsal(corpus, art):
    from hotfix_parity_capture import capture
    from tools.rehearsal_day11 import Rehearsal, prepare_art

    mode = "art" if art else "no-art"
    cases = []
    with TemporaryDirectory(dir=corpus) as temp:
        folder = Path(temp)
        ready = art and prepare_art(folder / "cache")
        if art and not ready:
            return []

        def checkpoint(stage):
            name = f"rehearsal-{mode}-{stage}.db"
            outcome = capture(folder / "runs.sqlite3", corpus / name)
            if outcome == "captured":
                cases.append([f"day 11 rehearsal ({mode}, {stage})", name])
            else:
                print(f"Rehearsal {mode}, {stage}: {outcome}", file=sys.stderr)

        class Replay(Rehearsal):
            def totals(self, stage, *args):
                super().totals(stage, *args)
                checkpoint(stage)

        results = Replay(folder, ready).run()
        failures = [case["id"] for case in results["checks"] if case["status"] == "failed"]
        if failures:
            raise ValueError(f"Rehearsal {mode}: {failures}")
        checkpoint("restart")
    return cases


def worker(args):
    # Keep imports pinned to the separate source tree selected by the parent process.
    branch = Path.cwd()
    sys.path[:0] = [str(branch), str(branch / "tests")]
    from truediv.wire import dumps
    from hotfix_live import cases as live_cases, live_result, recorded_cases, review_cases

    if args.prepare:
        upgrade = args.corpus / "upgrade-v17.db"
        if not upgrade.exists():
            save_upgrade(upgrade)
        cases = [["1.1.12 v17 upgrade", upgrade.name]]
        for with_art in (False, True):
            cases.extend(save_rehearsal(args.corpus, with_art))
        (args.corpus / "extra.jsonl").write_text("".join(json.dumps(case) + "\n" for case in cases), encoding="utf-8")
        return
    cases = json_lines(args.corpus / "scenarios.jsonl") + json_lines(args.corpus / "extra.jsonl")
    script = shutil.which("node")
    with subprocess.Popen([script, "--input-type=module", "-e", FRONTEND], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True, encoding="utf-8") as frontend:
        for name, case in chain(live_cases(), review_cases(), recorded_cases(args.corpus, cases)):
            with TemporaryDirectory(dir=args.corpus) as temp:
                result = live_result(Path(temp), case, lambda history, state: dashboard(frontend, history, state, True))
            print(dumps([f"live {name}", figures(result)]), flush=True)
        for case, filename in sorted(cases):
            try:
                with TemporaryDirectory(dir=args.corpus) as temp:
                    result = project(args.corpus / filename, Path(temp), frontend, args.now)
            except Exception as error:
                raise RuntimeError(f"Failed projecting {case}") from error
            print(dumps([case, figures(result)]), flush=True)
        for case, result in fixture_views(frontend).items():
            print(json.dumps([f"dashboard fixture {case}", {"dashboard totals": result}], ensure_ascii=False), flush=True)
        frontend.stdin.close()
        if frontend.wait():
            raise RuntimeError("Dashboard numbers process failed")


def compare(args):
    from hotfix_live import compare_surfaces

    args.corpus = args.corpus.resolve()
    if args.baseline is None or not (args.corpus / "scenarios.jsonl").is_file():
        raise SystemExit("Provide a 1dd236f checkout and a corpus recorded with the pytest plugin.")
    command = [sys.executable, str(Path(__file__).resolve()), "--corpus", str(args.corpus), "--now", args.now.isoformat()]
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    if not (args.corpus / "extra.jsonl").exists():
        subprocess.run([*command, "--prepare"], cwd=args.baseline, env=env, check=True)
    jobs = []
    for directory, label in ((args.baseline, "baseline"), (ROOT, "hotfix")):
        output = args.corpus / f"{label}.jsonl"
        with output.open("w", encoding="utf-8") as stream:
            job = subprocess.Popen([*command, "--worker"], cwd=directory, stdout=stream, env=env)
        jobs.append((job, output))
    for job, path in jobs:
        if job.wait():
            raise SystemExit(f"Projection failed: {path.name}")
    differences, counts = [], {"maps": 0, "fixture": 0, "live": 0}
    upgrade = None
    with jobs[0][1].open(encoding="utf-8") as base, jobs[1][1].open(encoding="utf-8") as hotfix:
        for first, second in zip(base, hotfix, strict=True):
            case, expected = json.loads(first)
            name, actual = json.loads(second)
            if case != name or expected.keys() != actual.keys():
                raise SystemExit(f"Scenario sets differ: {case!r} and {name!r}")
            differences.extend((case, surface) for surface in compare_surfaces(expected, actual))
            if case == "1.1.12 v17 upgrade":
                upgrade = expected
            elif case.startswith("live "):
                counts["live"] += 1
            else:
                counts["fixture" if case.startswith("dashboard fixture ") else "maps"] += 1
    if differences:
        raise SystemExit(f"Parity differences: {differences}")
    assert upgrade and all(upgrade[surface] for surface in SURFACES)
    print(f"{counts['live']} live scenarios and {counts['maps']} stored scenarios × {len(SURFACES)} surfaces; "
          f"{counts['fixture']} additional dashboard fixture scenes; v17 upgrade matched.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--corpus", required=True, type=Path)
    parser.add_argument("--now", type=datetime.fromisoformat, default=datetime(2026, 12, 7, 12, tzinfo=UTC))
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--prepare", action="store_true", help=argparse.SUPPRESS)
    options = parser.parse_args()
    worker(options) if options.worker or options.prepare else compare(options)
