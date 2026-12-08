import { isSingular, t } from './i18n/index.js';
// Provenance of each loot stack's value (W7/L7). For each line the engine sends what was
// saved at read time: `unit` (null = unpriced, distinct from being worth 0), `total`,
// `unpriced` (units excluded from the sum), `source`, the range at the time, and `quotes`, one batch per quote
// used. False `recorded` means the stack has no saved lots. Keep its value and use its price warnings as sent by the engine.
import { quoteTime, fixed } from './format.js';
import { votesText } from './prices.js';
import { olderOf } from './olderMaps.js';

export const SOURCE_LABEL = {
  ninja: 'poe.ninja',
  get community() {
    return t('prices.quotes.community');
  },
  get community_only() {
    return t('prices.quotes.communityPoeNinjaHadPrice');
  },
  get manual() {
    return t('prices.quotes.fixedCatalogPrice');
  },
  get catalog() {
    return t('prices.quotes.cachedCatalog');
  },
  get none() {
    return t('prices.quotes.price');
  },
  get unrecorded() {
    return t('prices.quotes.sourceRecorded');
  },
  get mixed() {
    return t('prices.quotes.multipleSources');
  },
};
const unpriced = () => t('prices.quotes.price');

// None of the stack has a quote: its value is unknown, rather than zero.
export const isUnpriced = (item) => item?.unit == null;
// Units excluded from the sum (line from an engine predating W7: 0 was read as unpriced).
export const unpricedCount = (item) => item?.unpriced ?? (item?.unit ? 0 : item?.quantity || 0);

// "0.07/unit" or "unpriced": never "0.00/unit" for an unpriced item.
export function unitText(item, format) {
  return isUnpriced(item) ? unpriced() : t('prices.quotes.unit', { value: format(item.unit) });
}

// Line total: "—" when nothing is priced (0 would look like a price).
export function totalText(item, format) {
  return isUnpriced(item) ? '—' : format(item.total);
}

// Unpriced units in a partially priced stack (0 if entirely priced or entirely unpriced).
const partMissing = (item) => (isUnpriced(item) ? 0 : unpricedCount(item));

// "5 of 15 unpriced" when only part of the stack was excluded from the sum; '' otherwise.
export function partlyUnpriced(item) {
  const missing = partMissing(item);
  return missing ? t('prices.quotes.partial', { missing, quantity: item.quantity }) : '';
}

// Short card marker for the same case: "5 unpriced". It replaces the per-unit price because
// total and price apply only to the priced units: "15 · 0.70 · 0.07/unit" would be read as 15 × 0.07.
export function partMark(item) {
  const missing = partMissing(item);
  return missing ? t('prices.quotes.unpriced', { missing }) : '';
}

// How many listed items have unpriced units (the displayed total excludes those units).
export const unpricedItems = (items) => (items || []).filter((item) => unpricedCount(item) > 0).length;

export function unpricedText(count) {
  if (!count) return '';
  return t('prices.quotes.excludedTotal', { count, value2: isSingular(count) ? t('common.unpricedItem') : t('common.unpricedItems') });
}

const rateText = (rate) => fixed(rate, rate >= 100 ? 0 : 1);

// One line per quote used for loot: { quantity, value, priced, detail }.
// E.g. 10 × "0.07 div" · "poe.ninja · quote from 26/11 19:00 · 1 div = 400 ex".
export function quoteLines(item, format) {
  return (item?.quotes || []).map((lot) => {
    const priced = lot.unit != null;
    const parts = [];
    if (!priced) parts.push(unpriced(), t('prices.quotes.excludedTotal2'));
    else if (lot.source === 'none' || lot.source == null) parts.push(t(lot.unit > 0 ? 'prices.quotes.uncertainIncluded' : 'prices.quotes.sourceUnknown'));
    else if (lot.source === 'unrecorded' && lot.firm === false && lot.unit > 0) parts.push(t('prices.quotes.uncertainIncluded'));
    else {
      parts.push(SOURCE_LABEL[lot.source] || lot.source);
      if (lot.average)
        parts.push(t('prices.quotes.averageValueMapsDonTFit')); // history.older, already aggregated by the engine
      else if (lot.source !== 'unrecorded') {
        parts.push(lot.quoted_at ? t('prices.quotes.price2', { value1: quoteTime(lot.quoted_at) }) : t('prices.quotes.priceDateRecorded'));
        if (lot.rate) parts.push(`1 div = ${rateText(lot.rate)} ex`);
        if (lot.ninja != null && lot.ninja !== lot.unit) parts.push(t('prices.quotes.poeNinjaTimeDiv', { value1: format(lot.ninja) }));
      }
    }
    return { quantity: lot.quantity, value: priced ? `${format(lot.unit)} div` : unpriced(), priced, detail: parts.join(' · ') };
  });
}

export function savedQuoteNote(item) {
  if (isUnpriced(item)) return t('prices.quotes.unpricedExcluded');
  return t(priceWarnings(item).includes('damaged_price') ? 'prices.quotes.incompleteIncluded' : 'prices.quotes.sourceUnknown');
}

