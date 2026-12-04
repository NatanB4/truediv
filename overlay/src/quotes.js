import { isSingular, t } from './i18n/index.js';
// Procedência do valor de cada pilha de loot (W7/L7). O motor manda, em cada linha, o que foi
// gravado na hora da leitura: `unit` (null = sem cotação, que não é o mesmo que valer 0), `total`,
// `unpriced` (unidades fora da soma), `source`, a faixa da época e `quotes`, um lote por cotação
// usada. `recorded` falso = pilha de antes da procedência: o valor fica, a fonte e a data não são
// deduzidas das cotações de hoje.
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

// Nada da pilha tem cotação: o valor é desconhecido, não zero.
export const isUnpriced = (item) => item?.unit == null;
// Unidades fora da soma (linha de motor anterior à W7: 0 era lido como sem cotação).
export const unpricedCount = (item) => item?.unpriced ?? (item?.unit ? 0 : item?.quantity || 0);

// "0.07/un" ou "sem cotação": nunca "0.00/un" para o que não tem preço.
export function unitText(item, format) {
  return isUnpriced(item) ? unpriced() : t('prices.quotes.unit', { value: format(item.unit) });
}

// Total da linha: "—" quando nada tem cotação (0 pareceria um preço).
export function totalText(item, format) {
  return isUnpriced(item) ? '—' : format(item.total);
}

// Unidades sem cotação de uma pilha que tem outra parte cotada (0 se é toda cotada ou toda sem cotação).
const partMissing = (item) => (isUnpriced(item) ? 0 : unpricedCount(item));

// "5 de 15 sem cotação" quando só parte da pilha ficou fora da soma; '' no resto.
export function partlyUnpriced(item) {
  const missing = partMissing(item);
  return missing ? t('prices.quotes.partial', { missing, quantity: item.quantity }) : '';
}

// Marca curta do cartão para o mesmo caso: "5 s/ cotação". Vai no lugar do preço por unidade, porque o
// total e o preço valem só para a parte cotada: "15 · 0.70 · 0.07/un" seria lido como 15 × 0.07.
export function partMark(item) {
  const missing = partMissing(item);
  return missing ? t('prices.quotes.unpriced', { missing }) : '';
}

// Quantos itens da lista têm unidades sem cotação (o total mostrado não os inclui).
export const unpricedItems = (items) => (items || []).filter((item) => unpricedCount(item) > 0).length;

export function unpricedText(count) {
  if (!count) return '';
  return t('prices.quotes.excludedTotal', { count, value2: isSingular(count) ? t('common.unpricedItem') : t('common.unpricedItems') });
}

const rateText = (rate) => fixed(rate, rate >= 100 ? 0 : 1);

// Uma linha por cotação usada no loot: { quantity, value, priced, detail }.
// Ex.: 10 × "0.07 div" · "poe.ninja · cotação de 26/11 19:00 · 1 div = 400 ex".
export function quoteLines(item, format) {
  return (item?.quotes || []).map((lot) => {
    const priced = lot.unit != null;
    const parts = [SOURCE_LABEL[lot.source] || lot.source];
    if (lot.source === 'none') parts.push(t('prices.quotes.excludedTotal2'));
    else if (lot.average)
      parts.push(t('prices.quotes.averageValueMapsDonTFit')); // history.older, já somado pelo motor
    else if (lot.source !== 'unrecorded') {
      parts.push(lot.quoted_at ? t('prices.quotes.price2', { value1: quoteTime(lot.quoted_at) }) : t('prices.quotes.priceDateRecorded'));
      if (lot.rate) parts.push(`1 div = ${rateText(lot.rate)} ex`);
      if (lot.ninja != null && lot.ninja !== lot.unit) parts.push(t('prices.quotes.poeNinjaTimeDiv', { value1: format(lot.ninja) }));
    }
    return { quantity: lot.quantity, value: priced ? `${format(lot.unit)} div` : unpriced(), priced, detail: parts.join(' · ') };
  });
}

// Resumo de uma linha para o `title`: o valor gravado e, à parte, as cotações de hoje.
export function recordTitle(item, format) {
  const lines = [];
  if (isUnpriced(item)) lines.push(t('prices.quotes.priceCaptureTimeExcludedTotalWorth'));
  else if (!item.recorded) lines.push(t('prices.quotes.savedValueDivUnitSourceRecorded', { value1: format(item.unit) }));
  else {
    const first = quoteLines(item, format)[0];
    const more =
      item.quotes.length > 1 ? ` (+${item.quotes.length - 1} ${item.quotes.length === 2 ? t('prices.quotes.price3') : t('prices.quotes.prices')})` : '';
    lines.push(t('prices.quotes.savedValueDivUnit', { value1: format(item.unit), detail: first.detail, more }));
  }
  const partial = partlyUnpriced(item);
  if (partial) lines.push(t('prices.quotes.excludedTotal3', { partial }));
  const ninja = item.ninja_divine != null ? `${format(item.ninja_divine)} div` : unpriced();
  const votes = Number(item.votes) || 0;
  const community = item.community_divine != null ? `${format(item.community_divine)} div (${votesText(votes)})` : t('prices.quotes.votes');
  lines.push(t('prices.quotes.nowPoeNinjaCommunity', { ninja, community }));
  return lines.join('\n');
}

const sameQuote = (a, b) => a.unit === b.unit && a.source === b.source && a.quoted_at === b.quoted_at && a.rate === b.rate && a.ninja === b.ninja;

// Soma as linhas de loot de vários mapas por item (vista do período), sem reavaliar nada:
// cada parte fica com a cotação do seu mapa, e a parte de mapas antigos entra como "não registrada".
// Os mapas que não couberam na lista entram já somados pelo motor (olderMaps.js).
export function mergeLoot(runs) {
  const merged = new Map();
  for (const run of [...(runs || []), olderOf(runs)]) {
    for (const item of run.loot || []) {
      let entry = merged.get(item.id);
      if (!entry) {
        entry = { ...item, quantity: 0, total: 0, unpriced: 0, quotes: [], low: null, mid: null, high: null, range_source: null };
        merged.set(item.id, entry);
      }
      entry.quantity += item.quantity;
      entry.total += item.total;
      entry.unpriced += unpricedCount(item);
      const lots = item.recorded
        ? item.quotes
        : [{ quantity: item.quantity, unit: item.unit ?? null, source: 'unrecorded', quoted_at: null, rate: null, ninja: null }];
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
    entry.recorded = !sources.has('unrecorded') || sources.size > 1;
    entry.source = sources.size === 1 ? [...sources][0] : 'mixed';
    if (entry.source === 'unrecorded') [entry.source, entry.quotes] = [null, []];
    entry.reason = entry.unpriced > 0 ? 'unpriced' : null;
  }
  return [...merged.values()].sort((a, b) => b.total - a.total);
}
