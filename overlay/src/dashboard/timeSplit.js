import { fixed } from '../format.js';
import { t } from '../i18n/index.js';
// "Para onde vai o tempo" (F10): partes, cores e textos. O cálculo é do motor (stats.periods[].time).
import { markedRate } from '../rates.js';

// Ordem fixa das partes (e das cores categóricas, validadas no fundo do card #11151d pelo
// validador do dataviz: CVD ΔE ≥ 11, contraste ≥ 3:1). "Outros" é o resto, em cinza neutro.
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
    label: 'Hideout',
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

// O tempo que divide a Div/h com Hideout aqui. Com a pausa ligada o Hideout não conta, e o motor não manda o ganho dele.
const gainSeconds = (time) => time.total - (time.gain.hideout == null ? (time.seconds?.hideout ?? 0) : 0);
// Quanto a Div/h subiria sem a parte, com a marca da taxa; null quando ela não pode ser mostrada. O tempo mínimo vale para as
// duas taxas da conta, a de agora e a sem a parte, que tem menos tempo.
export function gainText(time, key) {
  const value = time?.gain?.[key];
  const { state } = markedRate(value ?? null, value == null ? 0 : gainSeconds(time) - (time.seconds?.[key] ?? 0), time?.rate_level);
  return state === 'none' ? null : `${state === 'firm' ? '' : '~'}${fixed(value, 1)} div/h`;
}

// A parte cujo corte mais subiria a Div/h com Hideout (com o mesmo lucro).
export function biggestLeak(time) {
  const gains = Object.entries(time?.gain || {}).filter(([, value]) => value != null && value > 0);
  if (!gains.length) return null;
  const [key, value] = gains.sort((a, b) => b[1] - a[1])[0];
  const part = PARTS.find((item) => item.key === key);
  const text = gainText(time, key);
  return text && { key, label: part.label, without: part.without, value, text };
}
