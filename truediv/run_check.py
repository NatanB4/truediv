"""Stored map with a damaged field. One rule for the list, totals, receipt, CSV, sessions,
statistics, and tracker. The rule and reader accept the same set. Callers reading `runs` filter by `READABLE` and use
`rows` to receive neutral values for fields as needed. This never rewrites or deletes data.

- **Map money, identity, or time** (loot, quotes, cost, "not a drop" flags affecting loot, start, end, seed, and
  time in map) is unreadable: exclude the map from sums and readable lists, because adding one of these numbers makes
  `null` in the message, and the UI would display 0.00 for all the other maps' profit. Count excluded maps in `unreadable`,
  and mark overall profit "?" (`confidence.combine`), since the missing value cannot be estimated.
- **Missing field recorded by schema repair, or NULL in an original required field**: keep the map in the incomplete
  list and exclude it from sums.
- **Secondary field** (spend, loading, death loading, stale baseline, Hideout, deaths, entries, unread entries, name, level, and
  map league) is unreadable: use a neutral value, keep the map in profit, and give it at least a "~" badge (`damaged`).

Non-UTF-8 text does not crash reading. SQLite passes text to the rule as bytes, and `BadText` shows what it
can. Costs have another safeguard: a cost row with an invalid value becomes "unquoted" (`CostLine.from_dict`).
Log one line per map per execution, without its contents.
"""

from datetime import UTC, datetime, timedelta
from enum import StrEnum
import json
import logging
import math
import sqlite3

_LOG = logging.getLogger(__name__)
CEILING = 1e15  # Above this is an overflow instead of a value. A float cannot store the cents, and a thousand maps remain summable.
TIME_CEILING = 1e9  # Seconds: no map lasts 30 years, and adding this to a date will not overflow the calendar.
COLUMNS = ("started_at", "seed", "ended_at", "map_seconds", "loot_divine", "loot_json", "quotes_json", "cost_json",
           "excluded_json", "area", "area_level", "entries", "deaths", "hideout_seconds", "loading_seconds",
           "death_seconds", "missing_segments", "consumed_json", "stale_entries_json", "league", "league_confirmed",
           "consumption_pending", "tooltip_partial_segments", "repair_missing", "estimated_counts")
# Original NOT NULL columns that v12 may have restored without values. An open map legitimately has no end.
_REPAIRED_REQUIRED = ("area", "entries", "deaths", "map_seconds", "loot_divine", "loot_json", "missing_segments")
INCOMPLETE = "(repair_missing <> '' OR " + " OR ".join(f"{column} IS NULL" for column in _REPAIRED_REQUIRED) + ")"


def _safe(column: str) -> str:
    """Column value in a form a SQLite function can receive: text as bytes (non-UTF-8 text cannot even reach
    a Python function) and BLOBs, which no `runs` column stores, as infinity (never a valid value)."""
    return f"CASE typeof({column}) WHEN 'text' THEN CAST({column} AS BLOB) WHEN 'blob' THEN 9e999 ELSE {column} END"


# SQL condition for the rule, registered on each connection (`register`). Every query that sums or lists maps uses it.
READABLE_ARGS = ", ".join(map(_safe, COLUMNS))
READABLE = f"run_readable({READABLE_ARGS})"
PROBLEM = f"run_problem({READABLE_ARGS})"
LEAGUE = f"run_league({_safe('league')})"  # Map league in filters. Unreadable means unrecorded.
IN_PERIOD = "(? IS NULL OR at_or_after(CAST(started_at AS BLOB), ?))"
START_INSTANT = "run_instant(CAST(started_at AS BLOB))"
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_MICROSECOND = timedelta(microseconds=1)
# OSError: naive date before 1970 on Windows. RecursionError: JSON nested too deeply.
BROKEN = (ValueError, TypeError, KeyError, AttributeError, OverflowError, OSError, RecursionError)


class BadText(str):
    """Non-UTF-8 database text with bad bytes replaced. For display only, never to be written back."""


def _text(raw: bytes) -> str:
    """How SQLite returns text. Valid UTF-8 comes through with Python's default behavior."""
    try:
        return raw.decode()
    except UnicodeDecodeError:
        return BadText(raw.decode(errors="replace"))


