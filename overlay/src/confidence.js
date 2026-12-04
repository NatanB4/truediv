import { isSingular, t } from './i18n/index.js';
// Confiança do lucro (o motor manda `confidence` em cada mapa e na sessão).
// Nível: firm (exato), approx (estimativa: "~" antes do número) ou unknown (falta valor:
// "?" depois do número). O texto de cada motivo é o mesmo no overlay e na dashboard.

import { staleBaseline } from './format.js';

const plural = (count, one, many) => `${count} ${isSingular(count) ? one : many}`;

export const REASONS = {
  unreadable: (n) => t('common.confidence.excludedTotal', { value1: plural(n, t('common.unreadableMap'), t('common.unreadableMaps')) }),
  unknown_cells: (n) => t('common.confidence.theirValueWasnTCounted', { value1: plural(n, t('common.unreadItem'), t('common.unreadItems')) }),
  no_base: () => t('common.confidence.validCaptureMissingBeforeMapReturn'),
  consumption_pending: (n) => (n > 1 ? t('common.confidence.mapsConsumedQuantityVerify', { n }) : t('common.confidence.consumedQuantityVerify')),
  mostly_unpriced: (n) => (n > 1 ? t('common.confidence.mapsMoreThanHalfLootUnpriced', { n }) : t('common.confidence.moreThanHalfLootUnpricedMap')),
  stale_base: (n) => (n > 1 ? t('common.confidence.entriesOldBaseline', { n }) : staleBaseline()),
  damaged: (n) => t('common.confidence.profitCountedOtherFiguresMayChange', { value1: plural(n, t('common.damagedMap'), t('common.damagedMaps')) }),
  league_unconfirmed: (n) => (n > 1 ? t('common.confidence.mapsRunWithoutConfirmedLeaguePrices', { n }) : t('common.confidence.leagueWasnTConfirmedDuringMap')),
  unpriced: (n) => t('common.confidence.excludedTotalWorth', { value1: plural(n, t('common.unpricedItem'), t('common.unpricedItems')) }),
  unnamed_unique: (n) => t('common.confidence.excludedTotalUntilSelectName', { value1: plural(n, t('common.unnamedUnique'), t('common.unnamedUniques')) }),
  cost_unpriced: (n) => t('common.confidence.costUnderstated', { value1: plural(n, t('common.unpricedCostItem'), t('common.unpricedCostItems')) }),
  wide_range: (n) => t('common.confidence.rangeAbove', { value1: plural(n, t('common.uncertainItem'), t('common.uncertainItems')) }),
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

// Legenda dos selos do lucro (o ⓘ junto deles). As frases são a regra de truediv/confidence.py.
export const legendLabel = () => t('common.confidence.whatMean');
export const legend = () => [
  [t('common.confidence.mark'), t('common.confidence.confirmedProfitEverythingCountedCapturedPriced')],
  [t('common.confidence.beforeNumber'), t('common.confidence.estimatedProfitSomeValueEstimatedExcluded')],
  [t('common.confidence.afterNumber'), t('common.confidence.incompleteProfitSomeValueCannotBe')],
];

export function reasonLines(confidence) {
  return (confidence?.reasons || []).map(({ code, count }) => (REASONS[code] ? REASONS[code](count) : code));
}

// Uma frase para title/aria: nível, parte firme e motivos.
export function confidenceTitle(confidence) {
  if (!confidence) return '';
  const lines = [LEVEL_TEXT[confidence.level] || ''];
  const share = shownFirmPercent(confidence);
  if (share != null) lines.push(t('common.confidence.confirmedPriceValue', { share }));
  lines.push(...reasonLines(confidence));
  if (confidence.manual_base) lines.push(t('common.confidence.manuallySelectedBaseline'));
  return lines.filter(Boolean).join('\n');
}

// Porcentagem inteira, sem casas: a regra não tem precisão para mais.
export function firmPercent(confidence) {
  const share = confidence?.firm_share;
  if (share == null) return null;
  const value = Math.floor(share * 100);
  return share < 1 && value === 100 ? 99 : value;
}

// A parte firme que a tela mostra, ou null. Só no "~": no "?" ela seria só a do que se leu, no firme é tudo, e "100% firme"
// ao lado do "~" se contradiz. É a única regra: o título, o selo e o "Conferir o lucro" usam esta.
export function shownFirmPercent(confidence) {
  const share = firmPercent(confidence);
  return confidence?.level === 'approx' && share !== 100 ? share : null;
}

// "~" vai antes do número estimado; "?" depois do incompleto. Exato: nada.
export const prefixOf = (confidence) => (confidence?.level === 'approx' ? '~' : '');
export const suffixOf = (confidence) => (confidence?.level === 'unknown' ? '?' : '');

// Vários mapas juntos (período ou sessão na dashboard): soma valores e motivos, pior nível. `start`: a confiança
// que o motor já juntou dos outros mapas do período (confidence.combine em truediv/confidence.py), ou null.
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
  // Mapa que o motor não conseguiu somar, ou célula a conferir cujo mapa não se lê: falta valor (confidence.combine).
  const lost = counts.has('unreadable') || counts.has('unknown_cells');
  const level = maps.unknown || lost ? 'unknown' : maps.approx ? 'approx' : 'firm';
  const reasons = Object.keys(REASONS)
    .filter((code) => counts.has(code))
    .map((code) => ({ code, count: counts.get(code) }));
  return { level, firm_share: total > 0 ? firm / total : null, loot_divine: total, firm_divine: firm, reasons, maps };
}
