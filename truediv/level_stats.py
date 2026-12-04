"""Profit by area level (F4): answers "is level 80 more profitable than 79?" across all maps.

Level comes from `Generating level N` in `Client.txt` (for maps, this is the map level.
Waystone tier is level − 64). Runs saved before level was measured go in the
`level: None` group ("level ?") at the end of the list. Runs with "?" profit are excluded from the figures and counted in
`left_out`, as in the other stats (stats.py).
"""

from truediv.noise import p50_interval
from truediv.stats import MIN_OVERALL_RUNS, Sample, _counted, _group_by, _rates, percentile


def by_level(items: list[Sample], pause_hideout: bool) -> list[dict]:
    rows = []
    for (level,), group in _group_by(items, lambda sample: (sample.area_level,)).items():
        counted, rates = _counted(group), _rates(group, pause_hideout)
        profits = [sample.profit for sample in counted]
        enough = len(profits) >= MIN_OVERALL_RUNS
        rows.append({
            "level": level, "runs": len(counted), "maps": len({sample.area for sample in counted}),
            **{f"p{q}": percentile(profits, q) if enough else None for q in (25, 50, 75)},
            **(rates if enough else {**rates, "div_per_hour_map": None, "div_per_hour_real": None}),
            **p50_interval(profits),
        })
    return sorted(rows, key=lambda row: (row["level"] is None, row["level"] or 0))
