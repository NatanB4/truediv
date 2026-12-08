"""Simulated engine for viewing the overlay without playing: `TRUEDIV_DEMO=1 npm start`.

Uses the real components (RunTracker, CostDesk, Payloads) with temporary SQLite and
simulated events: one return with no drops and another with loot, on the same map.
"""

from datetime import datetime, timedelta
import os
from pathlib import Path
import queue
import sys
import threading
import time

from truediv.messages import say
from truediv.catalog import LocalCatalog
from truediv.cost_desk import CostDesk
from truediv.costs import InvalidProfile, profile_reply_fields
from truediv.demo_capture import capture_at
from truediv.demo_folder import DATABASE, DemoFolder, sweep
from truediv.demo_league import DemoLeague
from truediv.demo_notices import DemoNotices
from truediv.demo_quality import DemoQuality
from truediv.demo_sessions import DemoSessions
from truediv.demo_stats import T15_BREACH, demo_stats as _demo_stats
from truediv import db_backup, map_drops, unreadable_runs, wire
from truediv.engine_backups import BACKUP_COMMANDS, BackupMixin
from truediv.engine_loop import stdin_reader
from truediv.contracts import UNIDENTIFIED_UNIQUE_KEY, UNIDENTIFIED_UNIQUE_NAME
from truediv.demo_quality import DEMO_UNIDENTIFIED
from truediv.engine_quality import QUALITY_COMMANDS
from truediv.engine_uniques import UNIQUE_COMMANDS
from truediv.engine_receipts import RECEIPT_COMMANDS
from truediv.engine_data import DATA_COMMANDS
from truediv.demo_data import DemoData
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.map_median import median_comparison
from truediv.map_stock import map_stock
from truediv.payloads import Payloads, baseline_read_at, display_area, free_cells_state
from truediv import price_reliability
from truediv.runs import Run, RunTracker, Stack
from truediv.stats import period_starts
from truediv.store import RunStore

PRICES_NEVER_EXPIRE_DAYS = 36_500

PROFILE = {"name": T15_BREACH, "components": [
    {"kind": "manual", "label": "Waystone T15", "price": 60, "unit": "ex", "quantity": 1},
    {"kind": "catalog", "item_id": "exalted", "quantity": 4},
    {"kind": "tablet", "label": "Breach Tablet", "price": 2, "unit": "div", "uses": 10, "quantity": 1},
]}


# Demo stock (W5): the simulated inventory has plenty of exalts for the strategy (4 per map),
# so stock follows its own script on Hideout returns: 3 maps, 1 map, partial reading
# (no number), and 0 maps. (seconds since start, exalts in inventory; None = partial reading)
STOCK_SCRIPT = ((29, 2), (28, None), (17, 5), (0, 13))


def _demo_stock(elapsed: float, profile: dict | None, catalog, at: datetime) -> dict | None:
    exalts = next(quantity for start, quantity in STOCK_SCRIPT if elapsed >= start)
    inventory = None if exalts is None else {"exalted": Stack(exalts, 0.0)}
    return map_stock(profile, catalog, inventory, exalts is not None, at)


def _demo_not_drop(command: str, message: dict, tracker: RunTracker, store: RunStore, payloads: Payloads) -> dict:
    """"Not a drop" in demo: flags the item in the tracker or temporary database, like the real engine."""
    started_at, seed, item_id = message.get("started_at"), message.get("seed"), message.get("item_id")
    run = next((r for r in tracker.runs if r.started_at.isoformat() == started_at and r.seed == seed), None)
    found = (run.loot, run.excluded) if run else store.run_loot(started_at, seed)
    if found is None or item_id not in found[0]:
        return {"type": "error", **say("engine.loot.item_missing")}
    excluded = [key for key in found[1] if key != item_id] + ([item_id] if command == "loot_exclude" else [])
    if run:
        run.excluded = excluded
        tracker.version += 1
    else:
        store.set_excluded(started_at, seed, excluded)
    name = payloads.excluded([item_id])[0]["name"]
    if command == "loot_restore":
        return {"type": "notice", "item_id": item_id, **say("engine.loot.restored", name=name)}
    return {"type": "notice", "item_id": item_id, **say("engine.loot.excluded", name=name),
            "undo": {"cmd": "loot_restore", "started_at": started_at, "seed": seed, "item_id": item_id}}


