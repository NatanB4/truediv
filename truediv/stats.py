"""Map and strategy statistics (Sprint 5), delivered in the dashboard's `stats` field.

Basis: closed, read runs from SQLite, excluding "?" profit (G2 and G3, truediv/coverage.py and confidence.py).
Percentiles, medians, and rates use the same maps. Count "?" maps in `left_out`, and set `rate_level` to mark
profit and rates as estimated ("approx") if any map in the row is "~". A group containing only "?"
stays on the list with `runs` 0 and no numbers. Run profit = loot − cost frozen on entry.

Period: compute everything for each period in the dashboard selector
(`PERIODS`: session, today, 7 days, 30 days, all) and put it in `stats.periods[id]`.
Select by run start time. Boundaries for today/7 days/30 days match the
`history` command (`period_starts`). Use the current tracker session: runs that
started from its first map onward.

Group = map (area) × strategy (cost profile). Per group: p25, p50, and p75
of profit (linear interpolation between sorted positions, as in
`numpy.percentile`), Div/h in maps (profit ÷ time in map), and Div/h with Hideout
(profit ÷ run duration, from start until the next map or session end).

Jackpot (outlier). Calculated using only runs in the period. Only groups with
at least 5 runs in the period flag jackpots. A run is a
jackpot if it meets at least one rule:
1. Profit > p75 + 3 × group IQR (IQR = p75 − p25).
2. A single item is worth ≥ 50% of the run's loot and ≥ 10× the group's gross loot
   median (use loot median instead of profit median because it compares item value with
   item value and does not vanish when cost cancels typical profit). Without a positive
   median, rule 2 does not apply.
"Without jackpots" (`base_p50`) is the same statistic computed without jackpots.

Strategies are cost profiles. Jackpot status follows the map group. A run is a
strategy jackpot if it was a jackpot for its map.

The current session (`session_stats`) follows the single rule in `truediv/coverage.py`: rates
only exclude "?" maps (profit and time come from the same maps), and session time is the sum
of map windows, excluding time the engine was closed.

Hideout pause (`pause_hideout` SQLite setting, off by default):
when enabled, subtract idle Hideout time from session time and Div/h with Hideout.
Div/h in maps stays the same. Runs saved before the `hideout_seconds` column have
0 s of Hideout time and are unaffected by pausing.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import median
from typing import Callable

from truediv.messages import MessageText, message_text
from truediv import coverage
from truediv.confidence import Level
from truediv.coverage import per_hour
from truediv.payloads import display_area
from truediv.run_check import aware
from truediv.runs import RunTracker
from truediv.store import ANY_LEAGUE, RunStore

PAUSE_SETTING = "pause_hideout"
MIN_JACKPOT_RUNS = 5
MIN_OVERALL_RUNS = 5  # Same minimum sample as the groups. Below it, the overall range is null.
IQR_FACTOR = 3.0
ITEM_LOOT_SHARE = 0.5
ITEM_MEDIAN_FACTOR = 10.0
PERIODS = ("session", "today", "week", "month", "all")  # Dashboard selector IDs (RANGES).


def period_starts(now: datetime) -> dict[str, datetime]:
    """Start times for today, 7 days, and 30 days. Single source for `history` and statistics."""
    return {
        "today": now.replace(hour=0, minute=0, second=0, microsecond=0),
        "week": now - timedelta(days=7),
        "month": now - timedelta(days=30),
    }


def percentile(values: list[float], q: float) -> float | None:
    """Percentile `q` (0–100) with linear interpolation. None without values."""
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * q / 100
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


@dataclass(frozen=True)
class Sample:
    started_at: str
    area: str
    profile_id: int | None
    profile_name: str | None
    loot: float
    top_item: float
    cost: float
    map_seconds: float
    total_seconds: float
    hideout_seconds: float
    area_level: int | None = None  # Map level (None in older runs).
    level: Level = Level.FIRM  # Profit level ("firm", "~", or "?", run_level.py).
    cost_unpriced: bool = False

    @property
    def counts(self) -> bool:
        """Counts in the figures. A "?" run is counted only in `left_out`."""
        return self.level is not Level.UNKNOWN

    @property
    def profit(self) -> float:
        return self.loot - self.cost

    def real_seconds(self, pause_hideout: bool) -> float:
        return max(0.0, self.total_seconds - (self.hideout_seconds if pause_hideout else 0.0))


def _profile(cost, profiles: list[dict]) -> tuple[int | None, str | None]:
    """Run profile by ID. Older runs without an ID use the name if it is unique."""
    if cost is None:
        return None, None
    names = {profile["id"]: profile["name"] for profile in profiles}
    if cost.profile_id is not None:
        return cost.profile_id, names.get(cost.profile_id, cost.profile)
    if cost.source == "profile" and cost.profile:
        same = [pid for pid, name in names.items() if name == cost.profile]
        if len(same) == 1:
            return same[0], cost.profile
    return None, None


def samples(records: list[dict], profiles: list[dict]) -> list[Sample]:
    result = []
    for record in records:
        values = [qty * unit for qty, unit in record["loot"].values()]
        ended = aware(record["ended_at"]) if record["ended_at"] else None  # Without an end time, this is a "?" run.
        window = coverage.window_seconds(aware(record["started_at"]), ended, record["map_seconds"])
        cost = record["cost"]
        profile_id, profile_name = _profile(cost, profiles)
        result.append(Sample(
            record["started_at"], record["area"], profile_id, profile_name, sum(values),
            max(values, default=0.0), cost.total if cost else 0.0,
            record["map_seconds"], window, record.get("hideout_seconds") or 0.0,
            record.get("area_level"), record.get("level", Level.FIRM), cost_unpriced=bool(cost and cost.unpriced),
        ))
    return result


def jackpots(group: list[Sample]) -> set[str]:
    """`started_at` of jackpot runs in the group (rules in the module docstring)."""
    if len(group) < MIN_JACKPOT_RUNS:
        return set()
    profits = [sample.profit for sample in group]
    p25, p75 = percentile(profits, 25), percentile(profits, 75)
    fence = p75 + IQR_FACTOR * (p75 - p25)
    loot_median = median(sample.loot for sample in group)
    flagged = set()
    for sample in group:
        by_profit = sample.profit > fence
        by_item = (loot_median > 0 and sample.loot > 0 and sample.top_item >= ITEM_LOOT_SHARE * sample.loot
                   and sample.top_item >= ITEM_MEDIAN_FACTOR * loot_median)
        if by_profit or by_item:
            flagged.add(sample.started_at)
    return flagged


def _counted(group: list[Sample]) -> list[Sample]:
    return [sample for sample in group if sample.counts]


def _rates(group: list[Sample], pause_hideout: bool) -> dict:
    """Group rates, time used as each denominator (the UI shows "—" in the first few minutes), their flags, and
    how many "?" maps were excluded."""
    counted = _counted(group)
    profit = sum(sample.profit for sample in counted)
    map_seconds = sum(sample.map_seconds for sample in counted)
    real_seconds = sum(sample.real_seconds(pause_hideout) for sample in counted)
    return {
        "div_per_hour_map": per_hour(profit, map_seconds),
        "div_per_hour_real": per_hour(profit, real_seconds),
        "map_seconds": map_seconds,
        "real_seconds": real_seconds,
        "rate_level": coverage.rate_level(sample.level for sample in counted),
        "left_out": len(group) - len(counted),
    }


def _group_by(items: list[Sample], key: Callable[[Sample], tuple]) -> dict[tuple, list[Sample]]:
    groups: dict[tuple, list[Sample]] = {}
    for sample in items:
        groups.setdefault(key(sample), []).append(sample)
    return groups


def overall(items: list[Sample]) -> dict:
    """Profit range of all maps in the period ("Typical profit per map" card)."""
    counted = _counted(items)
    profits = [sample.profit for sample in counted]
    enough = len(profits) >= MIN_OVERALL_RUNS
    return {"runs": len(profits), "left_out": len(items) - len(profits),
            "rate_level": coverage.rate_level(sample.level for sample in counted),
            **{f"p{q}": percentile(profits, q) if enough else None for q in (25, 50, 75)}}


def group_stats(records: list[dict], profiles: list[dict], pause_hideout: bool) -> dict:
    """Contract fields `by_map`, `strategies`, and `overall`. `records`: all runs, with profit level in `level`
    (`RunStore.stats_records`). Without a level, count the run."""
    items = samples(records, profiles)
    by_map, flagged = [], set()
    for (area, level, profile_id), group in _group_by(items, lambda s: (s.area, s.area_level, s.profile_id)).items():
        counted = _counted(group)
        marked = jackpots(counted)
        flagged |= marked
        profits = [sample.profit for sample in counted]
        base = [sample.profit for sample in counted if sample.started_at not in marked]
        by_map.append({
            "area": area, "area_name": display_area(area), "area_level": level, "profile_id": profile_id,
            "profile_name": group[-1].profile_name, "runs": len(counted),
            "p25": percentile(profits, 25), "p50": percentile(profits, 50), "p75": percentile(profits, 75),
            "base_p50": percentile(base, 50), "jackpots": len(marked), **noise.p50_interval(profits),
            "jackpot_runs": sorted(marked), **_rates(group, pause_hideout),
        })
    strategies = []
    for (profile_id,), group in _group_by(items, lambda s: (s.profile_id,)).items():
        counted = _counted(group)
        hits = sum(1 for sample in counted if sample.started_at in flagged)
        strategies.append({
            "profile_id": profile_id, "profile_name": group[-1].profile_name,
            "runs": len(counted), "p50": percentile([s.profit for s in counted], 50),
            **noise.p50_interval([s.profit for s in counted]),
            "base_p50": percentile([s.profit for s in counted if s.started_at not in flagged], 50),
            **_rates(group, pause_hideout), "jackpot_rate": hits / len(counted) if counted else None,
            "avg_cost": sum(sample.cost for sample in counted) / len(counted) if counted else None,
            "avg_cost_level": coverage.rate_level(Level.APPROX if sample.cost_unpriced else Level.FIRM for sample in counted),
        })
    by_map.sort(key=lambda row: (row["area_name"], row["area_level"] or 0, row["profile_name"] or ""))
    strategies.sort(key=lambda row: (-row["runs"], row["profile_name"] or ""))
    # F4, F9, and F10 (separate modules): by level, "is it still noise?", and where time goes.
    # The same interval test decides all three verdicts (strategy, map, and level).
    levels = level_stats.by_level(items, pause_hideout)
    return {"by_map": by_map, "strategies": strategies, "overall": overall(items),
            "by_level": levels, "noise": noise.verdict(strategies), "map_noise": noise.map_verdict(by_map),
            "level_noise": noise.level_verdict(levels),
            "time": time_split.time_split(records, pause_hideout)}


from truediv import level_stats, noise, time_split  # noqa: E402 - These modules use Sample and percentile from this module.


def period_stats(records: list[dict], profiles: list[dict], pause_hideout: bool,
                 now: datetime, session_started: datetime | None) -> dict:
    """`by_map` and `strategies` for each period. A period's jackpot uses only its own runs."""
    starts: dict[str, datetime | None] = {**period_starts(now), "session": session_started}
    dated = [(aware(record["started_at"]), record) for record in records]
    result = {}
    for period in PERIODS:
        since = starts.get(period)
        if period == "all":
            chosen = records
        elif since is None:  # The session has no maps yet.
            chosen = []
        else:
            chosen = [record for started, record in dated if started >= since]
        result[period] = group_stats(chosen, profiles, pause_hideout)
    return result


