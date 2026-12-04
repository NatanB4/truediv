"""The single rule for what counts in TrueDiv's numbers and for the session clock.

Map state (`RunState`, each map's `state` field on the dashboard and overlay):
- `waiting`: the current entry's return has not been read yet (the player is in the
  map or has returned and the reading is pending). Only the entry cost is displayed.
- `partial` (partial profit): an entry was left unread (`missing_segments`), or the map
  was left open and is no longer the current map (the engine closed without ending it). Loot is a lower bound.
- `confirmed`: all entries read. Zero loot here is a confirmed zero.

What each figure uses, consistently across live totals, the receipt, the table, and statistics:
- Totals (profit, loot, cost, maps, deaths, map time, and session time): all maps, with
  counts by state alongside (`coverage`) so players can see how many support the figure.
- Rates (Div/h in maps and with Hideout) and comparisons between sessions (G2, user decision of 30/11/2026):
  exclude only maps with "?" profit (incomplete readings or more than half of loot unpriced,
  confidence.py) and the map still awaiting its return. Profit and time come from the same maps. `counted` and
  `left_out` (in `coverage`) show how many were included and how many "?" maps were omitted. A "~" map is included and
  sets a flag on the rate (`rate_level`). With no maps, there is no rate (None, never 0).
- Percentiles, medians, and rates by map, strategy, and level (stats.py, map_median.py): the same maps as the
  rate, once closed (`COUNTED_SQL`). Open maps are included when closed because reentry can still change profit.
- Best map: confirmed maps (with the map's badge). Drops per map (map_drops.py): confirmed, closed maps
  (`CLOSED_CONFIRMED_SQL`).
- Confidence badge (firm, estimated, incomplete): follows the state. Partial maps are never firm. Waiting maps
  are excluded only from the firm count. Their uncertainty ("~" or "?") counts because their existing contribution is in the total
  (`in_seal`). They appear as "aguardando a volta" in the CSV. A lone waiting map with no uncertainty has no badge yet.

A map that cannot be summed (non-finite number, unreadable date or JSON, truediv/run_check.py) is excluded from
all of these on every screen and counted under `unreadable`.

Session clock: the sum of the map windows (from one map loading to the next loading or the
session ending, or through now for an open map). This is the same window as Div/h with Hideout per map.
Time while the engine is closed is excluded. On exit, the engine closes the open map. A map left open after
a crash is closed at the last observed instant when its session becomes active again or is ended on app
startup (`QualityMixin._settle_open_run`). Exception: if the engine reopens within
30 min and the session continues, the map remains open for reentry and the interval counts. The
same applies to a map that closed on app exit and is encountered in the same instance within that window
(`RunTracker._closed_map`). It reopens without another charge, and the closed interval counts.
"""

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
import math
import sqlite3

from truediv.confidence import Level
from truediv.costs import RunCost
from truediv.run_check import IN_PERIOD, READABLE, aware, rows as clean_rows, sound, unreadable
from truediv.run_level import LEVEL

MIN_RATE_SECONDS = 60.0  # Below this, the hourly rate is noise and is absent. At exactly 60 s, the rate exists.
# Closed map with every entry read, eligible for summing. The basis for drops per map.
CLOSED_CONFIRMED_SQL = f"ended_at IS NOT NULL AND missing_segments = 0 AND {READABLE}"
# Same set, excluding maps with "?" profit. The basis for percentiles, medians, and rates per map.
COUNTED_SQL = f"{CLOSED_CONFIRMED_SQL} AND {LEVEL} != '{Level.UNKNOWN.value}'"


class RunState(StrEnum):
    WAITING = "waiting"
    PARTIAL = "partial"
    CONFIRMED = "confirmed"


def run_state(missing: int, *, closed: bool, live: bool = False, waiting: bool = False) -> RunState:
    """`live`: the tracker's open map (the engine knows what is missing from it). `waiting`: the return for its
    current entry has not been read yet."""
    if live and waiting:
        return RunState.WAITING
    if missing > 0 or not (closed or live):
        return RunState.PARTIAL
    return RunState.CONFIRMED


