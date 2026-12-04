"""'Is it still noise?' in strategy comparisons (F9).

Profit per map has a long tail (jackpots). With few maps, the "winning" strategy
often just got lucky. Compute a bootstrap 95% confidence interval for the
median (p50) profit of each strategy and give a verdict between the first
two in the comparison:

- "real": intervals do not overlap.
- "noise": intervals overlap. The estimate of how many maps are still needed assumes each
  interval shrinks with the square root of the number of maps (width ∝ 1/√n) and that
  the medians do not move. It is an estimate, and the UI says so.

The bootstrap uses a fixed seed (results stay the same across launches) and at most
`RESAMPLES` resamples. It runs inside the stats cache (`StatsDesk`).
"""

from math import ceil

import numpy as np

RESAMPLES = 1000
SEED = 20261126
MIN_RUNS = 5  # Same minimum sample as the other stats.
CONFIDENCE = 95
MAX_ESTIMATE = 500  # Above this: "more than 500 maps".


def p50_interval(profits: list[float], seed: int = SEED) -> dict:
    """`p50_low` and `p50_high` (95% CI for the median). None below `MIN_RUNS`."""
    if len(profits) < MIN_RUNS:
        return {"p50_low": None, "p50_high": None}
    values = np.asarray(profits, dtype=float)
    picks = np.random.default_rng(seed).integers(0, len(values), size=(RESAMPLES, len(values)))
    medians = np.median(values[picks], axis=1)
    tail = (100 - CONFIDENCE) / 2
    low, high = np.percentile(medians, [tail, 100 - tail])
    return {"p50_low": float(low), "p50_high": float(high)}


def _decision(row: dict) -> float | None:
    value = row.get("div_per_hour_real")
    return value if value is not None else row.get("div_per_hour_map")


def _ready(row: dict) -> bool:
    return (row.get("runs") or 0) >= MIN_RUNS and _decision(row) is not None and row.get("p50_low") is not None


def maps_needed(first: dict, second: dict) -> int | None:
    """Additional maps (across both strategies) until intervals separate. None if medians tie."""
    gap = abs(first["p50"] - second["p50"])
    spread = (first["p50_high"] - first["p50_low"] + second["p50_high"] - second["p50_low"]) / 2
    if gap <= 1e-9:
        return None
    factor = (spread / gap) ** 2
    return sum(max(0, ceil(row["runs"] * factor) - row["runs"]) for row in (first, second))


def _compare(rows: list[dict], eligible=lambda row: True) -> tuple[dict, dict, dict] | None:
    """The top two rows by the decision metric, and the interval test between them."""
    ranked = sorted((row for row in rows if _ready(row) and eligible(row)), key=lambda row: -_decision(row))
    if len(ranked) < 2:
        return None
    first, second = ranked[:2]
    separated = first["p50_low"] > second["p50_high"] or second["p50_low"] > first["p50_high"]
    needed = None if separated else maps_needed(first, second)
    return first, second, {
        "status": "real" if separated else "noise",
        "maps_needed": None if needed is None else min(needed, MAX_ESTIMATE),
        "over_limit": needed is not None and needed > MAX_ESTIMATE,
    }


def verdict(strategies: list[dict]) -> dict | None:
    """Verdict between the top two strategies by the decision metric (Div/h with Hideout)."""
    found = _compare(strategies)
    if found is None:
        return None
    first, second, result = found
    return {"first": first["profile_id"], "second": second["profile_id"],
            "first_name": first["profile_name"], "second_name": second["profile_name"], **result}


def map_verdict(by_map: list[dict]) -> dict | None:
    """Same test for the "Best map" (map × level × strategy rows)."""
    found = _compare(by_map)
    if found is None:
        return None
    first, second, result = found
    key = lambda row: {"area": row["area"], "area_level": row["area_level"], "profile_id": row["profile_id"]}  # noqa: E731
    return {"first": key(first), "second": key(second), **result}


def level_verdict(by_level: list[dict]) -> dict | None:
    """Same test for the best level (known levels only)."""
    found = _compare(by_level, lambda row: row["level"] is not None)
    if found is None:
        return None
    first, second, result = found
    return {"first": first["level"], "second": second["level"], **result}