class DemoExtras:
    """Stands in for the integrated reader in demo: a few uniques and valuables outside the currency catalog, with the
    same contract as UniqueReader (label_items, label_item, and describe), so the review picker can be viewed."""

    ITEMS = {"unique:Headhunter": ("Headhunter", "Uniques", 42.0),
             "unique:Astramentis": ("Astramentis", "Uniques", 3.5),
             "unique:Bramblejack": ("Bramblejack", "Uniques", 0.4),
             "unique:Atziri's Step": ("Atziri's Step", "Uniques", 1.2),
             "unique:Ingenuity": ("Ingenuity", "Uniques", 6.0),
             "tablet:Breach Precursor Tablet": ("Breach Precursor Tablet", "Tablets", 0.12),
             "waystone:Waystone (Tier 15)": ("Waystone (Tier 15)", "Waystones", 0.0)}

    def label_items(self) -> list[tuple]:
        return [(key, name, category, None, value or None, False) for key, (name, category, value) in self.ITEMS.items()]

    def label_item(self, key: str) -> tuple[str, float, bool] | None:
        found = self.ITEMS.get(key)
        return (found[0], found[2], False) if found else None

    def describe(self, key: str) -> tuple[str, str, None] | None:
        if key == UNIDENTIFIED_UNIQUE_KEY:
            return UNIDENTIFIED_UNIQUE_NAME, "Uniques", None
        found = self.ITEMS.get(key)
        return (found[0], found[1], None) if found else None


class DemoBackups(BackupMixin):
    """Demo database backups: a real list and "Back up now" action in the temporary database folder (with 3
    example backups). Restore only simulates the notice because demo does not restart."""

    def __init__(self, store: RunStore) -> None:
        self.store = store
        now = datetime.now()
        for days, kind in ((0, "daily"), (1, "daily"), (3, "pre_migration")):
            db_backup.backup(store.db, self._backup_folder(), kind, now - timedelta(days=days, hours=2))

    def emit(self, message: dict) -> None:
        _emit(message)

    def log(self, message: str, *, show: bool = True) -> None:
        pass

    def handle(self, command: str, message: dict) -> None:
        if command != "backup_restore":
            self._backup_command(command, message)
            return
        chosen = next((b for b in db_backup.list_backups(self._backup_folder()) if b.path.name == message.get("name")), None)
        if message.get("confirm") is not True or chosen is None:
            _emit({"type": "error", **say("engine.backup.restore_confirm")})
            return
        _emit({"type": "backup_restored", "name": chosen.path.name, "saved": "truediv-…-pre_restore.db",
               **say("engine.backup.demo_restored", at=chosen.at.astimezone().isoformat())})


_answering: dict[str, str | None] = {"cmd": None}  # Command being handled.


def _emit(message: dict) -> None:
    if message.get("type") == "error" and _answering["cmd"] is not None:
        message = {**message, "cmd": _answering["cmd"]}  # As in the engine, the UI knows which request the response is for.
    print(wire.dumps(message), flush=True)  # Never Infinity/NaN (C2).


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    folder = DemoFolder()
    threading.Thread(target=sweep, daemon=True).start()  # Folders from demos that died without deleting their folders.
    store = RunStore(folder.path / DATABASE)
    try:
        return _demo(store)
    finally:
        store.close()
        folder.close()


