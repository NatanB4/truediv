import { isSingular, t } from './i18n/index.js';
// Hourly rate with little map time (item 16 of review v2): a rate extrapolated from
// a few minutes must not look firm. Below 5 min, "—"; from 5 to 10 min, "~".
import { mapRate } from './coverage.js';
import { signedRate, writable } from './format.js';

export const RATE_MIN_SECONDS = 300;
export const RATE_FIRM_SECONDS = 600;
export const tooShort = () => t('common.rates.enoughTimeRate');

// "?" maps excluded from a calculation; empty if none.
export const outText = (count) =>
  count > 0 ? t('common.rates.incompleteProfitExcluded', { count, value2: isSingular(count) ? t('common.map') : t('common.maps') }) : '';

// { text, title, state }: state = none (no rate), provisional (estimated), or firm.
export function provisionalRate(value, seconds) {
  if (value == null || !writable(Number(value)) || !(seconds >= RATE_MIN_SECONDS)) return { text: '—', title: tooShort(), state: 'none' };
  if (seconds < RATE_FIRM_SECONDS) return { text: `~${signedRate(value)}`, title: t('common.rates.provisionalRateLessThanMinMaps'), state: 'provisional' };
  return { text: signedRate(value), title: '', state: 'firm' };
}

// The rate with the included maps' marker (G2): `level` comes from the engine's `rate_level` or the aggregation in coverage.js.
// With any "~" map, it shows "~" (state = approx); insufficient time (none and provisional) takes precedence. `seconds` is the time
// of maps counted, rather than all maps. `leftOut`: how many "?" maps were excluded; if there is no rate, they are the reason.
export function markedRate(value, seconds, level, leftOut = 0) {
  const rate = provisionalRate(value, seconds);
  if (rate.state === 'none' && leftOut > 0) return { ...rate, title: outText(leftOut) };
  if (rate.state !== 'firm' || level !== 'approx') return rate;
  return { text: `~${rate.text}`, title: t('common.rates.estimatedRateLeastOneCountedMap'), state: 'approx' };
}

// Map that still only has an entry cost.
export const ENTRY_ONLY = {
  text: '—',
  get title() {
    return t('common.rates.entryCostLootCapturedReturn');
  },
  state: 'none',
};

// Div/h for a single map as formatted in the table, overlay, and minimal bar. `shown`: number on screen (animation toward the value);
// a "?" map and one awaiting return show "—" and explain why.
export function mapRateText(run, shown) {
  if (!run) return markedRate(null);
  const { value, level, blocked } = mapRate(run);
  if (blocked) return { text: '—', title: blocked, state: 'none' };
  return markedRate(value == null ? null : (shown ?? value), run.seconds, level);
}
