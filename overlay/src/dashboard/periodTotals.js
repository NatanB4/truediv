// Period figures in the Maps view (G1). The `history` list contains only the latest maps; the figures come from the engine
// (truediv/period_totals.py) and count all maps except the one in progress: it changes every second and also comes
// in `state`. Include it here only once, using the newer of the two messages, along with maps that
// started after the engine's response. Old engine (no `totals`): sum the list as before.
import { combineConfidence } from '../confidence.js';
import { inSeal, rateTotals } from '../coverage.js';
import { perTime } from '../format.js';
import { ALL_SESSIONS } from './sessions.js';

export const keyOf = (run) => `${run.started_at}|${run.seed}`;

// Map that cannot be summed (truediv/run_check.py): the engine already excludes it from everything. If a non-finite number still
// arrives (becoming null in transit), exclude the map from the sum: null would add 0 profit and all of its time to Div/h.
const sound = (run) => [run.loot_divine, run.cost_divine, run.profit_divine, run.seconds].every(Number.isFinite);

// `history`: the engine message; `live`: the latest `state`; `stateIsNewer`: `state` arrived after `history`.
// Returns { rows, parts, added }: the list the UI shows, the maps to add to the engine's totals, and how many
// of them the engine had not yet counted.
export function periodRuns({ runs, totals, session }, live, stateIsNewer) {
  // `state` only covers maps in the active session: use it if that session is the one known to the totals and is in the request.
  const follows = stateIsNewer && live.session_info?.id === totals.active && [ALL_SESSIONS, totals.active].includes(session);
  const fromState = new Map();
  for (const run of follows ? [...(live.runs || []), live.current] : []) if (run && sound(run)) fromState.set(keyOf(run), run);
  const listed = new Set(runs.map(keyOf));
  // Number above `known`: started after `history`. Through `known`, already in the sum (or before the period).
  const added = [...fromState.values()].filter((run) => run.number > totals.known && !listed.has(keyOf(run))).sort((a, b) => b.number - a.number);
  const openKey = totals.open ? keyOf(totals.open) : null;
  const open = fromState.get(openKey);
  return {
    // With nothing from `state`, keep the same list: the UI does not recalculate loot every second.
    rows: added.length || open ? [...added, ...runs.map((run) => (keyOf(run) === openKey ? open || run : run))] : runs,
    parts: totals.open ? [...added, open || totals.open] : added,
    added: added.length,
  };
}

// Sum the figures in `parts` on top of `base` (engine totals; null = start from zero).
export function sumPeriod(parts, base = null) {
  const sum = (field, start = 0) => parts.reduce((total, run) => total + run[field], start);
  const seconds = sum('seconds', base?.map_seconds);
  const count = (base?.runs ?? 0) + parts.length;
  // In-map Div/h: only maps included in the rate, using profit and time from the same maps (coverage.js).
  const rates = rateTotals(parts, base ? { profit: base.rate_divine, seconds: base.rate_map_seconds, level: base.rate_level, ...base.coverage } : undefined);
  return {
    loot: sum('profit_divine', base?.loot_divine),
    gross: sum('loot_divine', base?.gross_divine),
    cost: sum('cost_divine', base?.cost_divine),
    seconds,
    count,
    average: count ? seconds / count : 0,
    perHour: perTime(rates.profit, rates.seconds),
    rateSeconds: rates.seconds,
    rateLevel: rates.level, // "approx": the rate is marked "~"
    leftOut: rates.left_out, // "?" maps excluded from the rate
    coverage: rates,
    deaths: sum('deaths', base?.deaths),
  };
}

// With only one map awaiting return and no uncertainty on it, there is no badge yet (null).
export const periodConfidence = (parts, base = null) => combineConfidence(parts.filter(inSeal), base?.confidence ?? null);

const NOISE = 1e-9; // rounding difference between the engine sum and the list sum, rather than a map

// Cumulative profit, from the oldest to the newest map in the list. With maps outside the list, the curve starts from their
// cumulative profit and always ends at `total`, the profit shown alongside.
export function cumulativeProfit(chronological, total, label) {
  const older = total - chronological.reduce((sum, run) => sum + run.profit_divine, 0);
  let sum = Math.abs(older) < NOISE ? 0 : older;
  return chronological.map((run, index) => {
    sum += run.profit_divine;
    return { value: index === chronological.length - 1 ? total : sum, label: label(run) };
  });
}
