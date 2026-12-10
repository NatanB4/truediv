"""Each map's profit level ("firm", "~", or "?") outside the list: in rates, sessions, and statistics.

Uses `confidence.confidence`, the same rule as the map badge in the UI. Here its inputs come from
the stored row (SQLite `run_level` function) or the tracker map. User decisions from 30/11/2026:
- G3: when more than half the loot lacks prices, profit becomes "?" (constant and reason in confidence.py).
- G2: Div/h excludes only "?" maps and reports how many. A "~" map is included and the rate is marked "~".

Nothing is written. An old map's level comes from the data already in the database.
"""

from collections.abc import Callable, Mapping
import json
from typing import TYPE_CHECKING

from truediv.confidence import Level, map_confidence
from truediv.costs import RunCost
from truediv.league_open import SETTING_OPEN_SINCE, made_without_league
from truediv.loot_diff import counted
from truediv.quotes import Inventory, attach, fully_recorded
from truediv.run_check import BROKEN, COLUMNS, READABLE_ARGS, BadText, Connection, decoded, mark_of, neutral, problem
from truediv.stack_review import COUNT_KEY, Unverified

if TYPE_CHECKING:
    from truediv.price_reliability import PriceReliability

RunKey = tuple[str, int]
Cells = Mapping[RunKey, Mapping[str, int | tuple[Unverified, ...]]]  # `QualityStore.counts()`
_PENDING, _DISMISSED = "pending", "dismissed"  # Same states as quality_store.CellStatus.

# Since when there have been maps played without a selected league, as stored. Kept in bytes like the columns because non-UTF-8 text
# cannot reach a Python function.
_OPEN_SINCE = f"(SELECT CAST(value AS BLOB) FROM settings WHERE key = '{SETTING_OPEN_SINCE}')"
# Level for each `runs` row. A map without an end counts as unread because the tracker knows which map is current.
LEVEL = f"run_level({READABLE_ARGS}, {_OPEN_SINCE})"


def level_of(loot: Inventory, excluded: list[str], *, unread: bool, started_at: str, open_since: object, stale: int = 0,
             pending: int = 0, dismissed: int = 0, league: str | None = None, league_confirmed: bool = False,
             cost_unpriced: int = 0, damaged: bool = False, consumption_pending: bool = False,
             reliability: "PriceReliability | None" = None, estimated_counts: bool = False) -> Level:
    """`loot`: all saved loot, including "not a drop" items (`excluded`), which are left out of profit but still show when the map is from
    (`quotes.fully_recorded`). `unread`: unread entry or map left open. `started_at` and `open_since`: from
    `league_open.made_without_league`, the same rule as `QualityMixin._league_open`."""
    doubt = not league_confirmed if league else made_without_league(league, started_at, open_since, fully_recorded(loot))
    reliable = (lambda key: reliability.confirmed(league, key)) if reliability is not None else None
    return Level(map_confidence(counted(loot, excluded), reliable=reliable, missing=int(unread), stale=stale, pending=pending,
                                dismissed=dismissed, league_unconfirmed=doubt, cost_unpriced=cost_unpriced,
                                damaged=damaged, consumption_pending=consumption_pending, estimated_counts=estimated_counts)["level"])


def _stored(row: dict, pending: int, dismissed: int, open_since: object, reliability: "PriceReliability | None") -> Level:
    """`row`: the `run_check.COLUMNS`. A map that cannot be summed has no reliable level either."""
    if problem(row) is not None:
        return Level.UNKNOWN
    fixes = neutral(row)  # Same neutral fields the list uses to read it.
    row |= fixes
    cost = RunCost.from_json(row["cost_json"])
    return level_of(attach(json.loads(row["loot_json"]), row["quotes_json"]), json.loads(row["excluded_json"]),
                    unread=row["missing_segments"] > 0 or row["ended_at"] is None,
                    started_at=row["started_at"], open_since=open_since,
                    stale=len(json.loads(row["stale_entries_json"] or "[]")), pending=pending, dismissed=dismissed,
                    league=row["league"], league_confirmed=bool(row["league_confirmed"]),
                    cost_unpriced=cost.unpriced if cost else 0, damaged=bool(fixes),
                    consumption_pending=bool(row["consumption_pending"]), reliability=reliability,
                    estimated_counts=bool(row["estimated_counts"]))


