"""The league the player plays in: chosen by the player, never guessed silently (W7, L8).

The current league determines where quotes come from and is recorded on each map and
session. In order of precedence, it is:

1. The one the player chose or confirmed on the dashboard (stored in the database).
2. With no dashboard choice, the one set by `TRUEDIV_PRICE_FEED_LEAGUE` (explicit configuration).
3. Without either, the league whose quotes the app was already using, from the snapshot the
   old automatic mode left in cache. It stays in use as **unconfirmed**. The dashboard
   shows it and requests confirmation, and maps played in the meantime are flagged
   (`league_confirmed` 0).
4. On a new PC, **none**. The shipped catalog's league belongs to whoever generated it (and may have
   ended already). Items remain unquoted until the player chooses.

Selectable leagues come from the price server (`leagues.json`). The league is never read from game
memory or inferred from player actions. Choosing and confirming require the list. When
the list is missing or excludes the league (an ended league), the engine explains why it cannot proceed
and keeps the unconfirmed flag.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
import sqlite3
from typing import Callable

from truediv.messages import message_text
from truediv import quote_age
from truediv.league_open import SETTING_OPEN_SINCE, instant as _instant, made_without_league
from truediv.price_client import league_name
from truediv.store import ANY_LEAGUE, RunStore

SETTING = "league"  # Current league.
SETTING_BY = "league_chosen_by"  # Who selected it. Missing = in use without confirmation.
SETTING_AT = "league_chosen_at"
SETTING_RETIRED = "league_retired"
_OPEN_SLACK = timedelta(days=1)  # The map uses its Client.txt timestamp, which can be much earlier than when the engine sees it (PC suspended).
BY_PLAYER = "player"
BY_ENV = "env"
# `state.league.list`: source of the league list, used to tell the player why it may be missing.
LIST_OK = "ok"  # From the server, in this execution.
LIST_CACHED = "cached"  # Last list sent by the server, stored on disk.
LIST_EMPTY = "empty"  # The server responded with no leagues.
LIST_WAITING = "waiting"  # The request has not returned yet.
LIST_UNAVAILABLE = "unavailable"  # Offline, server down, or list missing.
NO_LIST = message_text("engine.league.list_unavailable")
NOT_LISTED = message_text("engine.league.not_listed")
UNKNOWN = "unknown"  # Protocol group for maps without a recorded league (before W7).


class LeagueError(ValueError):
    """Invalid request. The message goes to the player."""


def _clean(league: object) -> str | None:
    try:
        return league_name(league)
    except ValueError:
        return None


@dataclass(frozen=True)
class Choice:
    id: str | None  # None = no known league (no prices).
    chosen_by: str | None = None
    chosen_at: str | None = None

    @property
    def confirmed(self) -> bool:
        return self.id is not None and self.chosen_by is not None


class LeagueDesk:
    """Stores the selection and the server's league list, and builds `state.league`."""

    def __init__(self, store: RunStore, env_league: str = "", in_use: Callable[[], str | None] = lambda: None) -> None:
        self.store = store
        self.available: list[dict] = []  # Leagues with quotes on the server: {id, name, fetched_at}.
        self.available_at: str | None = None
        self._index_order: int | None = None
        self.open_since = _instant(store.setting(SETTING_OPEN_SINCE))
        self._open_saved = self.open_since is not None
        store.db.level.open_since = lambda: self.open_since  # Rate level (run_level.py) follows the same flag as the badge.
        saved, by = _clean(store.setting(SETTING)), store.setting(SETTING_BY)
        env = _clean(env_league)
        # Variable set to something other than a league name ("auto" is the old default and does not count). Engine startup
        # logs a warning so the configuration does not silently disappear.
        self.ignored_env = env is None and env_league.strip() not in ("", "auto")
        if saved and by == BY_PLAYER:
            self.choice = Choice(saved, BY_PLAYER, store.setting(SETTING_AT))
        elif env:
            self.choice = Choice(env, BY_ENV)
        else:
            if not saved:  # First launch: keep the league the app was using, pending confirmation, or none.
                saved = _clean(in_use())
                if saved:
                    store.set_setting(SETTING, saved)
            self.choice = Choice(saved)
        self.retired = self.choice.id is not None and store.setting(SETTING_RETIRED) == self.choice.id
        self._retirement_saved = self.retired

    @property
    def active_id(self) -> str | None:
        return None if self.retired else self.choice.id

    def tag(self) -> tuple[str | None, bool]:
        """(current league, confirmed?) to save with the map that starts now."""
        league = self.active_id
        if league is None:
            since = quote_age.now() - _OPEN_SLACK
            if self.open_since is None or since < self.open_since:  # Clock moved backward. Use the earlier time.
                self.open_since, self._open_saved = since, False
            self._save_open_since()
        return league, league is not None and self.choice.confirmed

    def _save_open_since(self) -> None:
        if not self._open_saved:
            try:
                self.store.set_setting(SETTING_OPEN_SINCE, self.open_since.isoformat())
                self._open_saved = True
            except sqlite3.Error:  # The map starts anyway. Try again on the next one.
                self.store.db.rollback()

    def unchosen(self, league: object, started_at: str, recorded: bool = False) -> bool:
        """Was the map played without a league selected? (Excludes older maps that predate recording leagues.) There are two possible
        proofs and one is enough: it started after `open_since`, or all its loot has recorded provenance (`recorded`), introduced
        alongside league recording. The second applies when the timestamp is missing, unreadable, or too early (PC suspended)."""
        return made_without_league(league, started_at, self.open_since, recorded)

    def set_available(self, leagues: list[dict], at: datetime | None, observed_order: int | None = None) -> None:
        """`at`: when the list arrived from the server on this run. None when it came from the disk cache."""
        self.available, self.available_at = leagues, at.isoformat() if at else None
        self._index_order = observed_order
        if self.choice.id and leagues and not self._listed(self.choice.id):
            self.retired = True

    def save_retirement(self) -> None:
        if self.retired and not self._retirement_saved:
            try:
                self.store.set_setting(SETTING_RETIRED, self.choice.id)
                self._retirement_saved = True
            except sqlite3.Error:
                self.store.db.rollback()  # Quotes stay suspended and the next tick retries the write.

    def has_snapshot_after(self, league: str, since_order: int | None) -> bool:
        return (since_order is not None and self._index_order is not None and self._index_order > since_order
                and any(row["id"] == league and row["fetched_at"] is not None for row in self.available))

    def choose(self, league: object, at: datetime) -> Choice:
        """Player selection or confirmation. Only leagues on the server's list count, even if the league is already in use.
        Without the list there is no way to check whether it exists, so confirming would only remove the flag."""
        name = _clean(league)
        if name is None:
            raise LeagueError(message_text("engine.league.choose"))
        again = name == self.active_id and self.choice.confirmed
        if not again and not self._listed(name):
            raise LeagueError(NOT_LISTED if self.available else NO_LIST)
        choice = Choice(name, BY_PLAYER, at.isoformat())
        rows = ((SETTING, name), (SETTING_BY, BY_PLAYER), (SETTING_AT, choice.chosen_at))
        with self.store.db as db:  # Save first, all or nothing. If the database rejects the write, the current league remains the previous one.
            db.executemany("INSERT INTO settings VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value", rows)
            db.execute("DELETE FROM settings WHERE key = ?", (SETTING_RETIRED,))
        self.choice = choice
        self.retired = self._retirement_saved = False
        return choice

    def _listed(self, league: str | None) -> bool:
        return any(row["id"] == league for row in self.available)

    def list_state(self, asked: bool, failed: bool = False) -> str:
        """Where the league list came from. `asked`: the server has been queried (or cannot be queried)."""
        if self.available:
            return LIST_OK if self.available_at and not failed else LIST_CACHED
        if failed:
            return LIST_UNAVAILABLE
        if self.available_at:
            return LIST_EMPTY
        return LIST_UNAVAILABLE if asked else LIST_WAITING

    def scope(self, value: object) -> object:
        """Request `league` for statistics → database filter. Missing = current league.
        "unknown" = maps with no recorded league. There is no "all" because medians and averages never combine economies."""
        if value == UNKNOWN:
            return None
        return _clean(value) or self.active_id

    def state(self) -> dict:
        """`state.league` (contract with the dashboard and startup check)."""
        choice = self.choice
        names = {row["id"]: row["name"] for row in self.available}
        return {
            "id": choice.id,
            "name": names.get(choice.id, choice.id),
            "confirmed": choice.confirmed,
            "chosen_by": choice.chosen_by,
            "chosen_at": choice.chosen_at,
            "retired": self.retired,
            # False = current league left the server list (it ended). None = no list available to check.
            "listed": (choice.id in names) if self.available else None,
            # The current league has not been confirmed yet and can be confirmed (it is on the server list).
            "can_confirm": self.active_id is not None and not choice.confirmed and self._listed(choice.id),
            "available": self.available,
            "available_at": self.available_at,
        }


def label(league: str | None) -> str:
    return league if league else "Liga não registrada"


def scope_name(scope: object) -> str | None:
    """Database filter → protocol value (`league` in responses). None = no league filter."""
    if scope is ANY_LEAGUE:
        return None
    return UNKNOWN if scope is None else scope
