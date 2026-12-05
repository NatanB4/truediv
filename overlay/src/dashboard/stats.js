import { isSingular, t } from '../i18n/index.js';
// Sprint 5 stats display rules (the engine computes them, in the `stats` field).
import { signed, signedRate, writable } from '../format.js';
import { RATE_MIN_SECONDS, markedRate, outText } from '../rates.js';

// Below this, the engine sends null fields: the range and comparison do not mean anything yet.
export const MIN_RUNS = 5;
// A winning strategy with fewer maps gets the "small sample" warning.
export const SMALL_SAMPLE = 10;
export const jackpotTitle = () => t('dashboard.stats.jackpotExceptionalMap');
export const pauseTitle = () => t('dashboard.stats.hideoutPauseEnabledTimeHideoutDoes');
export const noStrategy = () => t('dashboard.stats.strategy');

// Single glossary (dashboard, overlay, and settings use the same terms).
export const glossary = () => [
  ['~', t('dashboard.stats.estimatedSomeValueUncertainExcludedDiv')],
  [t('common.median'), t('dashboard.stats.profitMiddleMapHalfMapsEarned')],
  [t('dashboard.stats.typicalRange'), t('dashboard.stats.whereMiddleHalfMapsFall')],
  ['Jackpot', t('dashboard.stats.exceptionalMapFarAboveNormal')],
  [t('dashboard.stats.withoutJackpots'), t('dashboard.stats.medianProfitExcludingJackpotsWhatStrategy')],
  [t('dashboard.kpiCards.divHMaps'), t('dashboard.stats.profitPerHourCountingTimeInside')],
  [t('dashboard.kpiCards.divHHideout'), t('dashboard.stats.profitPerHourIncludingTimeHideout')],
];

export const enough = (group) => (group?.runs || 0) >= MIN_RUNS;
export const strategyName = (row) => (row?.profile_id === null ? noStrategy() : row?.profile_name || noStrategy());

export function missingText(runs) {
  const done = runs || 0;
  const left = Math.max(0, MIN_RUNS - done);
  return isSingular(left) ? t('dashboard.stats.missingOneMap', { done, MIN_RUNS }) : t('dashboard.stats.missingMaps', { left, done, MIN_RUNS });
}
// "?" maps the engine excluded from the row's calculations (`left_out`); empty if none. Without saying this, "5 more needed" when
// maps were already played would look as if maps had been lost.
export const leftOutShort = (row) => (row?.left_out > 0 ? t('dashboard.stats.excludedCount', { left_out: row.left_out }) : '');
export const leftOutText = (row) => outText(row?.left_out);

// Percentiles and Div/h use the same set of maps. The profit marker is independent of the duration underlying the rate.
export const markEstimate = (text, level) => (level === 'approx' ? `~${text}` : text);
export const profitText = (row, key) => (writable(row?.[key]) ? markEstimate(signed(row[key]), row.rate_level) : '—');
export const profitTitle = (row, key) =>
  row?.rate_level === 'approx' && writable(row[key]) ? t('dashboard.stats.estimatedProfitLeastOneCountedMap') : undefined;