def in_seal(state: RunState | str, level: str) -> bool:
    """Does the map count toward a group's badge (session, period, receipt)? While waiting for the return, it is still ineligible as firm,
    and its uncertainty counts. The UI uses the same rule (`inSeal`, coverage.js)."""
    return state != RunState.WAITING or level != Level.FIRM


@dataclass(frozen=True)
class Figures:
    """The numbers from a map that go into the sums."""

    state: RunState
    loot: float  # Counted loot (excluding items marked "not a drop").
    cost: float
    map_seconds: float
    window_seconds: float  # From map load to the next map load (through now if open).
    hideout_seconds: float = 0.0
    deaths: int = 0
    level: Level = Level.FIRM  # The level from the map's badge (run_level.py).

    @property
    def in_rate(self) -> bool:
        """Included in Div/h: the result was read and profit is not "?"."""
        return self.state is RunState.CONFIRMED and self.level is not Level.UNKNOWN

    @property
    def left_out(self) -> bool:
        """Excluded from Div/h because it is "?". A map waiting for its return has no result yet and is not counted here."""
        return self.state is not RunState.WAITING and not self.in_rate

    @property
    def sound(self) -> bool:
        """Can it be summed (run_check.py)? A map that cannot be summed stays out of the sums and counts under `unreadable`."""
        return sound(self.loot, self.cost, self.map_seconds, self.window_seconds, self.hideout_seconds, self.deaths)

    @property
    def profit(self) -> float:
        return self.loot - self.cost

    def real_seconds(self, pause_hideout: bool) -> float:
        return max(0.0, self.window_seconds - (self.hideout_seconds if pause_hideout else 0.0))


# A map that cannot be summed contributes only to the `unreadable` count.
UNREADABLE = Figures(RunState.PARTIAL, math.nan, 0.0, 0.0, 0.0)


def per_hour(profit: float, seconds: float) -> float | None:
    """Hourly rate, or None when there is too little time. Same rule as `perTime` in the UI (format.js)."""
    return profit / (seconds / 3600) if seconds >= MIN_RATE_SECONDS else None


def rate_level(levels: Iterable[Level]) -> str | None:
    """Rate flag: "approx" ("~") if any of its maps is "~", or None if there are no maps."""
    found = set(levels)
    return (Level.APPROX if Level.APPROX in found else Level.FIRM).value if found else None


def profit_level(levels: Iterable[Level | str | None]) -> str | None:
    """Flag for profit totals, including incomplete values or unreadable maps."""
    found = set(levels)
    return next((level.value for level in (Level.UNKNOWN, Level.APPROX, Level.FIRM) if level in found), None)


def window_seconds(started_at: datetime, ended_at: datetime | None, map_seconds: float) -> float:
    """Map window. With no known end (map left open), use only the time inside the map."""
    span = (ended_at - started_at).total_seconds() if ended_at is not None else 0.0
    return max(span, map_seconds)


def totals(runs: Iterable[Figures], pause_hideout: bool = False) -> dict:
    """Sums and rates for a set of maps (live session, receipt, or previous session)."""
    every = list(runs)
    rows = [row for row in every if row.sound]
    counted = [row for row in rows if row.in_rate]
    rate_divine = sum(row.profit for row in counted)
    rate_map_seconds = sum(row.map_seconds for row in counted)
    rate_real_seconds = sum(row.real_seconds(pause_hideout) for row in counted)
    return {
        "runs": len(rows),
        "unreadable": len(every) - len(rows),
        # Counts by state and, separately, which maps support the rates: how many were included and how many "?" were excluded.
        "coverage": {**{state.value: sum(1 for row in rows if row.state is state) for state in RunState},
                     "counted": len(counted), "left_out": sum(1 for row in rows if row.left_out)},
        "loot_divine": sum(row.profit for row in rows),  # Net profit: loot − cost.
        "profit_level": profit_level(row.level for row in rows) if len(rows) == len(every) else Level.UNKNOWN.value,
        "gross_divine": sum(row.loot for row in rows),
        "cost_divine": sum(row.cost for row in rows),
        "deaths": sum(row.deaths for row in rows),
        "map_seconds": sum(row.map_seconds for row in rows),
        "session_seconds": sum(row.window_seconds for row in rows),
        # With Hideout pause enabled, idle time in the Hideout is subtracted from real elapsed time.
        "real_seconds": sum(row.real_seconds(pause_hideout) for row in rows),
        # Numerator and denominators for the rates use only the maps included in those rates.
        "rate_divine": rate_divine,
        "rate_map_seconds": rate_map_seconds,
        "rate_real_seconds": rate_real_seconds,
        "rate_map": per_hour(rate_divine, rate_map_seconds),
        "rate_real": per_hour(rate_divine, rate_real_seconds),
        "rate_level": rate_level(row.level for row in counted),
    }