def session_stats(tracker: RunTracker, now: datetime, pause_hideout: bool) -> dict:
    """Time and rates for the current session. Pausing only subtracts Hideout time from the total."""
    totals = coverage.totals(coverage.tracker_figures(tracker, now), pause_hideout)
    return {
        "seconds": totals["real_seconds"],
        "seconds_map": totals["map_seconds"],
        "div_per_hour_map": totals["rate_map"],
        "div_per_hour_real": totals["rate_real"],
        # What supports the rates: the flag, time from the same maps (with pause), and counts included and excluded.
        "rate_level": totals["rate_level"],
        "rate_map_seconds": totals["rate_map_seconds"],
        "rate_real_seconds": totals["rate_real_seconds"],
        "coverage": totals["coverage"],
    }


class StatsDesk:
    """Stores settings and recalculates periods only when a run closes, something changes, or the hour turns over.

    Hourly cache turnover makes "today" switch at midnight and moves the 7-day and
    30-day windows with at most 1 h of delay. Periods are for one player session
    (or all sessions with `session_id` None). The "session" period exists only
    for the active session (runs from the current tracker).
    """

    def __init__(self, store: RunStore) -> None:
        self.store = store
        self._cache: dict[tuple, tuple[tuple, dict]] = {}  # (session, league) → (key, periods)
        self._leagues: dict[int | None, tuple[tuple, list[dict]]] = {}

    @property
    def pause_hideout(self) -> bool:
        return self.store.setting(PAUSE_SETTING) == "1"

    def set_pause_hideout(self, on: object) -> MessageText:
        if not isinstance(on, bool):
            raise ValueError(message_text("engine.stats.pause_invalid"))
        self.store.set_setting(PAUSE_SETTING, "1" if on else "0")
        self.invalidate()
        return message_text("engine.stats.hideout_paused") if on else message_text("engine.stats.hideout_counted")

    def invalidate(self) -> None:
        self._cache.clear()
        self._leagues.clear()

    def periods(self, session_id: int | None, tracker: RunTracker, now: datetime, active: bool,
                pause: bool | None = None, league: object = ANY_LEAGUE) -> dict:
        """`league`: only maps from the given league (`store.league_filter`). Medians and comparisons never
        combine leagues because each has its own economy."""
        pause = self.pause_hideout if pause is None else pause
        closed = sum(1 for run in tracker.runs if run.ended_at is not None)
        started = tracker.session_started if active else None
        key = (id(tracker), closed, pause, started, now.strftime("%Y-%m-%d %H"), self.store.db.level.price_revision)
        cached = self._cache.get((session_id, league))
        current = tracker.current
        if cached is None or cached[0] != key:
            live = (current.started_at.isoformat(), current.seed) if current is not None else None
            records = self.store.stats_records(session_id, league, live)
            groups = period_stats(records, self.store.profiles(), pause, now, started)
            cached = self._cache[(session_id, league)] = (key, groups)
        groups = cached[1]
        if (current is None or (session_id is not None and not active)
                or (league is not ANY_LEAGUE and league != current.league)):
            return groups
        # The open map can change without invalidating the closed-map statistics.
        starts = {**period_starts(now), "session": started}
        return {
            period: (group | {"open_maps": 1}
                     if period == "all" or (starts[period] is not None and current.started_at >= starts[period])
                     else group)
            for period, group in groups.items()
        }

    def leagues(self, session_id: int | None, tracker: RunTracker) -> list[dict]:
        """Leagues with closed maps in the session (or across all sessions), so the dashboard can offer statistics for each.
        `league` None means maps without a recorded league. `runs` counts included maps and `left_out` counts "?" profit maps.
        A league containing only "?" maps remains listed with `runs` 0."""
        key = (id(tracker), sum(1 for run in tracker.runs if run.ended_at is not None))
        cached = self._leagues.get(session_id)
        if cached is None or cached[0] != key:
            rows = [{"league": league, "runs": runs, "left_out": left_out}
                    for league, runs, left_out in self.store.league_counts(session_id)]
            cached = self._leagues[session_id] = (key, rows)
        return cached[1]

    def payload(self, tracker: RunTracker, now: datetime, session_id: int | None = None,
                league: object = ANY_LEAGUE) -> dict:
        pause = self.pause_hideout
        return {"pause_hideout": pause, "session": session_stats(tracker, now, pause),
                "periods": self.periods(session_id, tracker, now, True, pause, league)}