// One-line summary for `title`: the saved value, and today's quotes separately.
export function recordTitle(item, format) {
  const lines = [];
  if (isUnpriced(item)) lines.push(savedQuoteNote(item));
  else {
    const first = quoteLines(item, format).find((line) => line.priced);
    const remaining = (item.quotes?.length ?? 0) - 1;
    const more = remaining > 0 ? ` (+${remaining} ${t(remaining === 1 ? 'prices.quotes.price3' : 'prices.quotes.prices')})` : '';
    lines.push(t('prices.quotes.savedValueDivUnit', { value1: format(item.unit), detail: first?.detail ?? savedQuoteNote(item), more }));
  }
  const partial = partlyUnpriced(item);
  if (partial) lines.push(t('prices.quotes.excludedTotal3', { partial }));
  const ninja = item.ninja_divine != null ? `${format(item.ninja_divine)} div` : unpriced();
  const votes = Number(item.votes) || 0;
  const community = item.community_divine != null ? `${format(item.community_divine)} div (${votesText(votes)})` : t('prices.quotes.votes');
  lines.push(t('prices.quotes.nowPoeNinjaCommunity', { ninja, community }));
  return lines.join('\n');
}

const sameQuote = (a, b) =>
  a.unit === b.unit && a.source === b.source && a.quoted_at === b.quoted_at && a.rate === b.rate && a.ninja === b.ninja && a.firm === b.firm;
const PRICE_WARNING_LABELS = {
  wide_range: () => t('readingReport.confidence.wide_range'),
  range_unknown: () => t('readingReport.confidence.range_unknown'),
  damaged_price: () => t('readingReport.confidence.damaged_price'),
  outside_range: () => t('readingReport.confidence.outside_range'),
  low_volume: () => t('readingReport.confidence.low_volume'),
};
const priceWarnings = (item) => (item.price_reasons ?? [item.reason]).filter((reason) => Object.hasOwn(PRICE_WARNING_LABELS, reason));
export const hasUncertainPrice = (item) => priceWarnings(item).length > 0;
export const priceWarningText = (item) =>
  priceWarnings(item)
    .map((reason) => PRICE_WARNING_LABELS[reason]())
    .join('\n');

// Sum loot lines across maps by item (period view), without revaluing anything:
// each part keeps its own map's quote, and the share from old maps is "unrecorded".
// Maps that did not fit in the list come already aggregated by the engine (olderMaps.js).
export function mergeLoot(runs) {
  const merged = new Map();
  for (const run of [...(runs || []), olderOf(runs)]) {
    for (const item of run.loot || []) {
      let entry = merged.get(item.id);
      if (!entry) {
        entry = {
          ...item,
          quantity: 0,
          total: 0,
          unpriced: 0,
          quotes: [],
          low: null,
          mid: null,
          high: null,
          range_source: null,
          reason: null,
          price_reasons: new Set(),
          price_reliability: new Map(),
        };
        merged.set(item.id, entry);
      }
      entry.quantity += item.quantity;
      entry.total += item.total;
      entry.unpriced += unpricedCount(item);
      for (const reason of priceWarnings(item)) entry.price_reasons.add(reason);
      for (const action of item.price_reliability || []) {
        entry.price_reliability.set(JSON.stringify([action.league, action.source, action.unit]), action);
      }
      const lots = item.recorded
        ? item.quotes
        : [
            {
              quantity: item.quantity,
              unit: item.unit ?? null,
              source: 'unrecorded',
              quoted_at: null,
              rate: null,
              ninja: null,
              firm: item.unit > 0 && item.reason == null && !hasUncertainPrice(item),
            },
          ];
      for (const lot of lots || []) {
        const same = entry.quotes.find((other) => sameQuote(other, lot));
        if (same) same.quantity += lot.quantity;
        else entry.quotes.push({ ...lot });
      }
    }
  }
  for (const entry of merged.values()) {
    const priced = entry.quantity - entry.unpriced;
    const sources = new Set(entry.quotes.map((lot) => lot.source));
    entry.unit = priced > 0 ? entry.total / priced : null;
    entry.firm_divine = entry.quotes.reduce((total, lot) => {
      const firm = lot.firm ?? (lot.source === 'unrecorded' && lot.unit > 0);
      return firm === true && Number.isFinite(lot.unit) ? total + lot.quantity * lot.unit : total;
    }, 0);
    entry.recorded = !sources.has('unrecorded') || sources.size > 1;
    entry.source = sources.size === 1 ? [...sources][0] : 'mixed';
    if (entry.source === 'unrecorded') [entry.source, entry.quotes] = [null, []];
    entry.price_reliability = [...entry.price_reliability.values()];
    entry.price_reasons = [...entry.price_reasons];
    entry.reason = entry.unpriced > 0 ? 'unpriced' : (entry.price_reasons[0] ?? null);
  }
  return [...merged.values()].sort((a, b) => b.total - a.total);
}
