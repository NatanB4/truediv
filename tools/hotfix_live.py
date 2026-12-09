"""Replay inventory inputs through the real live engine for the hotfix gate."""

from contextlib import closing
from csv import DictReader
from datetime import timedelta
from itertools import product
import json
from math import isfinite
from pathlib import Path
import sqlite3


def cases():
    for before, after, unit, action in product((1, 3, 5), (4, 8), (0.5, 1.0),
                                                ("auto", "manual", "reset")):
        yield f"{before}/{after}/{unit}/{action}", (
            {"divine": [before, unit]}, {"divine": [after, unit]},
            {"divine": [before - 1, unit], "chaos": [2, 0.1]}, action,
        )


def review_cases():
    before, after, earlier = {"divine": [1, 1.0]}, {"divine": [4, 1.0]}, {"divine": [2, 1.0]}
    for steps in (("label",), ("label", "restore"), ("dismiss",), ("dismiss", "restore"),
                  ("manual", "label"), ("manual", "label", "reset"), ("manual", "label", "reset", "restore"),
                  ("manual", "dismiss"), ("manual", "dismiss", "reset")):
        yield "cell " + "/".join(steps), (before, after, earlier, "auto", {"steps": steps})
    for steps in (("label",), ("label", "reenter"), ("label", "reenter", "restore")):
        yield "mixed cell " + "/".join(steps), mixed_quote_case(steps)


def mixed_quote_case(steps=("label", "reenter", "restore")):
    before = {"divine": [1, 1.2, [{"q": 1, "u": 1.2, "s": "manual"}]]}
    after = {"divine": [2, 1.2, [{"q": 2, "u": 1.2, "s": "manual"}]]}
    reentry = {"divine": [3, 0.8, [{"q": 3, "u": 0.8, "s": "manual"}]]}
    return before, after, None, "auto", {"steps": steps, "label_unit": 2.0, "reentry": reentry}


def pending_reset_case(steps=("manual", "reset")):
    return {"divine": [1, 1.0]}, {"divine": [4, 1.0]}, {}, "auto", {"steps": steps, "pending_base": True}


def automatic_figures(result):
    current = result["map loot"]
    receipt = result["session receipt"]
    dashboard = result["dashboard totals"]
    row, = DictReader(result["CSV"].removeprefix("\ufeff").splitlines(), delimiter=";")
    return {
        "map loot": current["tracker"],
        "confidence": current["confidence"]["level"],
        "session receipt": receipt["loot_divine"],
        "dashboard totals": dashboard["gross_divine"] + (dashboard["open"] or {}).get("loot_divine", 0),
        "CSV": {key: row[key] for key in ("Loot (div)", "Confiança", "Conta no Div/h")},
        "Div/h": result["Div/h"]["session"],
        "counted": receipt["coverage"]["counted"],
    }


def _inventory(raw):
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("Inventory is not an object")
    for stack in data.values():
        if (not isinstance(stack, list) or len(stack) < 2 or type(stack[0]) is not int or stack[0] < 0
                or type(stack[1]) not in (int, float) or not isfinite(stack[1]) or stack[1] < 0):
            raise ValueError("No readable quantity and price")
        if len(stack) > 2 and (stack[2] is None or stack[2] == [] or any(
                isinstance(lot, dict) and lot.get("s") == "none" and type(lot.get("u")) in (int, float) and lot["u"] > 0
                for lot in stack[2])):
            raise ValueError("Case has an intentionally changed saved quote")
    return data


def recorded_cases(corpus, manifest):
    """Derive live inputs from paired readings. The saved map totals are never used."""
    seen = set()
    for label, filename in manifest:
        if label == "1.1.12 v17 upgrade":
            continue
        try:
            with closing(sqlite3.connect((corpus / filename).as_uri() + "?mode=ro", uri=True)) as db:
                rows = db.execute("""
                    SELECT returned.id, CAST(base.inventory_json AS BLOB), CAST(returned.inventory_json AS BLOB),
                           CAST(manual.inventory_json AS BLOB)
                    FROM inventory_reads AS returned
                    JOIN inventory_reads AS base ON base.id = returned.base_read_id
                    LEFT JOIN inventory_reads AS manual ON manual.id = returned.manual_read_id
                    WHERE returned.run_started_at IS NOT NULL ORDER BY returned.id
                """).fetchall()
        except sqlite3.Error:
            continue  # The stored view still covers readable figures from this fixture.
        for read, before, after, alternate in rows:
            try:
                known, returned = _inventory(before), _inventory(after)
            except (ValueError, TypeError, OverflowError):
                continue
            try:
                earlier = _inventory(alternate) if alternate is not None else None
            except (ValueError, TypeError, OverflowError):
                earlier = None
            for action in ("auto",) if earlier is None else ("auto", "manual", "reset"):
                case = known, returned, earlier, action
                identity = json.dumps(case)
                if identity not in seen:
                    seen.add(identity)
                    yield label + f" (read {read}, {action})", case


