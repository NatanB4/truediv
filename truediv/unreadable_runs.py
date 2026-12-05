"""Queries and explicit actions for stored maps that were excluded from sums."""

from datetime import datetime
from hashlib import sha256
import json
import sqlite3

from truediv.messages import message_text, say
from truediv import run_check
from truediv.league import scope_name
from truediv.payloads import display_area
from truediv.stats import period_starts
from truediv.store import ANY_LEAGUE, HISTORY_LIMIT, league_filter

READ_COMMANDS = {"unreadable_runs", "unreadable_preview"}
WRITE_COMMANDS = {"unreadable_repair", "unreadable_delete"}
COMMANDS = READ_COMMANDS | WRITE_COMMANDS
RANGES = {"today", "week", "month", "all"}
_SCOPE = f"NOT {run_check.READABLE} AND (? IS NULL OR session_id = ?) AND {run_check.IN_PERIOD}"
_KEY_COLUMNS = ("started_at", "seed")
_RAW_KEY = ", ".join(f"typeof({name}), CASE WHEN typeof({name}) = 'text' THEN CAST({name} AS BLOB) ELSE {name} END"
                     for name in _KEY_COLUMNS)


def _key(rowid: int, storage: tuple) -> str:
    # Invalid text and BLOBs can share bytes. Integers and reals do not pass through JavaScript Number.
    raw_key = json.dumps([value.hex() if isinstance(value, (bytes, float)) else str(value) for value in storage])
    return f"{rowid}:{sha256(raw_key.encode()).hexdigest()}"


def _target(db, key: object) -> tuple[str, tuple] | None:
    if not isinstance(key, str) or len(key) > 85:
        return None
    try:
        rowid = int(key.split(":", 1)[0])
    except ValueError:
        return None
    if not -(2**63) <= rowid < 2**63:
        return None
    # rowid only locates the primary key. The marker checks start and seed even if SQLite reuses the rowid.
    storage = db.execute(f"SELECT {_RAW_KEY} FROM runs WHERE rowid = ?", (rowid,)).fetchone()
    if storage is None or _key(rowid, storage) != key:
        return None
    # Same condition for locating, counting, and deleting. CAST recreates the original TEXT, including invalid UTF-8.
    start_type, _, seed_type, _ = storage
    clauses = [f"typeof({column}) = ? AND {column} IS " + ("CAST(? AS TEXT)" if kind == "text" else "?")
               for column, kind in zip(_KEY_COLUMNS, (start_type, seed_type), strict=True)]
    return f"{' AND '.join(clauses)} AND NOT {run_check.READABLE}", storage


def _date(start_type: str, start: object) -> str | None:
    if start_type == "text":
        try:
            at = run_check.aware(run_check.decoded(start))
            at.astimezone()  # Confirms the timestamp can be displayed in the local time zone.
            return at.isoformat()
        except run_check.BROKEN:
            pass
    return None


def _area(area: object) -> str | None:
    return (display_area(run_check.as_text(area)) or None) if area is not None else None


def incomplete_history(db, session: int | None, since: str | None) -> tuple[list[dict], int]:
    """Display fields for incomplete legacy maps, without reading them as financial records."""
    rows = db.execute(f"""SELECT rowid, typeof(started_at), CAST(started_at AS BLOB), CAST(area AS BLOB),
                                 entries, deaths, map_seconds, COUNT(*) OVER ()
                          FROM runs WHERE {run_check.INCOMPLETE} AND {_SCOPE}
                          ORDER BY {run_check.START_INSTANT} DESC, started_at DESC, seed DESC LIMIT ?""",
                      (session, session, since, since, HISTORY_LIMIT)).fetchall()
    maps = [{"key": str(rowid), "started_at": _date(start_type, start), "name": _area(area),
             "entries": entries if type(entries) is int and entries >= 1 else None,
             "deaths": deaths if type(deaths) is int and deaths >= 0 else None,
             "seconds": seconds if run_check.timed(seconds) and seconds >= 0 else None, "loot_divine": None}
            for rowid, start_type, start, area, entries, deaths, seconds, _ in rows]
    return maps, rows[0][-1] if rows else 0


def _listed(db, session: int | None, since: str | None, league: object) -> list[dict]:
    rows = db.execute(f"""SELECT rowid, {_RAW_KEY}, CAST(area AS BLOB), {run_check.PROBLEM}
                          FROM runs WHERE {_SCOPE} AND (? OR {run_check.LEAGUE} IS ?)
                          ORDER BY {run_check.START_INSTANT} DESC, started_at DESC, seed DESC""",
                      (session, session, since, since, *league_filter(league)))
    return [{"key": _key(rowid, (start_type, start, seed_type, seed)), "started_at": _date(start_type, start),
             "area": _area(area),
             "reason": reason, "can_repair": reason == run_check.Problem.MISMATCH}
            for rowid, start_type, start, seed_type, seed, area, reason in rows]


