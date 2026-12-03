// Procedência do valor de cada pilha de loot (W7/L7). O motor manda, em cada linha, o que foi
// gravado na hora da leitura: `unit` (null = sem cotação, que não é o mesmo que valer 0), `total`,
// `unpriced` (unidades fora da soma), `source`, a faixa da época e `quotes`, um lote por cotação
// usada. `recorded` falso = pilha de antes da procedência: o valor fica, a fonte e a data não são
// deduzidas das cotações de hoje.
import { quoteTime } from './format.js';
import { olderOf } from './olderMaps.js';

export const SOURCE_LABEL = {
  ninja: 'poe.ninja',
  community: 'comunitário',
  community_only: 'comunitário (a poe.ninja não cotava)',
  manual: 'preço fixo do catálogo',
  catalog: 'catálogo em cache',
  none: 'sem cotação',
  unrecorded: 'procedência não registrada',
  mixed: 'mais de uma fonte',
};
const UNPRICED = 'sem cotação';

// Nada da pilha tem cotação: o valor é desconhecido, não zero.
export const isUnpriced = (item) => item?.unit == null;
// Unidades fora da soma (linha de motor anterior à W7: 0 era lido como sem cotação).
export const unpricedCount = (item) => item?.unpriced ?? (item?.unit ? 0 : item?.quantity || 0);

// "0.07/un" ou "sem cotação": nunca "0.00/un" para o que não tem preço.
export function unitText(item, format) {
  return isUnpriced(item) ? UNPRICED : `${format(item.unit)}/un`;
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
  return missing ? `${missing} de ${item.quantity} ${UNPRICED}` : '';
}

// Marca curta do cartão para o mesmo caso: "5 s/ cotação". Vai no lugar do preço por unidade, porque o
// total e o preço valem só para a parte cotada: "15 · 0.70 · 0.07/un" seria lido como 15 × 0.07.
export function partMark(item) {
  const missing = partMissing(item);
  return missing ? `${missing} s/ cotação` : '';
}

// Quantos itens da lista têm unidades sem cotação (o total mostrado não os inclui).
export const unpricedItems = (items) => (items || []).filter((item) => unpricedCount(item) > 0).length;

export function unpricedText(count) {
  if (!count) return '';
  return `${count} ${count === 1 ? 'item sem cotação' : 'itens sem cotação'}: fora do total`;
}

const rateText = (rate) => (rate >= 100 ? rate.toFixed(0) : rate.toFixed(1));

// Uma linha por cotação usada no loot: { quantity, value, priced, detail }.
// Ex.: 10 × "0.07 div" · "poe.ninja · cotação de 26/11 19:00 · 1 div = 400 ex".
export function quoteLines(item, format) {
  return (item?.quotes || []).map((lot) => {
    const priced = lot.unit != null;
    const parts = [SOURCE_LABEL[lot.source] || lot.source];
    if (lot.source === 'none') parts.push('fora da soma');
    else if (lot.average)
      parts.push('valor médio dos mapas que não cabem na lista'); // history.older, já somado pelo motor
    else if (lot.source !== 'unrecorded') {
      parts.push(lot.quoted_at ? `cotação de ${quoteTime(lot.quoted_at)}` : 'data da cotação não registrada');
      if (lot.rate) parts.push(`1 div = ${rateText(lot.rate)} ex`);
      if (lot.ninja != null && lot.ninja !== lot.unit) parts.push(`poe.ninja na hora: ${format(lot.ninja)} div`);
    }
    return { quantity: lot.quantity, value: priced ? `${format(lot.unit)} div` : UNPRICED, priced, detail: parts.join(' · ') };
  });
}

// Resumo de uma linha para o `title`: o valor gravado e, à parte, as cotações de hoje.
export function recordTitle(item, format) {
  const lines = [];
  if (isUnpriced(item)) lines.push('Sem cotação na hora da leitura: fora da soma (não vale 0).');
  else if (!item.recorded) lines.push(`Valor gravado: ${format(item.unit)} div/un · procedência não registrada.`);
  else {
    const first = quoteLines(item, format)[0];
    const more = item.quotes.length > 1 ? ` (+${item.quotes.length - 1} ${item.quotes.length === 2 ? 'cotação' : 'cotações'})` : '';
    lines.push(`Valor gravado: ${format(item.unit)} div/un · ${first.detail}${more}`);
  }
  const partial = partlyUnpriced(item);
  if (partial) lines.push(`${partial} (fora da soma).`);
  const ninja = item.ninja_divine != null ? `${format(item.ninja_divine)} div` : UNPRICED;
  const votes = Number(item.votes) || 0;
  const community = item.community_divine != null ? `${format(item.community_divine)} div (${votes} ${votes === 1 ? 'voto' : 'votos'})` : 'sem votos';
  lines.push(`Agora: poe.ninja ${ninja} · comunitário ${community}`);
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