def live_result(folder: Path, case, dashboard):
    import numpy as np
    from pytest import MonkeyPatch
    from history_world import HIDEOUT, NOW, World, freeze
    from test_engine_resilience import _engine
    from truediv.contracts import DetectedItem, SnapshotResult
    from truediv.log_watcher import AreaGenerated, AreaLoaded
    from truediv.quotes import inventory_from_json, stamped
    from truediv.read_quality import Assessment, Quality

    before, after, earlier, action = case[:4]
    options = case[4] if len(case) > 4 else {}
    steps = options.get("steps", ())
    pending_base = options.get("pending_base", False)
    review = bool(steps) and not pending_base
    start = NOW - timedelta(minutes=10 if "reentry" in options else 8)
    with MonkeyPatch.context() as patch:
        freeze(patch)
        engine = _engine(folder)
        engine.tracker.league = lambda: ("Synthetic parity", True)
        engine.community.pricing.reprice = lambda items: items
        world = World(engine)
        frame = np.random.default_rng(42).integers(0, 255, (262, 630, 3), dtype=np.uint8)

        def read(at, items, source, *, cells=()):
            result = SnapshotResult(items=list(cells))
            with MonkeyPatch.context() as reading_clock:
                reading_clock.setattr("truediv.engine_snapshot.datetime",
                                      type("Clock", (), {"now": staticmethod(lambda: at)}))
                engine._snapshot(result, source, {}, 1.0, frame, Assessment(Quality.COMPLETE),
                                 inventory=inventory_from_json(items), pieces=engine._pieces(result) if cells else ())
            engine._persist()
            return engine.tracker._last_ref

        def go(at, area, seed):
            engine.tracker.feed(AreaGenerated(at, area, seed))
            engine.tracker.feed(AreaLoaded(at, area, seed))

        try:
            pending_cells = ()
            if pending_base:
                read(start - timedelta(seconds=15), before, "passiva")
                pending_cells = tuple(DetectedItem(0, col, None, "Divine Orb", None, 0.95, None, None, None,
                                                   pending_item_id="divine") for col in (0, 1))
            alternate = (read(start - timedelta(seconds=10), earlier, "passiva", cells=pending_cells)
                         if earlier is not None else None)
            read(start - timedelta(seconds=5), before, "passiva")
            go(start, "MapPit", 7)
            go(start + timedelta(seconds=360), HIDEOUT, 1)
            unlabeled = (DetectedItem(1, 1, None, None, 1, 0.4, None, None, None),) if review else ()
            read(start + timedelta(seconds=360), after, "volta", cells=unlabeled)
            run = engine.tracker.current
            assert run is not None and run.ended_at is None
            key = {"started_at": run.started_at.isoformat(), "seed": run.seed, "entry": 1}
            if action in ("manual", "reset"):
                world.send(cmd="run_base_set", **key, read_id=alternate)
            if action == "reset":
                world.send(cmd="run_base_reset", **key)
            if review:
                cell, = world.send(cmd="run_check", **key)["cells"]
            for step in steps:
                if step == "manual":
                    world.send(cmd="run_base_set", **key, read_id=alternate)
                elif step == "reset":
                    world.send(cmd="run_base_reset", **key)
                elif step == "label":
                    with MonkeyPatch.context() as pricing:
                        if "label_unit" in options:
                            pricing.setattr(engine.community.pricing, "reprice", lambda items: {
                                item: stamped(stack.quantity, options["label_unit"], "manual") for item, stack in items.items()
                            })
                        world.send(cmd="cell_label", id=cell["id"], item_id="divine", quantity=1)
                elif step == "restore":
                    world.send(cmd="cell_restore", id=cell["id"])
                elif step == "dismiss":
                    world.send(cmd="cell_dismiss", id=cell["id"], confirm=True)
                elif step == "reenter":
                    go(start + timedelta(seconds=370), "MapPit", 7)
                    go(start + timedelta(seconds=480), HIDEOUT, 1)
                    read(start + timedelta(seconds=480), options["reentry"], "volta", cells=unlabeled)
                    assert engine.tracker.current is run
            history = world.history(engine.session_id)
            receipt = world.send(cmd="session_receipt", session=engine.session_id)
            csv = world.send(cmd="session_csv", session=engine.session_id)
            engine.emitted.clear()
            engine.publish(force=True)
            state = next(message for message in reversed(engine.emitted) if message["type"] == "state")
            current = state["current"]
            assert current and current["seed"] == run.seed and history["totals"]["open"] is not None
            amounts = ("loot_divine", "cost_divine", "profit_divine")
            return {
                "map loot": {"tracker": run.loot_divine, "shown": {field: current[field] for field in amounts},
                             "confidence": current["confidence"],
                             "items": [(item["id"], item["quantity"], item["total"]) for item in current["loot"]]},
                "session receipt": {field: receipt[field] for field in (*amounts, "coverage", "confidence")},
                "dashboard totals": dashboard(history, state),
                "CSV": csv["text"],
                "Div/h": {"receipt": [receipt["rate_map"], receipt["rate_real"], receipt["rate_map_seconds"]],
                          "session": state["stats"]["session"]["div_per_hour_map"]},
            }
        finally:
            engine.store.close()


def compare_surfaces(before, after):
    return [surface for surface, figures in before.items() if figures != after.get(surface)]
