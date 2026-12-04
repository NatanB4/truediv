import { language, t } from './i18n/index.js';
// Formatting shared by the overlay components.
const numeric = new Map();
const dates = new Map();
const lists = new Map();
const timeZone = Intl.DateTimeFormat().resolvedOptions().timeZone;

function formatter(cache, Type, options) {
  const key = JSON.stringify([language.value, options]);
  if (!cache.has(key)) cache.set(key, new Type(language.value, options));
  return cache.get(key);
}

export function number(value, options = {}) {
  return formatter(numeric, Intl.NumberFormat, options).format(value);
}

export function list(values) {
  return formatter(lists, Intl.ListFormat, { type: 'conjunction' }).format(values);
}

export function date(value, options = {}) {
  const time = new Date(value);
  if (Number.isNaN(time.getTime())) return '';
  return formatter(dates, Intl.DateTimeFormat, { timeZone, ...options }).format(time);
}

export function clock(iso) {
  return iso ? date(iso, { hour: '2-digit', minute: '2-digit' }) : '';
}

export function fixed(value, digits) {
  return number(value, { minimumFractionDigits: digits, maximumFractionDigits: digits, useGrouping: false });
}

export function percent(value, digits = 0) {
  return number(value, { style: 'percent', minimumFractionDigits: digits, maximumFractionDigits: digits });
}
// Stopped time (summary, average, receipt) includes a unit so "29:57" is not read as 29 h:
// "45 s", "29 min 57 s" below 1 h, and "7 h 05 min" from 1 h upward. The 00:00 clock
// (`duration`) is only for live timers and the Duration column in tables.
const finite = (value) => (Number.isFinite(Number(value)) ? Number(value) : 0);
// Number that can be written in full: finite and below where `toFixed` switches to exponential notation (1e21).
const WRITABLE = 1e15;
export const writable = (value) => Number.isFinite(value) && Math.abs(value) < WRITABLE;

export function durationWords(seconds) {
  const total = Math.max(0, Math.round(finite(seconds)));
  if (total < 60) return t('common.duration.seconds', { seconds: number(total, { useGrouping: false }) });
  if (total < 3600) {
    const s = total % 60;
    const minutes = Math.floor(total / 60);
    return s ? t('common.duration.minutesAndSeconds', { minutes, seconds: s }) : t('common.duration.minutes', { minutes });
  }
  const minutes = Math.round(total / 60);
  return t('common.duration.hoursAndMinutes', {
    hours: number(Math.floor(minutes / 60), { useGrouping: false }),
    minutes: number(minutes % 60, { minimumIntegerDigits: 2 }),
  });
}

export function duration(seconds) {
  const total = Math.max(0, Math.floor(finite(seconds)));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const pad = (n) => number(n, { minimumIntegerDigits: 2, useGrouping: false });
  return h ? `${number(h, { useGrouping: false })}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
}

// No value (null or undefined) is 0.00; unformattable values (Infinity, NaN, text, 1e300) are "—", never "0.00".
export function divDecimals(value) {
  const abs = Math.abs(value);
  if (abs >= 100) return 0;
  if (abs >= 10) return 1;
  // Below 0.1, show two significant digits, up to six decimal places.
  return abs >= 5e-7 && abs < 0.1 ? Math.min(6, 1 - Math.floor(Math.log10(abs))) : 2;
}

export function div(value) {
  const n = Number(value ?? 0);
  return writable(n) ? fixed(n, divDecimals(n)) : '—';
}

// Profit with an explicit sign (+15.4 / −0.35, with U+2212): does not rely on color alone.
export function signed(value) {
  const n = Number(value ?? 0);
  if (!writable(n)) return '—';
  const text = div(Math.abs(n));
  if (!/[1-9]/.test(text)) return text;
  return `${n < 0 ? '−' : '+'}${text}`;
}

// A time-based rate makes sense only after a minimum time in the map: before then the
// number balloons (7 div in 7 s = 3,600 div/h). Below the minimum: null → "—".
export const MIN_RATE_SECONDS = 60;
export const ratePending = () => t('common.calculatingNeedsMinMaps');

export function perTime(value, seconds, factor = 3600) {
  const rate = seconds >= MIN_RATE_SECONDS ? (value / seconds) * factor : null;
  return Number.isFinite(rate) ? rate : null;
}

export function rateText(value) {
  return value == null ? '—' : div(value);
}

// Profit rate with a sign, consistent everywhere (verdict, bars, tables, and overlay):
// 0 decimal places from 100, 1 from 1, and 2 below that.
export function signedRate(value) {
  const n = Number(value);
  if (value == null || !writable(n)) return '—';
  const abs = Math.abs(n);
  const text = fixed(abs, abs >= 100 ? 0 : abs >= 1 ? 1 : 2);
  if (!/[1-9]/.test(text)) return text;
  return `${n < 0 ? '\u2212' : '+'}${text}`;
}

export const lootTip = () => t('common.openInventoryHideoutWaitBaselineConfirmation');
export const staleBaseline = () => t('common.oldBaselineLootMayIncludeItems');

// Old baseline warning; in a run with multiple entries, identify which ones.
export function staleText(run) {
  const stale = run?.stale_entries || [];
  if (!stale.length) return '';
  if (run.entries <= 1) return staleBaseline();
  return t('common.staleEntries', { count: stale.length, entries: stale.map((entry) => number(entry)).join(', ') });
}

export function entriesText(entries) {
  return t('common.entriesSameMap', { entries });
}

// Quote date (ISO with time zone) in the user's time zone: "25/11 14:32".
const QUOTE_TIME = { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' };

export function quoteTime(iso) {
  return (iso ? date(iso, QUOTE_TIME).replace(',', '') : '') || t('common.price');
}
