"""Map profit versus its median, for the overlay reveal (F5).

Reference: median profit of your closed, read runs, excluding "?" profit, on the same map
(area), in the same league, and with the same strategy, excluding jackpots (same rules as
`stats.jackpots`). If the run has a level and the sample at that level is large enough,
compare at that level only. Otherwise, compare with the map at any level.

Requires at least `MIN_RUNS` maps in the sample. Below that, the median is
noise and the reveal omits the line. If the map just read has "?" profit, omit it as well because
incomplete profit cannot be compared with the median. `confidence` is the map's level and `median_confidence` is the
median's level ("approx" if any of its maps is "~").
"""

import json
from statistics import median

from truediv.costs import RunCost
from truediv.confidence import Level
from truediv.coverage import COUNTED_SQL, rate_level
from truediv.payloads import display_area
from truediv.run_check import LEAGUE, START_INSTANT
from truediv.run_level import LEVEL, live_level
from truediv.runs import Run, counted
from truediv.stats import Sample, jackpots, samples
from truediv.store import RunStore

MIN_RUNS = 5
RECENT_RUNS = 60  # Use the most recent runs, so the median can follow the player's improvement.
MULTIPLE_FROM = 1.5  # At or above this point, text becomes "2.1× your median".
EVEN_SHARE = 0.05  # A difference up to 5% of the median (or 0.01 div) counts as "at your median".
EVEN_FLOOR = 0.01
DISPLAY_ZERO = 5e-7  # At or below this point, signed() in the overlay shows zero even with six decimal places.


def _records(store: RunStore, run: Run) -> list[dict]:
    cost = run.cost
    profile_id = cost.profile_id if cost else None
    names = ("started_at", "seed", "ended_at", "map_seconds", "hideout_seconds", "loot_json", "excluded_json", "cost_json",
             "area_level")
    rows = store.db.execute(
        f"""SELECT {', '.join(names)}, {LEVEL}
           FROM runs
           WHERE area = ? AND {COUNTED_SQL}
             AND (started_at, seed) != (?, ?)
             AND ((? IS NULL AND json_extract(CASE WHEN json_valid(cost_json) THEN cost_json END, '$.profile_id') IS NULL)
                  OR json_extract(CASE WHEN json_valid(cost_json) THEN cost_json END, '$.profile_id') = ?)
             AND {LEAGUE} IS ?
           ORDER BY {START_INSTANT} DESC, started_at DESC, seed DESC LIMIT ?""",
        (run.area, run.started_at.isoformat(), run.seed, profile_id, profile_id, run.league, RECENT_RUNS),
    ).fetchall()
    return [{
        "started_at": started, "ended_at": ended, "area": run.area, "map_seconds": seconds,
        "hideout_seconds": hideout, "loot": counted(json.loads(loot), json.loads(excluded)),
        "cost": RunCost.from_json(cost_json), "area_level": area_level, "level": Level(level),
    } for started, _, ended, seconds, hideout, loot, excluded, cost_json, area_level, level in store.db.check.rows(
        (*names, "level"), rows)]


def _base_samples(records: list[dict]) -> list[Sample]:
    group = samples(records, [])
    marked = jackpots(group)
    return [sample for sample in group if sample.started_at not in marked]


def compare(profit: float, reference: float) -> dict:
    """Text type: "multiple" (2.1×), "above", "below", or "even" (at the median)."""
    delta = profit - reference
    ratio = profit / reference if reference > DISPLAY_ZERO and profit > 0 else None
    if ratio is not None and ratio >= MULTIPLE_FROM:
        kind = "multiple"
    elif abs(delta) <= max(EVEN_FLOOR, EVEN_SHARE * abs(reference)):
        kind = "even"
    else:
        kind = "above" if delta > 0 else "below"
    return {"kind": kind, "ratio": ratio, "delta": delta}


def median_comparison(store: RunStore, run: Run) -> dict | None:
    """Reveal's `median` field. None with insufficient samples or "?" map profit."""
    own = live_level(store.db, run)
    if own is Level.UNKNOWN:
        return None
    records = _records(store, run)
    used = (_base_samples([record for record in records if record["area_level"] == run.area_level])
            if run.area_level is not None else [])
    level = run.area_level if len(used) >= MIN_RUNS else None
    if level is None:
        used = _base_samples(records)
    if len(used) < MIN_RUNS:
        return None
    reference = median(sample.profit for sample in used)
    return {"median": reference, "runs": len(used), "confidence": own.value,
            "median_confidence": rate_level(sample.level for sample in used), "profit": run.profit_divine, "area_name": display_area(run.area),
            "level": level, **compare(run.profit_divine, reference)}
