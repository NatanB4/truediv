import { language, t } from './i18n/index.js';
// Formatação compartilhada pelos componentes do overlay.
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
// Tempo parado (resumo, média, recibo) com unidade, para não ler "29:57" como 29 h:
// "45 s", "29 min 57 s" abaixo de 1 h e "7 h 05 min" a partir de 1 h. O relógio 00:00
// (`duration`) fica só no que corre ao vivo e na coluna Duração das tabelas.
const finite = (value) => (Number.isFinite(Number(value)) ? Number(value) : 0);
// Número que dá para escrever por extenso: finito e abaixo de onde o `toFixed` vira notação exponencial (1e21).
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

// Sem valor (null ou undefined) é 0.00; o que não dá para escrever (Infinity, NaN, texto, 1e300) é "—", nunca "0.00".
export function divDecimals(value) {
  const abs = Math.abs(value);
  if (abs >= 100) return 0;
  if (abs >= 10) return 1;
  // Abaixo de 0,1 mostra duas casas significativas, até o limite de seis decimais.
  return abs >= 5e-7 && abs < 0.1 ? Math.min(6, 1 - Math.floor(Math.log10(abs))) : 2;
}

export function div(value) {
  const n = Number(value ?? 0);
  return writable(n) ? fixed(n, divDecimals(n)) : '—';
}

// Lucro com sinal explícito (+15.4 / −0.35, com U+2212): não depende só da cor.
export function signed(value) {
  const n = Number(value ?? 0);
  if (!writable(n)) return '—';
  const text = div(Math.abs(n));
  if (!/[1-9]/.test(text)) return text;
  return `${n < 0 ? '−' : '+'}${text}`;
}

// Taxa por tempo só faz sentido depois de um mínimo de mapa: antes disso o
// número explode (7 div em 7 s = 3.600 div/h). Abaixo do mínimo: null → "—".
export const MIN_RATE_SECONDS = 60;
export const ratePending = () => t('common.calculatingNeedsMinMaps');

export function perTime(value, seconds, factor = 3600) {
  const rate = seconds >= MIN_RATE_SECONDS ? (value / seconds) * factor : null;
  return Number.isFinite(rate) ? rate : null;
}

export function rateText(value) {
  return value == null ? '—' : div(value);
}

// Taxa de lucro com sinal, igual em toda parte (veredito, barras, tabelas e overlay):
// 0 casas a partir de 100, 1 casa a partir de 1, 2 casas abaixo disso.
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

// Aviso da base velha; numa run com várias entradas diz quais.
export function staleText(run) {
  const stale = run?.stale_entries || [];
  if (!stale.length) return '';
  if (run.entries <= 1) return staleBaseline();
  return t('common.staleEntries', { count: stale.length, entries: stale.map((entry) => number(entry)).join(', ') });
}

export function entriesText(entries) {
  return t('common.entriesSameMap', { entries });
}

// Data da cotação (ISO com fuso) no fuso do usuário: "25/11 14:32".
const QUOTE_TIME = { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' };

export function quoteTime(iso) {
  return (iso ? date(iso, QUOTE_TIME).replace(',', '') : '') || t('common.price');
}