// Decision metric: Div/h with Hideout, or in-map Div/h if unavailable.
const MIN_SPAN = 1e-5;
const REAL = 'div_per_hour_real';
const SECONDS = { [REAL]: 'real_seconds', div_per_hour_map: 'map_seconds' };
// A row's Div/h as displayed ({ text, title, state }): "—" with less than 5 min counted and "~" up to 10 min or with
// an estimated map, as on the cards. If the engine does not send the row time, use the rate as received.
export function rowRate(row, key) {
  const rate = markedRate(row?.[key], row?.[SECONDS[key]] ?? Infinity, row?.rate_level, row?.left_out);
  return row?.[key] == null && !(row?.[SECONDS[key]] < RATE_MIN_SECONDS) ? { ...rate, title: '' } : rate;
}
// Only the displayed rate informs decisions: ordering, bars, winner, and verdict never use a rate hidden by the table.
const usable = (row, key) => (writable(row?.[key]) && rowRate(row, key).state !== 'none' ? row[key] : null);
export const decision = (row) => usable(row, REAL) ?? usable(row, 'div_per_hour_map');
const decisionKey = (row) => (usable(row, REAL) == null && usable(row, 'div_per_hour_map') != null ? 'div_per_hour_map' : REAL);
export const decisionRate = (row) => rowRate(row, decisionKey(row));
// A row with a sample whose rate exists in the engine but is hidden for insufficient time.
const tooShort = (row) => enough(row) && decision(row) == null && Object.keys(SECONDS).some((key) => writable(row[key]));
export const someTooShort = (rows) => Boolean(rows?.some(tooShort));
// The engine's test ("real difference" or "still noise") compares the top two by its rate. If either is hidden,
// it refers to another pair and is inapplicable. `rows`: rows in the same group; `id`: what the engine sends in `first` and `second`.
const ident = (x) => (x && typeof x === 'object' ? JSON.stringify([x.area, x.area_level ?? null, x.profile_id ?? null]) : String(x ?? null));
function pairNoise(noise, rows, id) {
  const hidden = (rows || []).filter(tooShort).map((row) => ident(id(row)));
  return noise && !hidden.includes(ident(noise.first)) && !hidden.includes(ident(noise.second)) ? noise : null;
}
export const strategyNoise = (stats) => pairNoise(stats?.noise, stats?.strategies, (row) => row.profile_id);
export const mapNoise = (stats) => pairNoise(stats?.map_noise, stats?.by_map, (row) => row);
export const levelNoise = (stats) => pairNoise(stats?.level_noise, stats?.by_level, (row) => row.level);
// A rate displayed as 0.00 (rounding residue) counts as zero in comparisons: dividing by it could yield "9009009009009008000% higher".
const RATE_FLOOR = 0.005;
export function leadPercent(first, second) {
  if (!(first >= RATE_FLOOR) || !(second >= RATE_FLOOR)) return null;
  const percent = Math.round((first / second - 1) * 100);
  return writable(percent) ? percent : null;
}
// Scale width for bars and ranges: a rounding residue does not become the entire scale.
export const spanOf = (lo, hi) => (hi - lo >= MIN_SPAN ? hi - lo : 1);

// Jackpot run times in ms: history compares the instant, rather than the ISO text.
export function jackpotMoments(stats) {
  const moments = new Set();
  for (const group of stats?.by_map || []) {
    for (const iso of group.jackpot_runs || []) {
      const time = new Date(iso).getTime();
      if (!Number.isNaN(time)) moments.add(time);
    }
  }
  return moments;
}

export const isJackpot = (moments, run) => moments.has(new Date(run.started_at).getTime());

const byDecision = (a, b) => {
  const [x, y] = [enough(a) ? decision(a) : null, enough(b) ? decision(b) : null];
  if (x == null && y == null) return (b.runs || 0) - (a.runs || 0);
  if (x == null) return 1;
  if (y == null) return -1;
  return y - x;
};

// Group by map (and level) and sort by yield: groups by highest Div/h, rows by Div/h,
// with rows lacking a sample at the end of the group.
export function groupByMap(rows) {
  const groups = new Map();
  for (const row of rows || []) {
    // Map × level: the same map at different levels forms separate groups.
    const key = `${row.area || row.area_name || '?'}|${row.area_level ?? ''}`;
    if (!groups.has(key)) groups.set(key, { area: key, name: row.area_name || row.area || t('common.mapTitle'), level: row.area_level ?? null, rows: [] });
    groups.get(key).rows.push(row);
  }
  const list = [...groups.values()];
  for (const group of list) group.rows.sort(byDecision);
  return list.sort((a, b) => byDecision(a.rows[0], b.rows[0]));
}

export const rankStrategies = (rows) => [...(rows || [])].sort(byDecision);

// The three verdicts at the top of the view.
// "still noise (~14 more maps needed)": same text on the card, the panel, and "By level".
export function noiseText(noise) {
  if (noise?.maps_needed == null) return t('dashboard.stats.stillInconclusiveTiedMedians');
  if (noise.over_limit) return t('dashboard.stats.stillInconclusiveMoreThanMapsNeeded');
  return t('dashboard.stats.stillInconclusiveNeeded', {
    maps_needed: noise.maps_needed,
    value2: isSingular(noise.maps_needed) ? t('common.map') : t('common.maps'),
  });
}
// If the 95% intervals of the first two overlap, neither is crowned.
export const isNoise = (noise) => noise?.status === 'noise';