def as_text(value: object) -> str:
    """Displayable text from a damaged text field (BLOB, non-UTF-8 bytes, or number)."""
    return value.decode(errors="replace") if isinstance(value, bytes) else str(value)


def sound(*numbers) -> bool:
    """All are summable numbers: finite, within the limit, and actual numbers (excluding booleans and text)."""
    return all(isinstance(n, (int, float)) and not isinstance(n, bool) and abs(n) <= CEILING for n in numbers)


def sound_unit(unit: object) -> bool:
    """Summable stored unit price, including a quote of zero."""
    return sound(unit) and unit >= 0


def timed(seconds: object) -> bool:
    """A time that can be added to other times or to a date."""
    return sound(seconds) and abs(seconds) <= TIME_CEILING


def aware(iso: str) -> datetime:
    """Stored date with time zone. Without a time zone, assume local time. Text with replacement characters is not a date,
    because Python accepts any character in place of "T"."""
    at = datetime.fromisoformat(_good(iso))
    return at if at.tzinfo else at.astimezone()


def at_or_after(started_at: bytes | str, since: str) -> bool:
    """Did the map start in the period? Compare instants because database timestamps carry the time zone in effect when
    saved. This is the SQLite function registered by `RunStore` (`IN_PERIOD`), the same rule as `stats.period_stats`.
    Unreadable dates belong to no period, so a damaged map does not break queries for other maps."""
    try:
        return aware(started_at.decode() if isinstance(started_at, bytes) else started_at) >= aware(since)
    except BROKEN:
        return False


def _instant(value: bytes | str) -> int | None:
    """Chronological key in microseconds without converting the stored ISO value identifying the map."""
    try:
        return (aware(decoded(value)) - _EPOCH) // _MICROSECOND
    except BROKEN:
        return None


def parsed(raw: object, kind: type) -> dict | list:
    """JSON for a column where missing and `null` mean the same thing (quotes and cost)."""
    return _read(None if raw == "null" else raw, kind)


def _read(raw: object, kind: type) -> dict | list:
    """Column JSON in the expected type (empty value of that type when absent or empty). Anything else raises."""
    value = json.loads(_good(raw)) if raw else kind()
    if not isinstance(value, kind):
        raise TypeError("JSON de outro tipo")
    return value


def _good(value: object) -> str:
    if not isinstance(value, str) or isinstance(value, BadText):
        raise ValueError("texto ilegível")
    return value


class InvalidPrice(ValueError):
    """A quantity, price, or item sum is out of range."""


def stored_loot_total(loot: dict, excluded: list[str] | None = None, *, with_lots: bool = False) -> float:
    """Sums recorded pairs counting as drops, without inventing prices for invalid data."""
    skipped = set(excluded or ())
    values = {}
    for key, pair in loot.items():
        if not isinstance(pair, (tuple, list)):
            raise TypeError("par de loot ilegível")
        quantity, unit = pair[:2] if with_lots else pair
        if not sound(quantity) or not sound_unit(unit):
            raise InvalidPrice
        values[key] = quantity * unit
    total = sum(value for key, value in values.items() if key not in skipped)
    if not sound(sum(values.values())) or not sound(total):
        raise InvalidPrice
    return total


def _cost(raw: object) -> None:
    """Can the cost be read? Missing or empty means no map cost. Each row's value is checked in `CostLine.from_dict`."""
    lines = parsed(raw, dict).get("lines", [])
    if not isinstance(lines, list) or not all(isinstance(line, dict) for line in lines):
        raise TypeError("custo ilegível")


class Problem(StrEnum):
    INCOMPLETE = "incomplete_record"
    DATE = "invalid_date"
    NUMBER = "invalid_number"
    DURATION = "negative_duration"
    LOOT = "invalid_loot"
    PRICE = "invalid_price"
    COST_OR_QUOTES = "invalid_cost_or_quotes"
    EXCLUDED = "invalid_exclusions"
    MISMATCH = "loot_mismatch"