def tracker_figures(tracker, now: datetime) -> list[Figures]:
    """Maps in the active session (`RunTracker`), counting the open map through now."""
    rows = []
    for run in tracker.runs:
        live = run is tracker.current
        map_seconds = tracker.map_seconds_now(now) if live else run.map_seconds
        rows.append(Figures(
            run_state(run.missing_segments, closed=run.ended_at is not None, live=live, waiting=tracker.waiting),
            run.loot_divine, run.cost_divine, map_seconds,
            window_seconds(run.started_at, now - tracker.clock_shift if live else run.ended_at, map_seconds),
            run.hideout_seconds + (tracker.hideout_stretch(now) if live else 0.0), run.deaths))
        unread = run.missing_segments > 0 or rows[-1].state is RunState.PARTIAL
        rows[-1] = replace(rows[-1], level=tracker.levels.of(run, unread))
    return rows


_STORED = ("session_id", "started_at", "seed", "ended_at", "map_seconds", "hideout_seconds", "missing_segments",
           "loot_divine", "cost_json", "deaths")


def stored_figures(db: sqlite3.Connection, session_id: int | None = None,
                   since: str | None = None) -> dict[int | None, list[Figures]]:
    """Saved maps by session (all or just `session_id`) from `since` onward. A map still open in the database
    counts as partial because the tracker knows the state of the current map (`tracker_figures`)."""
    rows = db.execute(
        f"""SELECT {', '.join(_STORED)}, {LEVEL}, {READABLE}
            FROM runs WHERE (? IS NULL OR session_id = ?) AND {IN_PERIOD}
            ORDER BY started_at""", (session_id, session_id, since, since)).fetchall()
    sessions: dict[int | None, list[Figures]] = {}
    for session, started, _, ended, seconds, hideout, missing, loot, cost_json, deaths, level, readable in clean_rows(
            db, (*_STORED, "level", "readable"), rows):
        # Same cost as in the list. Invalid rows lack quotes. Costs for maps that cannot be summed are not read.
        cost = RunCost.from_json(cost_json) if readable else None
        sessions.setdefault(session, []).append(Figures(
            run_state(missing, closed=ended is not None), loot, cost.total if cost else 0.0, seconds,
            window_seconds(aware(started), aware(ended) if ended else None, seconds), hideout, deaths, Level(level),
        ) if readable else UNREADABLE)
    return sessions


def scope_figures(db: sqlite3.Connection, tracker, active: int | None, scope: int | None, now: datetime,
                  since: str | None = None) -> tuple[list[Figures], Figures | None]:
    """Maps from a session (`scope`, None = all) starting from `since`, plus the current map separately. The active session
    comes from the tracker, like the live totals. Other sessions come from the database. The receipt and
    `history` totals use the same data. Maps that cannot be summed go into `closed` as `UNREADABLE`."""
    closed: list[Figures] = []
    if scope is None or scope != active:
        closed = [row for session, rows in stored_figures(db, scope, since).items() if session != active for row in rows]
    if scope is not None and scope != active:
        return closed, None
    live, floor = None, aware(since) if since is not None else None
    broken = unreadable(db, active, since)  # These did not enter the tracker when the session opened (`SessionStore.runs`).
    closed += [UNREADABLE] * len(broken)
    skip = {(started, seed) for started, seed, _ in broken}
    for run, row in zip(tracker.runs, tracker_figures(tracker, now), strict=True):
        if floor is not None and run.started_at < floor or (run.started_at.isoformat(), run.seed) in skip:
            continue
        if run is tracker.current and row.sound:
            live = row
        else:
            closed.append(row)
    return closed, live
