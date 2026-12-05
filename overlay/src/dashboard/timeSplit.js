import { fixed } from '../format.js';
import { t } from '../i18n/index.js';
// "Where time goes" (F10): parts, colors, and copy. The engine calculates it (stats.periods[].time).
import { markedRate } from '../rates.js';

// Fixed order of parts (and categorical colors, validated on the #11151d card background by the
// dataviz validator: CVD ΔE ≥ 11, contrast ≥ 3:1). "Other" is the remainder, in neutral gray.
export const PARTS = [
  {
    key: 'map',
    get label() {
      return t('dashboard.timeSplit.map');
    },
    color: '#338ced',
    ink: '#0c1018',
    get without() {
      return t('dashboard.timeSplit.withoutMapTime');
    },
    get hint() {
      return t('dashboard.timeSplit.timeSpentInsideMaps');
    },
  },
  {
    key: 'hideout',
    get label() {
      return t('dashboard.timeSplit.hideout');
    },
    color: '#e76624',
    ink: '#0c1018',
    get without() {
      return t('dashboard.timeSplit.withoutHideout');
    },
    get hint() {
      return t('dashboard.timeSplit.timeSpentIdleHideoutBetweenMaps');
    },
  },
  {
    key: 'loading',
    get label() {
      return t('dashboard.timeSplit.loading');
    },
    color: '#00a888',
    ink: '#0c1018',
    get without() {
      return t('dashboard.timeSplit.withoutLoading');
    },
    get hint() {
      return t('dashboard.timeSplit.loadingScreensUsingDurationsRecordedGame');
    },
  },
  {
    key: 'deaths',
    get label() {
      return t('dashboard.kpiCards.deaths');
    },
    color: '#d28e05',
    ink: '#0c1018',
    get without() {
      return t('dashboard.timeSplit.withoutDeaths');
    },
    get hint() {
      return t('dashboard.timeSplit.loadingImmediatelyAfterDeathGameLog');
    },
  },
  {
    key: 'other',
    get label() {
      return t('dashboard.timeSplit.other');
    },
    color: '#5b6474',
    ink: '#f8fafc',
    get without() {
      return t('dashboard.timeSplit.withoutRemainder');
    },
    get hint() {
      return t('dashboard.timeSplit.townOtherAreasLogRounding');
    },
  },
];

export const share = (part, total) => (total > 0 ? part / total : 0);
export const pct = (ratio) => `${Math.round(ratio * 100)}%`;

// Time used as the denominator of Div/h with Hideout here. When pause is on, Hideout is excluded and the engine omits its gain.
const gainSeconds = (time) => time.total - (time.gain.hideout == null ? (time.seconds?.hideout ?? 0) : 0);
// How much Div/h would increase without this part, with its rate marker; null when it cannot be shown. The minimum time applies to
// both rates in the calculation: the current one and the one without this part, which has less time.
export function gainText(time, key) {
  const value = time?.gain?.[key];
  const { state } = markedRate(value ?? null, value == null ? 0 : gainSeconds(time) - (time.seconds?.[key] ?? 0), time?.rate_level);
  return state === 'none' ? null : `${state === 'firm' ? '' : '~'}${fixed(value, 1)} div/h`;
}

// The part whose removal would most increase Div/h with Hideout (with the same profit).
export function biggestLeak(time) {
  const gains = Object.entries(time?.gain || {}).filter(([, value]) => value != null && value > 0);
  if (!gains.length) return null;
  const [key, value] = gains.sort((a, b) => b[1] - a[1])[0];
  const part = PARTS.find((item) => item.key === key);
  const text = gainText(time, key);
  return text && { key, label: part.label, without: part.without, value, text };
}