def attend(engine, command: str, message: dict, now: datetime) -> None:
    db = engine.store.db
    if command == "unreadable_runs":
        period = message.get("range", "all")
        if not isinstance(period, str) or period not in RANGES:
            engine.emit({"type": "error", **say("engine.command.period_invalid")})
            return
        scope = engine._scope(message.get("session"))
        start = period_starts(now).get(period)
        league = engine._league_scope(message["league"]) if "league" in message else ANY_LEAGUE
        engine.emit({"type": command, "session": "all" if scope is None else scope, "range": period,
                     **({"league": scope_name(league)} if league is not ANY_LEAGUE else {}),
                     "runs": _listed(db, scope, start.isoformat() if start else None, league)})
        return
    confirmed = message.get("confirm") is True and type(message.get("maps")) is int and message["maps"] == 1
    if command == "unreadable_delete" and not confirmed:
        engine.emit({"type": "error", **say("engine.run.delete_confirm")})
        return
    key = message.get("key")
    target = _target(db, key)
    if target is None:
        engine.emit({"type": "error", **say("engine.run.invalid")})
        return
    where, values = target
    if command == "unreadable_preview":
        (count,) = db.execute(f"SELECT COUNT(*) FROM runs WHERE {where}", values).fetchone()
        engine.emit({"type": command, "key": key, "maps": count})
        return
    try:
        _change(engine, command, where, values)
    except ActionError as error:
        engine.emit({"type": "error", **error.args[0].fields})
        return
    engine.stats.invalidate()
    engine.emit({"type": command, "key": key, "maps": 1})
    engine.publish(force=True)


class ActionError(Exception):
    """The requested action no longer applies to the record found."""


def _change(engine, command: str, where: str, values: tuple) -> None:
    db = engine.store.db
    with engine.store.transaction():
        row = db.execute(f"""SELECT session_id, started_at, seed, {run_check.PROBLEM}, loot_json, excluded_json
                             FROM runs WHERE {where}""", values).fetchone()
        if row is None:
            raise ActionError(message_text("engine.run.no_longer_unreadable"))
        owner, start, seed, reason, loot, excluded = row
        active = owner is not None and owner == engine.session_id
        restored = None
        if command == "unreadable_repair":
            if reason != run_check.Problem.MISMATCH:
                raise ActionError(message_text("engine.run.repair_mismatch"))
            total = run_check.stored_loot_total(json.loads(loot), json.loads(excluded))
            changed = db.execute(f"UPDATE runs SET loot_divine = ? WHERE {where} RETURNING 1",
                                 (total, *values)).fetchall()
            if active:
                (restored,) = engine.sessions.runs(owner, key=(start, seed))
        elif command == "unreadable_delete":
            changed = db.execute(f"DELETE FROM runs WHERE {where} RETURNING 1", values).fetchall()
        else:
            raise ActionError(message_text("engine.run.action_invalid"))
        if len(changed) != 1:
            raise sqlite3.IntegrityError("A ação deveria alterar exatamente um mapa.")
        if active:
            (lost,) = db.execute(f"SELECT COUNT(*) FROM runs WHERE {_SCOPE}", (owner, owner, None, None)).fetchone()
    if active:
        engine.tracker.unreadable = lost
        engine.tracker.version += 1
    if command == "unreadable_delete":
        _forget_saved_map(engine, start, seed, owner)
    elif restored is not None:
        tracker = engine.tracker
        if not any(run.started_at.isoformat() == start and run.seed == seed for run in tracker.runs):
            tracker.restore_record(restored)


def _forget_saved_map(engine, start, seed, owner) -> None:
    def matches(run):
        return run is not None and run.started_at.isoformat() == start and run.seed == seed

    tracker = engine.tracker
    if owner is not None and owner == engine.session_id:
        tracked = next((run for run in tracker.runs if matches(run)), None)
        if tracked is not None:
            tracker.forget_record(tracked)
    pending = engine.__dict__.get("_unsaved", {})
    for key, (run, session) in list(pending.items()):
        if session == owner and matches(run):
            del pending[key]
    engine._late_reads[:] = [late for late in engine._late_reads
                            if late.session_id != owner or late.back is None or not matches(late.back.run)]
