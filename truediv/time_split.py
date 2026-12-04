"""Where time goes (F10): maps, Hideout, loading, deaths, and other time by period.

Basis: same runs as statistics (closed, read, excluding "?" profit). The run window lasts
from map load to the next map load. Within it:

- Maps and Hideout: times the tracker already measures.
- Loading: sum of loading screens from `Client.txt` (`Duration = N seconds`).
- Deaths: the portion of loading immediately after dying on a map. Idle time on the
  death screen does not appear in the log, so this is a lower bound, as the UI explains.
- Other: remaining time (town, other areas, log rounding).

Runs saved before loading was measured are excluded from the breakdown
(`runs_measured` < `runs`) to keep them from appearing as "zero loading".

`gain`: how much Div/h with Hideout would increase without that time, with the
same profit ("loading costs 0.8 div/h"). Only for positive profit.

`rate_level` flags Div/h and each `gain` ("approx" = "~" if any measured map is "~"). `closed` counts
closed maps in the period and `left_out` counts excluded "?" maps. A period with only "?" maps has
`runs` 0 and still has maps.
"""

from truediv.confidence import Level
from truediv.coverage import per_hour, rate_level, window_seconds
from truediv.run_check import aware

PARTS = ("map", "hideout", "loading", "deaths", "other")


def _profit(record: dict) -> float:
    loot = sum(qty * unit for qty, unit in record["loot"].values())
    return loot - (record["cost"].total if record["cost"] else 0.0)


def time_split(everything: list[dict], pause_hideout: bool) -> dict:
    """`everything`: all runs in the period, with profit level in `level` (`RunStore.stats_records`)."""
    records = [record for record in everything if record.get("level") is not Level.UNKNOWN]
    measured = [record for record in records if record.get("loading_seconds") is not None]
    seconds = dict.fromkeys(PARTS, 0.0)
    profit = deaths = 0.0
    for record in measured:
        total = window_seconds(aware(record["started_at"]), aware(record["ended_at"]), record["map_seconds"])
        hideout = record.get("hideout_seconds") or 0.0
        loading = record["loading_seconds"] or 0.0
        died = min(loading, record.get("death_seconds") or 0.0)
        seconds["map"] += record["map_seconds"]
        seconds["hideout"] += hideout
        seconds["loading"] += loading - died
        seconds["deaths"] += died
        seconds["other"] += max(0.0, total - record["map_seconds"] - hideout - loading)
        profit += _profit(record)
        deaths += record.get("deaths") or 0
    total = sum(seconds.values())
    # Same denominator as Div/h with Hideout. When pause is enabled, Hideout already does not count.
    base = total - (seconds["hideout"] if pause_hideout else 0.0)
    rate = per_hour(profit, base)
    gain = {}
    for part in ("loading", "deaths", "hideout"):
        if part == "hideout" and pause_hideout:
            gain[part] = None
            continue
        without = per_hour(profit, base - seconds[part])  # The rate without that part of the time.
        useful = rate is not None and without is not None and profit > 0 and seconds[part] > 0
        gain[part] = without - rate if useful else None
    return {"runs": len(records), "runs_measured": len(measured), "seconds": seconds, "total": total,
            "deaths": int(deaths), "profit": profit, "div_per_hour": rate, "gain": gain,
            "rate_level": rate_level(record.get("level", Level.FIRM) for record in measured),
            "left_out": len(everything) - len(records),
            "closed": sum(1 for record in everything if record["ended_at"])}
