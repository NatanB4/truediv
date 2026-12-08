"""Player sessions: a fresh start chosen by the player, distinct from strategy or cost profile.

Each run has `session_id`. There is only one active session (`active_session`
setting), where the engine saves new maps. On app launch, the
`session_on_open` setting decides what to do with the previous session: ask
(`ask`, default, continuing until the player answers), resume, or start a new one.

Migration: pre-session databases have runs without `session_id`. They are
split at archive and engine startup events recorded in
`truediv.log` (each engine startup used to start a new session). Anything
before the first event goes in the "Anterior" session. Only runs without a session are touched,
so rerunning changes nothing.
"""

from __future__ import annotations

from bisect import bisect_right
from datetime import datetime
from pathlib import Path
import re
from unicodedata import category

from truediv import coverage
from truediv.db_schema import ACTIVE_SETTING as ACTIVE_SETTING
from truediv.payloads import stacks
from truediv.quality_store import unread
from truediv.quotes import inventory_from_json
from truediv.run_check import LEAGUE, READABLE, START_INSTANT, aware
from truediv.runs import Run
from truediv.store import RunStore, history_record

OPEN_SETTING = "session_on_open"
OPEN_MODES = ("ask", "continue", "new")
OPEN_CHOICES = ("continue", "new")
# With "Always ask", resume without a prompt if the previous session had a map less than this many minutes ago
# (the app closed and reopened mid-game). 0 disables this behavior.
OPEN_RECENT_SETTING = "session_open_recent_min"
OPEN_RECENT_CHOICES = (0, 15, 30, 60)
OPEN_RECENT_DEFAULT = 30
DATE_NAME = "date"
PREVIOUS_NAME = "previous"
MAX_NAME = 60
# truediv.log lines that started a new session before this version.
_BOUNDARY = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}[+-]\d{4}) (?:Lendo |Sessão arquivada)")


class SessionError(ValueError):
    """Invalid request (empty name or nonexistent session). Becomes a message to the player."""


def clean_session_name(name: object) -> str:
    """Strip control characters before checking or saving a player-entered name."""
    return "".join(char for char in name if category(char) != "Cc").strip() if isinstance(name, str) else ""


def session_identity(session: dict) -> dict:
    return {key: session[key] for key in ("id", "name", "name_kind", "started_at") if key in session}