def _demo(store: RunStore) -> int:
    # Demo quotes are simulated, so the repository catalog never expires. With normal expiry (7 days), the
    # Chaos value became 0 and the division below crashed demo on startup.
    catalog = LocalCatalog(Path("data/cache"), stale_after_days=PRICES_NEVER_EXPIRE_DAYS)
    demo_backups = DemoBackups(store)
    desk = CostDesk(store, catalog)
    payloads = Payloads(catalog)
    desk.handle("profile_save", {"profile": PROFILE}, RunTracker())
    desk.handle("profile_activate", {"id": store.profiles()[0]["id"]}, RunTracker())
    unit = {key: (catalog.get(key).value_divine if catalog.get(key) else 0.0) for key in
            ("chaos", "exalted", "divine", "faded-crisis-fragment", "ancient-crisis-fragment")}

    now = datetime.now().astimezone()
    league = DemoLeague(catalog, now)  # Current league (unconfirmed) and provenance of each stack (W7).
    payloads.attach_price_reliability(store, lambda scope: league.stack(scope[1], 1).lots[0] if scope[0] == league.id else None)

    def inv(**quantities):
        return {key.replace("_", "-"): league.stack(key.replace("_", "-"), qty) for key, qty in quantities.items()}

    olds: list[Run] = []
    for h, (area, value) in enumerate([("MapIceCave", 1.4), ("MapPit", 3.9), ("MapIceCave", 0.8), ("MapPit", 2.2),
                                       ("MapIceCave", 5.1), ("MapPit", 1.7), ("MapIceCave", 1.1), ("MapPit", 1.2),
                                       ("MapIceCave", 2.3), ("MapPit", 0.9), ("MapIceCave", 1.8), ("MapPit", 1.5)],
                                      start=1):
        loot = {"chaos": Stack(round(value / unit["chaos"]), unit["chaos"])}
        if h % 2 or h % 5 == 0:
            loot["exalted"] = Stack(3 + h % 4, unit["exalted"])
        if area == "MapPit" and h % 4:
            loot["faded-crisis-fragment"] = Stack(1 + h % 2, unit["faded-crisis-fragment"])
        if h in (5, 8):
            loot["divine"] = Stack(1, unit["divine"])
        if h == 1:  # Closed map with a unique the reader could not name (the player chooses on the dashboard).
            loot[UNIDENTIFIED_UNIQUE_KEY] = Stack(1, 0.0)
        recent = h <= 6  # Older maps stay like pre-W7 maps, with league and provenance unrecorded.
        old = Run(h, area, 100 + h, now - timedelta(hours=h), now - timedelta(hours=h, minutes=-5),
                  entries=1 + h % 2, deaths=int(h % 3 == 0), map_seconds=240 + 17 * h, cost=desk.active_cost(),
                  loot=league.reprice(loot) if recent else loot, area_level=79 + h % 2, loading_seconds=9.0 + h,
                  death_seconds=4.0 if h % 3 == 0 else 0.0, league=league.id if recent else None,
                  league_confirmed=recent)
        if h == 2:  # Map without a baseline. Loot stays out until the player selects a reading.
            old.loot, old.missing_segments = {}, 1
        olds.append(old)
        store.save(old)

    tracker = RunTracker(desk.entry_cost, league.tag)
    quality = DemoQuality(store, catalog, payloads, tracker, _emit)
    tracker.levels.reliability = payloads.price_reliability
    quality.community.pricing.reprice = league.reprice
    data = DemoData(quality.crops)
    quality.unique_reader = DemoExtras()  # Review including uniques and extra valuables (L17).
    payloads.describe, payloads.label_items = quality.unique_reader.describe, quality.unique_reader.label_items
    notices = DemoNotices(store.db)
    quality.picks.add_pieces((olds[0].started_at.isoformat(), olds[0].seed), 1, [DEMO_UNIDENTIFIED])
    quality.seed_old_map(olds[1], inv(chaos=40, exalted=20), inv(chaos=40 + round(3.9 / unit["chaos"]), exalted=26))
    at = lambda minutes: now - timedelta(minutes=minutes)  # noqa: E731
    quality.read(inv(chaos=10, exalted=40, ancient_crisis_fragment=3), at(12))
    tracker.feed(AreaGenerated(at(10), "MapIceCave", 11, 80))
    tracker.feed(AreaLoaded(at(10), "MapIceCave", 11))
    tracker.feed(AreaGenerated(at(5), "HideoutRemidusMonastery_", 1, 65))
    tracker.feed(AreaLoaded(at(5), "HideoutRemidusMonastery_", 1))
    quality.read(inv(chaos=16, exalted=70, ancient_crisis_fragment=3), at(5), "volta")
    quality.read(inv(chaos=16, exalted=66, ancient_crisis_fragment=1), at(3))  # Used 2 fragments and 4 exalts.
    tracker.feed(AreaGenerated(at(2), "MapPit", 22, 79))
    tracker.feed(AreaLoaded(at(2), "MapPit", 22))
    commands: queue.Queue[dict] = queue.Queue()
    new_sessions: dict[int, datetime] = {}  # New demo session -> when it appeared.
    pause_hideout = False
    sessions = DemoSessions(now)
    notices.seed_lost_return(olds[1], sessions.active)
    sessions.open_prompt([payloads.record(r) for r in store.history()])  # Startup prompt, as in the engine.
    next_state = 0.0
    threading.Thread(target=stdin_reader, args=(commands,), daemon=True).start()  # Same reading as in the engine.
    started = time.monotonic()
    # First return has no drops. The second adds loot to the same map (including one unidentified unique).
    unidentified = {UNIDENTIFIED_UNIQUE_KEY: league.stack(UNIDENTIFIED_UNIQUE_KEY, 1)}
    steps = iter([
        (5, "HideoutRemidusMonastery_", 1, inv(chaos=16, exalted=66, ancient_crisis_fragment=1)),
        (12, "MapPit", 22, None),
        (17, "HideoutRemidusMonastery_", 1, inv(chaos=21, exalted=72, ancient_crisis_fragment=1,
                                                faded_crisis_fragment=1, divine=12) | league.rune(3) | unidentified),
        (26, "MapPit", 22, None),
        # Return and reading in the Hideout before Ice Cave. The next map starts with a new baseline.
        (28, "HideoutRemidusMonastery_", 1, inv(chaos=24, exalted=72, ancient_crisis_fragment=1,
                                                faded_crisis_fragment=1, divine=12) | league.rune(3) | unidentified),
        (29, None, 0, inv(chaos=24, exalted=60, ancient_crisis_fragment=1, faded_crisis_fragment=1, divine=12)
         | league.rune(3) | unidentified),
        (31, "MapIceCave", 33, None),
    ])
    step = next(steps, None)
    while True:
        elapsed = time.monotonic() - started
        if step and elapsed >= step[0]:
            _, area, seed, inventory = step
            clock = datetime.now().astimezone()
            if area is None:  # Inventory open in the Hideout without changing areas.
                quality.read(inventory, clock)
                step = next(steps, None)
                continue
            tracker.feed(AreaGenerated(clock, area, seed, {"MapPit": 79, "MapIceCave": 80}.get(area, 65)))
            tracker.feed(AreaLoaded(clock, area, seed, 2.4))
            if inventory is not None:
                # The second return from the Pit brings an item the reader does not recognize (crop visible).
                loot = quality.read(inventory, clock, "volta", unknown=17 <= elapsed < 28)
                run = tracker.current
                if loot is not None and run:
                    _emit(payloads.revelation(run, loot, store.loot_revelation_reference(run),
                                              median_comparison(store, run)))
            step = next(steps, None)
        while not commands.empty():
            message = commands.get_nowait()
            command = message.get("cmd")
            if not isinstance(command, str):
                continue
            if command == "quit":
                return 0
            _answering["cmd"] = command[:40]
            everything = [quality._with_quality(payloads.record(r)) for r in store.history()]
            if command == "history":
                session = message.get("session", sessions.active)
                live = tracker if sessions.active == 1 else RunTracker()  # The new demo session has none of the simulated maps.
                page = quality.history_page(sessions.runs(session, everything), session, sessions.active, live,
                                            datetime.now().astimezone(), pause_hideout)
                # TRUEDIV_DEMO_TOTAL simulates a history larger than the limit (notice "showing the N most recent").
                total = max(len(page["runs"]), int(os.environ.get("TRUEDIV_DEMO_TOTAL", "0") or 0))
                _emit({"type": "history", "range": message.get("range"), "session": session, "total": total, **page})
            elif command == "stats":
                periods = _demo_stats(now, tracker.session_stats(datetime.now().astimezone()), pause_hideout)["periods"]
                _emit({"type": "stats", "session": message.get("session"), "league": message.get("league") or league.id,
                       "leagues": league.buckets(),
                       "periods": league.periods(message.get("league"), sessions.stats(message.get("session"), periods))})
            elif command == "league_set":
                _emit(league.handle(message, tracker))
                next_state = 0.0
            elif command == "capture_health":
                _emit(notices.health(datetime.now().astimezone()))
            elif command == "notice_dismiss":
                notices.desk.dismiss(message.get("id"), sessions.active)
                next_state = 0.0
            elif command in DATA_COMMANDS:
                for answer in data.handle(command, message, {"session": {"maps": len(tracker.runs)}}):
                    _emit(answer)
            elif command in RECEIPT_COMMANDS:
                session = message.get("session") if isinstance(message.get("session"), int) else sessions.active
                found = quality.receipt_message(command, session, sessions, everything, language=message.get("language"))
                _emit(found or {"type": "error", **say("engine.session.no_longer_exists")})
            elif command.startswith("session") or command == "reset":
                closing = sessions.active
                if command != "sessions":
                    answer = sessions.handle("session_new" if command == "reset" else command, message)
                    if answer:  # None: startup prompt already answered (double click).
                        _emit(answer)
                if sessions.active != closing and command in {"session_new", "reset", "session_open_choice"}:
                    found = quality.receipt_message("session_receipt", closing, sessions, everything, closed=True)
                    if found:
                        _emit(found)
                _emit({"type": "sessions", "active": sessions.active, "sessions": sessions.listing(everything)})
                next_state = 0.0
            elif command == map_drops.COMMAND:
                since = period_starts(datetime.now().astimezone()).get(message.get("range"))
                start = since.isoformat() if since else None
                _emit({"type": map_drops.COMMAND, "range": message.get("range"), "session": message.get("session"),
                       "league": message.get("league"),
                       "maps": map_drops.map_drops(store, payloads.items, start, None, reliable=payloads.price_reliability.confirmed),
                       "outside": map_drops.left_out(store, start, None)})
            elif command == "unreadable_runs":
                period = message.get("range", "all")
                if not isinstance(period, str) or period not in unreadable_runs.RANGES:
                    _emit({"type": "error", **say("engine.command.period_invalid")})
                else:
                    _emit({"type": command, "range": period, "session": message.get("session", sessions.active),
                           **({"league": message["league"]} if "league" in message else {}), "runs": []})
            elif command in unreadable_runs.COMMANDS:
                _emit({"type": "error", **say("engine.run.invalid")})
            elif command == "set_pause_hideout":
                pause_hideout = bool(message.get("on"))
            elif command == "catalog":
                label = message.get("scope") == "label"
                _emit({"type": "catalog", "items": payloads.catalog_items(label), **({"scope": "label"} if label else {})})
            elif command in BACKUP_COMMANDS:
                demo_backups.handle(command, message)
            elif command in UNIQUE_COMMANDS:
                quality.tracker = tracker
                quality._unique_command(command, message)
                next_state = 0.0
            elif command in price_reliability.COMMANDS:
                _emit(payloads.price_reliability.handle(command, message))
                next_state = 0.0
            elif command in price_reliability.READ_COMMANDS:
                _emit({"type": command, **price_reliability.reply_fields(message),
                       **payloads.price_reliability_state()})
            elif command in QUALITY_COMMANDS:
                quality.tracker = tracker
                quality._quality_command(command, message)
                next_state = 0.0
            elif command in {"loot_exclude", "loot_restore"}:
                _emit(_demo_not_drop(command, message, tracker, store, payloads))
                next_state = 0.0
            elif command in {"profile_save", "profile_delete", "profile_activate", "run_cost", "tablet_new", "tablet_restore"}:
                reply = profile_reply_fields(command, message)
                try:
                    notice = desk.handle(command, message, tracker)
                    undo, desk.undo = desk.undo, None
                    _emit({"type": "notice", **notice.fields, **reply, **({"undo": undo} if undo else {})})
                except InvalidProfile as error:
                    _emit({"type": "error", **error.args[0].fields, **reply,
                           **({"component_index": error.component_index} if error.component_index is not None else {})})
        _answering["cmd"] = None
        if time.monotonic() < next_state:
            time.sleep(0.05)  # Commands are handled immediately. State is published every 1 s.
            continue
        next_state = time.monotonic() + 1
        clock = datetime.now().astimezone()
        # New (empty) demo session: the overlay and dashboard do not show the simulated maps.
        shown = tracker if sessions.active == 1 else RunTracker()
        if shown is not tracker:
            # New session in demo: the inventory's "first reading" arrives 3 s later (mascot line).
            opened = new_sessions.setdefault(sessions.active, clock)
            if clock - opened >= timedelta(seconds=3):
                shown.first_inventory_at = opened + timedelta(seconds=3)
        run = shown.current
        state = [quality._with_quality(payloads.run(r, tracker.map_seconds_now(clock) if r is run else r.map_seconds,
                                                    r is run, shown.waiting)) for r in reversed(shown.runs)]
        demo_stats = _demo_stats(now, shown.session_stats(clock), pause_hideout) | {
            "league": league.id, "leagues": league.buckets()}
        _emit({
            "league": league.state(shown.runs), "prices": league.prices(),
            **payloads.price_reliability_state(),
            "type": "state", "location": tracker.location.value,
            "area": display_area(tracker.area), "current": state[0] if state else None, "runs": state,
            "session": shown.session_stats(clock),
            "stats": demo_stats | {"periods": league.periods(None, sessions.stats(sessions.active, demo_stats["periods"]))},
            "session_loot": league.session_loot(shown.runs, payloads.items),
            "profiles": desk.profiles(), "active_profile": desk.active_id(),
            "map_stock": _demo_stock(time.monotonic() - started, desk.active_profile(), catalog, clock),
            "exalted_per_divine": catalog.snapshot().exalted_per_divine,
            "divine_icon": payloads.icon("divine"), **say("engine.demo.simulated"),
            "session_info": sessions.info(), "session_prompt": sessions.prompt, "session_resumed": sessions.resumed,
            "baseline_read_at": baseline_read_at(shown),
            **dict(zip(("free_cells", "free_cells_at"), free_cells_state(shown))),
            "confidence": quality._runs_confidence(shown.runs),
            "capture": (live_capture := capture_at(time.monotonic() - started)),
            "notices": notices.state(live_capture, shown, sessions.active, quality.quality.counts(), quality.quality.entries,
                                     lambda key: (quality.quality.run_state(key) or ({}, 0, []))[1]),
            "label_upload": quality.label_upload_on,
            "inventory_value": 12.4 + (run.loot_divine if run else 0.0),
            "inventory_unpriced": any(stack.unpriced for stack in (shown.last_inventory or {}).values()),
        })
        time.sleep(1)


if __name__ == "__main__":
    raise SystemExit(main())