def problem(row: dict) -> Problem | None:
    """What prevents summing the map (for logging, without contents), or None if it is good. `row`: the `COLUMNS`."""
    if row["repair_missing"] or any(row[column] is None for column in _REPAIRED_REQUIRED):
        return Problem.INCOMPLETE
    try:
        aware(row["started_at"]).astimezone()
        if row["ended_at"] is not None:
            aware(row["ended_at"]).astimezone()
    except BROKEN:
        return Problem.DATE
    if not (timed(row["map_seconds"]) and sound(row["loot_divine"])) or type(row["seed"]) is not int:
        return Problem.NUMBER
    if row["map_seconds"] < 0:
        return Problem.DURATION
    excluded = _excluded(row["excluded_json"])
    try:
        counted = stored_loot_total(json.loads(_good(row["loot_json"])), excluded)
    except InvalidPrice:
        return Problem.PRICE
    except BROKEN:
        return Problem.LOOT
    try:
        parsed(row["quotes_json"], dict)
        _cost(row["cost_json"])
    except BROKEN:
        return Problem.COST_OR_QUOTES
    if not math.isclose(counted, row["loot_divine"], rel_tol=1e-9, abs_tol=1e-9):
        if excluded is None:
            return Problem.EXCLUDED
        return Problem.MISMATCH
    return None


def _excluded(raw: object) -> list[str] | None:
    """Items marked "not a drop", or None if unreadable."""
    try:
        found = _read(raw, list) if raw else None
    except BROKEN:
        return None
    return found if found is not None and all(isinstance(key, str) for key in found) else None


def neutral(row: dict) -> dict:
    """Unreadable secondary fields with the neutral value for each (in the form that would go into the database)."""
    fixes: dict = {}
    for key, value, good in (("entries", 1, sound), ("deaths", 0, sound), ("hideout_seconds", 0.0, timed),
                             ("missing_segments", 1, sound)):
        if not good(row[key]):
            fixes[key] = value  # Unreadable count of unread entries = 1, so profit remains partial ("?") and never confirmed.
    tooltip = row["tooltip_partial_segments"]
    if type(tooltip) is not int or not 0 <= tooltip <= fixes.get("missing_segments", row["missing_segments"]):
        fixes["tooltip_partial_segments"] = 0  # The incomplete entry flag stays in missing_segments.
    if type(row["estimated_counts"]) is not int or row["estimated_counts"] not in (0, 1):
        fixes["estimated_counts"] = 1
    for key, good in (("loading_seconds", timed), ("death_seconds", timed), ("area_level", sound)):
        if row[key] is not None and not good(row[key]):
            fixes[key] = None  # As with runs from before the measurement.
    if _excluded(row["excluded_json"]) is None:
        fixes["excluded_json"] = "[]"
    for key, kind, check, empty in (("consumed_json", dict, lambda raw: stored_loot_total(raw, with_lots=True), "{}"),
                                    ("stale_entries_json", list, len, "[]")):
        try:
            check(_read(row[key], kind))
        except BROKEN:
            fixes[key] = empty
    if row["league"] is not None and _league(row["league"]) is None:
        fixes |= {"league": None, "league_confirmed": 0}
    elif not sound(row["league_confirmed"]):
        fixes["league_confirmed"] = 0
    if row["consumption_pending"] not in (0, 1):
        fixes["consumption_pending"] = 1
    if not isinstance(row["area"], str) or isinstance(row["area"], BadText):
        fixes["area"] = None  # Get the displayable name from the value itself (`as_text`).
    return fixes


def drop_row(area: object, loot: str, excluded: object, level: object, *rest) -> tuple:
    """A drop table row (map_drops.py) with unreadable secondary fields neutralized, as in the other views."""
    return (area if isinstance(area, str) else as_text(area), loot, excluded if _excluded(excluded) is not None else "[]",
            level if level is None or sound(level) else None, *rest)


def _league(value: object) -> str | None:
    return value if isinstance(value, str) and not isinstance(value, BadText) else None


def mark_of(columns: tuple) -> tuple:
    """Inputs to a cached verdict: numbers as is and the length and hash of each text value (bytes). A hash of
    the whole row is unsuitable because 0 hashes like empty text and infinity hashes like 314159."""
    return tuple((len(value), hash(value)) if isinstance(value, bytes) else value for value in columns)