def log_boundaries(paths: list[Path]) -> list[datetime]:
    """Times when a session began (engine launch or archiving), in order."""
    found = []
    for path in paths:
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            match = _BOUNDARY.match(line)
            if match:
                found.append(datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S%z"))
    return sorted(found)


def migrate(store: RunStore, boundaries: list[datetime]) -> int:
    """Assigns runs without `session_id` to sessions. Returns how many sessions it created. Idempotent."""
    rows = store.db.execute(
        f"SELECT started_at, seed, ended_at FROM runs WHERE session_id IS NULL AND {READABLE} ORDER BY started_at").fetchall()
    if not rows:
        return 0
    groups: dict[int, list[tuple]] = {}
    for row in rows:
        groups.setdefault(bisect_right(boundaries, aware(row[0])), []).append(row)
    with store.db:  # All or nothing.
        for index, group in groups.items():
            ends = [row[2] for row in group if row[2]]
            kind = PREVIOUS_NAME if index == 0 else DATE_NAME
            cursor = store.db.execute("INSERT INTO sessions (name, name_kind, started_at, ended_at) VALUES ('', ?, ?, ?)",
                                      (kind, group[0][0], max(ends) if ends else group[-1][0]))
            store.db.executemany("UPDATE runs SET session_id = ? WHERE started_at = ? AND seed = ?",
                                 [(cursor.lastrowid, row[0], row[1]) for row in group])
    return len(groups)


_RUN_COLUMNS = ("area", "seed", "started_at", "ended_at", "entries", "deaths", "map_seconds", "loot_json",
                "missing_segments", "cost_json", "consumed_json", "stale_entries_json", "hideout_seconds",
                "excluded_json", "area_level", "loading_seconds", "death_seconds", "league", "league_confirmed",
                "quotes_json", "consumption_pending", "tooltip_partial_segments", "estimated_counts")


class SessionStore:
    """Session SQL (RunStore's `sessions` table)."""

    def __init__(self, store: RunStore) -> None:
        self.store = store
        self.db = store.db

    def create(self, name: str | None, at: datetime, league: str | None = None) -> int:
        """`league`: the league in use at the start (None = unrecorded)."""
        cursor = self.db.execute("INSERT INTO sessions (name, name_kind, started_at, league) VALUES (?, ?, ?, ?)",
                                 (name or "", DATE_NAME if name is None else None, at.isoformat(), league))
        self.store.commit()
        return cursor.lastrowid

    def set_league(self, session_id: int, league: str | None) -> None:
        """Only for sessions still without maps. Once there are maps, each map's league applies."""
        self.db.execute("UPDATE sessions SET league = ? WHERE id = ?", (league, session_id))
        self.db.commit()

    def leagues(self, session_id: int | None = None) -> dict[int, list[dict]]:
        """Per session, the leagues of its maps in order of appearance (None = unrecorded)."""
        rows = self.db.execute(
            f"""SELECT session_id, {LEAGUE} AS name, COUNT(*) FROM runs
               WHERE session_id IS NOT NULL AND {READABLE} AND (? IS NULL OR session_id = ?)
               GROUP BY session_id, name ORDER BY MIN(started_at)""", (session_id, session_id)).fetchall()
        found: dict[int, list[dict]] = {}
        for session, league, maps in rows:
            found.setdefault(session, []).append({"league": league, "maps": maps})
        return found

    _LIST = """SELECT id, name, name_kind, started_at, ended_at, league FROM sessions
               WHERE (? IS NULL OR id = ?) ORDER BY started_at DESC, id DESC"""

    def get(self, session_id: int | None) -> dict | None:
        if session_id is None:
            return None
        found = self._select(session_id)
        return found[0] if found else None

    def list(self) -> list[dict]:
        """Sessions with map count and profit (loot − cost), newest first. `maps` includes all maps in the session, which are
        removed if the session is deleted. `unreadable` counts maps that cannot be summed and are excluded from profit."""
        return self._select(None)

    def _select(self, session_id: int | None) -> list[dict]:
        rows = self.db.execute(self._LIST, (session_id, session_id)).fetchall()
        leagues = self.leagues(session_id)
        figures = coverage.stored_figures(self.db, session_id)
        sums = {row[0]: coverage.totals(figures.get(row[0], ())) for row in rows}
        # `league`: session league at startup. `leagues`: the maps' leagues (more than one if switched midway).
        return [{"id": i, "name": name, "name_kind": kind, "started_at": started, "ended_at": ended,
                 "maps": sums[i]["runs"] + sums[i]["unreadable"],
                 "profit_divine": sums[i]["loot_divine"], "unreadable": sums[i]["unreadable"],
                 "league": league, "leagues": leagues.get(i, [])}
                for i, name, kind, started, ended, league in rows]

    def identity(self, session_id: int) -> dict:
        """Name data in live state, without summing maps."""
        fields = ("id", "name", "name_kind", "started_at")
        row = self.db.execute(f"SELECT {', '.join(fields)} FROM sessions WHERE id = ?", (session_id,)).fetchone()
        return dict(zip(fields, row)) if row else {"id": session_id, "name": ""}

    def rename(self, session_id: int, name: str) -> None:
        self.db.execute("UPDATE sessions SET name = ?, name_kind = NULL WHERE id = ?", (name, session_id))
        self.db.commit()

    def set_ended(self, session_id: int, at: datetime | None) -> bool:
        cursor = self.db.execute("UPDATE sessions SET ended_at = ? WHERE id = ?",
                                 (at.isoformat() if at else None, session_id))
        self.store.commit()
        return cursor.rowcount != 0

    def delete(self, session_id: int) -> None:
        """Deletes a session and its maps. They disappear from all views and statistics."""
        picks = self.db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'unique_picks'").fetchone()
        with self.db:
            if picks:  # Unidentified uniques from the session's maps (v5).
                self.db.execute("DELETE FROM unique_picks WHERE (run_started_at, run_seed) IN "
                                "(SELECT started_at, seed FROM runs WHERE session_id = ?)", (session_id,))
            self.db.execute("DELETE FROM runs WHERE session_id = ?", (session_id,))
            self.db.execute("DELETE FROM sessions WHERE id = ?", (session_id,))

    def runs(self, session_id: int, *, key: tuple[str, int] | None = None) -> list[Run]:
        """Ordered session maps ready for RunTracker to resume, excluding maps that cannot be summed. These stay in the
        database as is, since their figures would corrupt live totals. An open map with a reading that cannot be
        read in full is flagged without writing it, so it is never confirmed or firm."""
        exact = "AND started_at = ? AND seed = ?" if key is not None else ""
        rows = self.db.execute(
            f"""SELECT {', '.join(_RUN_COLUMNS)}
               FROM runs WHERE session_id = ? AND {READABLE} {exact}
               ORDER BY {START_INSTANT}, started_at, seed""", (session_id, *(key or ()))).fetchall()
        result = []
        check = self.db.check
        for number, row in enumerate(check.rows(_RUN_COLUMNS, rows), start=1):
            (area, seed, started, ended, entries, deaths, seconds, loot, missing, cost, consumed, stale,
             hideout, excluded, level, loading, death, league, confirmed, quotes, consumption_pending, tooltip_partial,
             estimated_counts) = row
            parsed = history_record((started, seed, area, ended, entries, deaths, seconds, 0.0, loot, missing,
                                     cost, consumed, stale, excluded))
            if not ended and not missing and unread(self.db, (started, seed)):
                missing = 1
            result.append(Run(number, area, seed, aware(started), aware(ended) if ended else None, entries,
                              deaths, seconds, stacks(parsed["loot"], quotes), missing, parsed["cost"],
                              inventory_from_json(parsed["consumed"]), parsed["stale_baseline_entries"], hideout,
                              parsed["excluded"], level, loading, death, league, bool(confirmed),
                              damaged=(started, seed) in check.damaged, consumption_pending=bool(consumption_pending),
                              tooltip_partial_segments=tooltip_partial, estimated_counts=bool(estimated_counts)))
        return result
