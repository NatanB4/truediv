import { t } from './i18n/index.js';
// Single rule for the figures (engine: truediv/coverage.py). Each map has `state` and `confidence.level`:
// - waiting: the current entry has no return read yet (still in the map, or read pending);
// - partial: an entry was missing a complete read ("partial profit");
// - confirmed: all entries were read (zero loot here is a confirmed zero).
// Totals include all maps. Rates (Div/h) exclude only maps with "?" profit (incomplete reads or more
// than half the loot unpriced: the engine decides the level) and maps waiting for return, using profit and time from the same maps.
// A "~" map is included and the rate is marked "~". With no maps, there is no rate.
import { perTime, list } from './format.js';

export const isConfirmed = (run) => run?.state === 'confirmed';

// Is the map included in Div/h? The same calculation as `coverage.Figures.in_rate`.
export const inRate = (run) => isConfirmed(run) && run.confidence?.level !== 'unknown';

// Does the map count toward a group badge (period or session)? The same rule as `coverage.in_seal`: a map awaiting return is still
// unconfirmed, and its uncertainty ("~" or "?") counts because its loot so far is included in the total.
export const inSeal = (run) => run?.state !== 'waiting' || run.confidence?.level !== 'firm';

// A map awaiting its first read: its balance reflects only the entry cost and does not represent a loss.
// Once a return with no drops is read, the map is `confirmed` and shows the result (confirmed zero).
export const costOnly = (run) => run?.state === 'waiting' && !run.loot?.length;

const STATES = ['confirmed', 'partial', 'waiting'];
// Rate marker when another map is included: "approx" ("~") if any map is "~", and null with no maps.
const withLevel = (level, run) => (level === 'approx' || run.confidence?.level === 'approx' ? 'approx' : 'firm');

// Numerator and denominator of in-map Div/h for a list of maps, its marker (`level`), how many maps were included
// (`counted`), how many "?" maps were excluded (`left_out`), and how many are in each state.
// `start`: the engine's calculation for the other maps in the period (same fields).
export function rateTotals(runs, start = {}) {
  const totals = { profit: 0, seconds: 0, confirmed: 0, partial: 0, waiting: 0, counted: 0, left_out: 0, level: null, ...start };
  for (const run of runs || []) {
    if (!STATES.includes(run.state)) continue;
    totals[run.state] += 1;
    if (run.state === 'waiting') continue; // no result yet: neither included nor marked "?"
    if (!inRate(run)) {
      totals.left_out += 1;
      continue;
    }
    totals.counted += 1;
    totals.profit += run.profit_divine;
    totals.seconds += run.seconds;
    totals.level = withLevel(totals.level, run);
  }
  return totals;
}

// How many maps underpin Div/h. Never "confirmed": a read "?" map is also confirmed and is excluded from the calculation.
const using = (n) => (n > 1 ? t('common.coverage.usesCountedMaps', { n }) : n ? t('common.coverage.usesCountedMap') : t('common.coverage.mapsCounted'));

// { short, title } when some maps are excluded from the rates; null when all are included (no warning).
// `coverage`: { counted, left_out, waiting } from the engine (state.session.coverage, receipt) or rateTotals.
export function coverageNote(coverage) {
  if (!coverage) return null;
  const { counted = coverage.confirmed ?? 0, left_out: left = coverage.partial ?? 0, waiting = 0 } = coverage;
  if (!left && !waiting) return null;
  const parts = [];
  if (left) parts.push(t('common.coverage.incompleteProfit', { left }));
  if (waiting) parts.push(t('common.coverage.awaitingReturnCapture', { waiting }));
  return {
    short: t('common.coverage.counted', { counted }),
    title: t('common.coverage.divHExcluded', { value1: using(counted), value2: list(parts) }),
  };
}

// Div/h for a map in the table: a "?" profit map or one awaiting return has no rate and explains why.
export const rateWaiting = () => t('common.coverage.waitingReturnCapture');
export const ratePartial = () => t('common.coverage.partialProfitOneEntryCapturedSo');
export const rateUnknown = () => t('common.coverage.incompleteProfitMapExcludedDivH');
export function rateBlocked(run) {
  if (inRate(run)) return '';
  if (run?.state === 'waiting') return rateWaiting();
  return isConfirmed(run) ? rateUnknown() : ratePartial();
}

// Div/h for one map, shared by the table, overlay, and minimal bar: { value, level, blocked }. A null `value` means no
// rate (`blocked` explains why; empty means no map time); an "approx" `level` marks the rate "~".
export function mapRate(run) {
  const blocked = rateBlocked(run);
  if (blocked) return { value: null, level: null, blocked };
  return { value: perTime(run.profit_divine, run.seconds), level: withLevel(null, run), blocked };
}