def _saved(value: object) -> object:
    """Saved date from `SETTING_OPEN_SINCE`. None if it is not readable text."""
    text = decoded(value)
    return None if isinstance(text, BadText) else text


class StoredLevel:
    """SQLite function `run_level`. Each map's level is cached and rebuilt only when its row or one of its cells
    changes, because queries scan all maps. `cells`: cells for each map, the same as for the badge in the list
    (`QualityStore.counts`, wired here on open). `open_since`: since when maps without a league choice exist, as known by
    `LeagueDesk` (wired here on open). Without it, use the stored value."""

    def __init__(self) -> None:
        self.cells: Callable[[], Cells] = dict
        self.open_since: Callable[[], object] = lambda: None
        self.reliability: "PriceReliability | None" = None
        self._seen: dict[tuple, tuple[tuple, str]] = {}

    @property
    def price_revision(self) -> int:
        return self.reliability.revision if self.reliability is not None else 0

    def since(self, saved: object) -> object:
        return self.open_since() or _saved(saved)

    def __call__(self, *given) -> str:
        *columns, saved = given
        key, since = (columns[0], columns[1]), self.since(saved)
        pending, dismissed = _waiting(self.cells(), (decoded(key[0]), key[1]))
        mark = (*mark_of(columns), pending, dismissed, since, self.price_revision)
        found = self._seen.get(key)
        if found is None or found[0] != mark:
            try:
                level = _stored(dict(zip(COLUMNS, map(decoded, columns), strict=True)), pending, dismissed, since, self.reliability)
            except BROKEN:
                level = Level.UNKNOWN
            found = self._seen[key] = (mark, level.value)
        return found[1]


def _waiting(cells: Cells, key: RunKey) -> tuple[int, int]:
    """How many of the map's cells are visible and how many were dismissed."""
    found = cells.get(key, {})
    return found.get(_PENDING, 0) + sum(label.count for label in found.get(COUNT_KEY, ())), found.get(_DISMISSED, 0)


def register(db: Connection) -> None:
    db.level = StoredLevel()
    db.create_function("run_level", len(COLUMNS) + 1, db.level)  # Not deterministic because the cells are not arguments.


def live_level(db: Connection, run) -> Level:
    """Level of a map currently being read, using its cells from the database."""
    since = db.level.since(db.execute(f"SELECT {_OPEN_SINCE}").fetchone()[0])
    return LiveLevels(db.level.cells, lambda: since, db.level.reliability).of(run, unread=run.missing_segments > 0)


class LiveLevels:
    """Level of each map in the tracker, rebuilt only when that map changes (state is published every second)."""

    def __init__(self, cells: Callable[[], Cells] = dict, open_since: Callable[[], object] = lambda: None,
                 reliability: "PriceReliability | None" = None) -> None:
        self.cells, self.open_since = cells, open_since
        self.reliability = reliability
        self.read = True  # False: cell data is not current against the database, so no map counts as firm.
        self._seen: dict[int, tuple[tuple, Level]] = {}  # Map number → (inputs, level).

    def of(self, run, unread: bool) -> Level:
        pending, dismissed = _waiting(self.cells(), (run.started_at.isoformat(), run.seed))
        unpriced = run.cost.unpriced if run.cost else 0
        since = self.open_since()
        mark = (tuple(run.loot.items()), tuple(run.excluded), unread, len(run.stale_baseline_entries), run.league,
                run.league_confirmed, unpriced, pending, dismissed, run.damaged, run.consumption_pending, run.estimated_counts, since,
                self.reliability.revision if self.reliability is not None else 0)
        seen = self._seen.get(run.number)
        if seen is None or seen[0] != mark:
            level = level_of(run.loot, run.excluded, unread=unread, started_at=run.started_at.isoformat(), open_since=since,
                             stale=len(run.stale_baseline_entries), pending=pending, dismissed=dismissed, league=run.league,
                             league_confirmed=run.league_confirmed, cost_unpriced=unpriced, damaged=run.damaged,
                             consumption_pending=run.consumption_pending, reliability=self.reliability,
                             estimated_counts=run.estimated_counts)
            seen = self._seen[run.number] = (mark, level)
        return Level.APPROX if seen[1] is Level.FIRM and not self.read else seen[1]