class RunCheck:
    """SQLite function `run_readable`. Cache each map's verdict and recompute only when the row changes.
    Queries visit every map, and checking them requires reading their JSON."""

    def __init__(self) -> None:
        self._seen: dict[tuple, tuple[tuple, Problem | None]] = {}
        self._warned: set[tuple] = set()
        self.damaged: dict[tuple, dict] = {}  # (start, seed) → unreadable secondary fields with their neutral values.

    def __call__(self, *columns) -> bool:
        return self.reason(*columns) is None

    def reason(self, *columns) -> Problem | None:
        key, mark = (decoded(columns[0]), columns[1]), mark_of(columns)
        found = self._seen.get(key)
        if found is None or found[0] != mark:
            found = self._seen[key] = (mark, self._judge(key, dict(zip(COLUMNS, map(decoded, columns), strict=True))))
        return found[1]

    def _judge(self, key: tuple, row: dict) -> Problem | None:
        reason = problem(row)
        fixes = neutral(row) if reason is None else {}
        self.damaged.pop(key, None)
        if fixes:
            self.damaged[key] = fixes
        if (reason or fixes) and key not in self._warned:
            self._warned.add(key)
            if reason:
                _LOG.warning("Mapa gravado que não dá para somar (%s): fica fora do lucro, do Div/h e das "
                             "estatísticas. Nada foi regravado.", reason)
            else:
                _LOG.warning("Mapa gravado com campo ilegível (%s): o campo fica neutro, e o mapa segue no lucro, marcado "
                             "como estimado. Nada foi regravado.", ", ".join(fixes))
        return reason

    def rows(self, names: tuple[str, ...], found: list[tuple]) -> list[tuple]:
        """Rows with damaged fields neutralized. `names`: each column name (including `started_at` and `seed`)."""
        if not self.damaged:
            return found
        start, seed = names.index("started_at"), names.index("seed")
        return [self._fixed(names, row, self.damaged.get((row[start], row[seed]))) for row in found]

    @staticmethod
    def _fixed(names: tuple[str, ...], row: tuple, fixes: dict | None) -> tuple:
        if fixes is None:
            return row
        return tuple(as_text(value) if name == "area" and "area" in fixes else fixes.get(name, value)
                     for name, value in zip(names, row))

    def kept(self, key: tuple, values: dict) -> set[str]:
        """Columns a map write cannot touch because they are damaged in the database, and the value that would overwrite them
        is only the neutral value used to read them."""
        fixes = self.damaged.get(key)
        return {name for name, value in values.items() if name in fixes and fixes[name] == value} if fixes else set()

    def written(self, key: tuple, names: set[str]) -> None:
        """Columns changed by a map write are no longer unreadable. Without this, the next write would skip a column
        returning to its neutral value until a query checked the row again."""
        fixes = {name: value for name, value in self.damaged.pop(key, {}).items() if name not in names}
        if fixes:
            self.damaged[key] = fixes


def decoded(value: object) -> object:
    return _text(value) if isinstance(value, bytes) else value


class Connection(sqlite3.Connection):
    """`RunStore` connection with map validation (`check`) and profit level (`level`)."""

    check: RunCheck
    level: object  # run_level.StoredLevel


def register(db: Connection) -> None:
    """Map SQL functions and text reading on the connection opened by `RunStore`."""
    db.text_factory = _text
    db.check = RunCheck()
    db.create_function("at_or_after", 2, at_or_after, deterministic=True)  # Period boundaries.
    db.create_function("run_instant", 1, _instant, deterministic=True)
    db.create_function("run_readable", len(COLUMNS), db.check, deterministic=True)
    db.create_function("run_problem", len(COLUMNS), db.check.reason, deterministic=True)
    db.create_function("run_league", 1, lambda value: _league(decoded(value)), deterministic=True)


def rows(db: sqlite3.Connection, names: tuple[str, ...], found: list[tuple]) -> list[tuple]:
    """Connection's `RunCheck.rows`. With no connection (database opened without `RunStore`), return rows as is."""
    check = getattr(db, "check", None)
    return check.rows(names, found) if check is not None else found


def unreadable(db: sqlite3.Connection, session_id: int | None = None,
               since: str | None = None) -> list[tuple[str, int, str]]:
    """(start, seed, area) for maps that cannot be summed, within a session (None = all) and period."""
    found = db.execute(
        f"""SELECT started_at, seed, area FROM runs
           WHERE NOT {READABLE} AND (? IS NULL OR session_id = ?) AND {IN_PERIOD}
           ORDER BY started_at""", (session_id, session_id, since, since)).fetchall()
    return [(as_text(started), seed, as_text(area)) for started, seed, area in found]
