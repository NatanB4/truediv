import { isSingular, t } from './i18n/index.js';
// Profit confidence (the engine sends `confidence` on each map and the session).
// Level: firm (exact), approx (estimate: "~" before the number), or unknown (missing value:
// "?" after the number). Each reason uses the same text in the overlay and dashboard.

import { staleBaseline } from './format.js';

const plural = (count, one, many) => `${count} ${isSingular(count) ? one : many}`;

export const REASONS = {
  unreadable: (n) => t('common.confidence.excludedTotal', { value1: plural(n, t('common.unreadableMap'), t('common.unreadableMaps')) }),
  unknown_cells: (n) => t('common.confidence.unreadItemsToReview', { value1: plural(n, t('common.unreadItem'), t('common.unreadItems')) }),
  stack_unverified: () => t('common.confidence.stackUnverified'),
  no_base: () => t('common.confidence.validCaptureMissingBeforeMapReturn'),
  tooltip_partial: () => t('common.confidence.tooltipPartialReturn'),
  consumption_pending: (n) => (n > 1 ? t('common.confidence.mapsConsumedQuantityVerify', { n }) : t('common.confidence.consumedQuantityVerify')),
  mostly_unpriced: (n) => (n > 1 ? t('common.confidence.mapsMoreThanHalfLootUnpriced', { n }) : t('common.confidence.moreThanHalfLootUnpricedMap')),
  stale_base: (n) => (n > 1 ? t('common.confidence.entriesOldBaseline', { n }) : staleBaseline()),
  estimated_counts: () => t('common.confidence.estimatedCounts'),
  damaged: (n) => t('common.confidence.profitCountedOtherFiguresMayChange', { value1: plural(n, t('common.damagedMap'), t('common.damagedMaps')) }),
  league_unconfirmed: (n) => (n > 1 ? t('common.confidence.mapsRunWithoutConfirmedLeaguePrices', { n }) : t('common.confidence.leagueWasnTConfirmedDuringMap')),
  unpriced: (n) => t('common.confidence.excludedTotalWorth', { value1: plural(n, t('common.unpricedItem'), t('common.unpricedItems')) }),
  unnamed_unique: (n) => t('common.confidence.excludedTotalUntilSelectName', { value1: plural(n, t('common.unnamedUnique'), t('common.unnamedUniques')) }),
  cost_unpriced: (n) => t('common.confidence.costUnderstated', { value1: plural(n, t('common.unpricedCostItem'), t('common.unpricedCostItems')) }),
  wide_range: (n) => t('common.confidence.wideRange', { value1: plural(n, t('common.uncertainItem'), t('common.uncertainItems')) }),
  range_unknown: (n) => t('common.confidence.rangeUnknown', { value1: plural(n, t('common.uncertainItem'), t('common.uncertainItems')) }),
  outside_range: (n) => t('common.confidence.outsideRange', { value1: plural(n, t('common.uncertainItem'), t('common.uncertainItems')) }),
  low_volume: (n) => t('common.confidence.lowVolume', { value1: plural(n, t('common.uncertainItem'), t('common.uncertainItems')) }),
  damaged_price: (n) => t('common.confidence.damagedPrice', { value1: plural(n, t('common.uncertainItem'), t('common.uncertainItems')) }),
  dismissed: (n) => t('common.confidence.byYou', { value1: plural(n, t('common.dismissedNotice'), t('common.dismissedNotices')) }),
};

export const LEVEL_TEXT = {
  get firm() {
    return t('common.confidence.confirmedProfitCapturePriceConfirmed');
  },
  get approx() {
    return t('common.confidence.estimatedProfitPartValueEstimated');
  },
  get unknown() {
    return t('common.confidence.incompleteProfitSomeValueMissingCannot');
  },
};

// Legend for the profit badges (the ⓘ beside them). The wording follows truediv/confidence.py.
export const legendLabel = () => t('common.confidence.whatMean');
export const legend = () => [
  [t('common.confidence.mark'), t('common.confidence.confirmedProfitEverythingCountedCapturedPriced')],
  [t('common.confidence.beforeNumber'), t('common.confidence.estimatedProfitSomeValueEstimatedExcluded')],
  [t('common.confidence.afterNumber'), t('common.confidence.incompleteProfitSomeValueCannotBe')],
];

export const reasonText = ({ code, count }) => (REASONS[code] ? REASONS[code](count) : code);

export const reasonLines = (confidence) => (confidence?.reasons || []).map(reasonText);

// A sentence for title/aria: level, firm portion, and reasons.
export function confidenceTitle(confidence) {
  if (!confidence) return '';
  const lines = [LEVEL_TEXT[confidence.level] || ''];
  const share = shownFirmPercent(confidence);
  if (share != null) lines.push(t('common.confidence.confirmedPriceValue', { share }));
  lines.push(...reasonLines(confidence));
  if (confidence.manual_base) lines.push(t('common.confidence.manuallySelectedBaseline'));
  return lines.filter(Boolean).join('\n');
}

// Whole percentage, with no decimal places: the rule is no more precise than that.
export function firmPercent(confidence) {
  const share = confidence?.firm_share;
  if (share == null) return null;
  const value = Math.floor(share * 100);
  return share < 1 && value === 100 ? 99 : value;
}

// The firm portion shown on screen, or null. Only for "~": on "?" it would cover only what was read, on firm it is all of it, and "100% firm"
// next to "~" is contradictory. This is the single rule used by the title, the badge, and "Review profit."
export function shownFirmPercent(confidence) {
  const share = firmPercent(confidence);
  return confidence?.level === 'approx' && share !== 100 ? share : null;
}

// "~" precedes an estimate; "?" follows an incomplete value. Exact values get neither.
export const prefixOf = (confidence) => (confidence?.level === 'approx' ? '~' : '');
export const suffixOf = (confidence) => (confidence?.level === 'unknown' ? '?' : '');

// Multiple maps together (period or session on the dashboard): sum values and reasons, take the worst level. `start`: confidence
// already combined by the engine from the other maps in the period (confidence.combine in truediv/confidence.py), or null.
export function combineConfidence(runs, start = null) {
  const parts = runs.map((run) => run.confidence).filter(Boolean);
  if (!parts.length) return start;
  const counts = new Map((start?.reasons || []).map(({ code, count }) => [code, count]));
  let total = start?.loot_divine ?? 0;
  let firm = start?.firm_divine ?? 0;
  const maps = { firm: 0, approx: 0, unknown: 0, ...start?.maps };
  for (const part of parts) {
    total += part.loot_divine;
    firm += part.firm_divine;
    maps[part.level] += 1;
    for (const { code, count } of part.reasons) counts.set(code, (counts.get(code) || 0) + count);
  }
  // A map the engine could not add, or a cell to review whose map cannot be read: value is missing (confidence.combine).
  const lost = counts.has('unreadable') || counts.has('unknown_cells') || counts.has('stack_unverified');
  const level = maps.unknown || lost ? 'unknown' : maps.approx ? 'approx' : 'firm';
  const reasons = Object.keys(REASONS)
    .filter((code) => counts.has(code))
    .map((code) => ({ code, count: counts.get(code) }));
  return { level, firm_share: total > 0 ? firm / total : null, loot_divine: total, firm_divine: firm, reasons, maps };
}