// The line under the best strategy. Never show a number contradicted by the table below: discuss only those with a sample, using
// the actual value of the runner-up and the rate name (fewer than 5 maps are excluded).
function verdictNote(strategies, ranked) {
  const [first, second] = ranked;
  if (!first) return null;
  if (!second) {
    const others = strategies.filter((row) => row !== first && enough(row)).length;
    if (others) return isSingular(others) ? t('dashboard.stats.otherSampledStrategyDivHYet') : t('dashboard.stats.otherSampledStrategiesDivHYet');
    return t('dashboard.stats.strategySample');
  }
  const lead = leadPercent(decision(first), decision(second));
  if (lead != null) {
    const level = [first, second].some((row) => decisionRate(row).state !== 'firm') ? 'approx' : 'firm';
    return t('dashboard.stats.above', { value1: markEstimate(`${lead}%`, level), value2: strategyName(second) });
  }
  // Only rows with a sample and a visible rate: a rate hidden for insufficient time might rank higher, as might one with fewer than 5 maps.
  const which = ranked.length === 2 ? t('dashboard.stats.otherStrategySampleDivHDoesn') : t('dashboard.stats.otherStrategiesSamplesDivHDon');
  return `${which} ${rateLabel(decision(second), decisionRate(second).text)} ${decisionKey(second) === REAL ? t('dashboard.stats.hideout') : t('dashboard.stats.maps')}`;
}

export function verdicts(stats) {
  const ranked = rankStrategies(stats?.strategies).filter((row) => enough(row) && decision(row) != null);
  const [first] = ranked;
  const [noise, mapTest] = [strategyNoise(stats), mapNoise(stats)];
  // Without a test for the displayed pair, the first is only the likely winner.
  const unsure = (test, sent) => isNoise(test) || Boolean(sent && !test);
  const best = first && {
    uncertain: unsure(noise, stats?.noise),
    noise,
    name: strategyName(first),
    value: decision(first),
    rate: decisionRate(first),
    small: (first.runs || 0) < SMALL_SAMPLE,
    note: verdictNote(stats?.strategies || [], ranked),
  };
  const maps = (stats?.by_map || []).filter((row) => enough(row) && decision(row) != null).sort(byDecision);
  const map = maps[0] && {
    name: maps[0].area_name || maps[0].area,
    strategy: strategyName(maps[0]),
    level: maps[0].area_level ?? null,
    value: decision(maps[0]),
    rate: decisionRate(maps[0]),
    uncertain: unsure(mapTest, stats?.map_noise),
    noise: mapTest,
  };
  const overall = stats?.overall;
  const typical = enough(overall) && writable(overall.p50) && { value: overall.p50, low: overall.p25, high: overall.p75 };
  return { best, map, typical };
}

// Round axis marks (3 to 5) spanning [lo, hi], always including zero. A non-finite range or one smaller than the smallest
// tick increment (rounding residue, such as 5.55e-17) shows only zero.
export function axisTicks(lo, hi) {
  const span = hi - lo;
  if (!Number.isFinite(lo) || !Number.isFinite(hi) || !Number.isFinite(span) || span < MIN_SPAN) return [0];
  const raw = span / 4;
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => span / s <= 4) || power * 10;
  const first = Math.ceil(lo / step - 1e-9);
  const count = Math.min(6, Math.floor(hi / step + 1e-9) - first + 1);
  return Array.from({ length: count }, (_, i) => Number(((first + i) * step).toFixed(6)));
}

export const percent = (rate) => (rate == null || !writable(Number(rate)) ? '—' : `${Math.round(rate * 100)}%`);
// `text`: the rate already formatted with its marker (rowRate).
export const rateLabel = (value, text = signedRate(value)) => (value == null || !writable(Number(value)) ? '—' : `${text} div/h`);

// Area level: "level 79". Old runs do not have it (null).
export const levelText = (level) => (level == null ? t('dashboard.stats.level') : t('dashboard.stats.level2', { level }));
