// Confiança do lucro (o motor manda `confidence` em cada mapa e na sessão).
// Nível: firm (exato), approx (estimativa: "~" antes do número) ou unknown (falta valor:
// "?" depois do número). O texto de cada motivo é o mesmo no overlay e na dashboard.

import { STALE_BASELINE } from './format.js';

const plural = (count, one, many) => `${count} ${count === 1 ? one : many}`;

export const REASONS = {
  unreadable: (n) => `${plural(n, 'mapa ilegível', 'mapas ilegíveis')} fora da soma`,
  unknown_cells: (n) => `${plural(n, 'item não lido', 'itens não lidos')}: o valor deles não entrou`,
  no_base: () => 'Faltou uma leitura válida antes do mapa ou na volta. O loot dessa entrada ficou de fora',
  consumption_pending: (n) => (n > 1 ? `${n} mapas com quantidade do consumo a confirmar` : 'Quantidade do consumo a confirmar'),
  mostly_unpriced: (n) => (n > 1 ? `${n} mapas com mais da metade do loot sem cotação` : 'Mais da metade do loot sem cotação: o lucro do mapa não se sabe'),
  stale_base: (n) => (n > 1 ? `${n} entradas com base antiga` : STALE_BASELINE),
  damaged: (n) => `${plural(n, 'mapa com um campo gravado ilegível', 'mapas com um campo gravado ilegível')}: o lucro conta, os outros números podem mudar`,
  league_unconfirmed: (n) =>
    n > 1
      ? `${n} mapas feitos sem a liga confirmada: os preços podem ser de outra liga`
      : 'Liga não confirmada na hora do mapa: os preços podem ser de outra liga',
  unpriced: (n) => `${plural(n, 'item sem cotação', 'itens sem cotação')}: fora da soma (não valem 0)`,
  unnamed_unique: (n) => `${plural(n, 'único sem nome', 'únicos sem nome')}: fora da soma até você escolher o nome`,
  cost_unpriced: (n) => `${plural(n, 'item do custo sem cotação', 'itens do custo sem cotação')}: o custo ficou menor do que é`,
  wide_range: (n) => `${plural(n, 'item com preço incerto', 'itens com preço incerto')} (faixa acima de ±15%)`,
  dismissed: (n) => `${plural(n, 'aviso descartado', 'avisos descartados')} por você`,
};

export const LEVEL_TEXT = {
  firm: 'Lucro firme: leitura e preço confirmados',
  approx: 'Lucro estimado (~): parte do valor é estimativa',
  unknown: 'Lucro incompleto (?): falta valor que não dá para estimar',
};

// Legenda dos selos do lucro (o ⓘ junto deles). As frases são a regra de truediv/confidence.py.
export const LEGEND_LABEL = 'O que as marcas ~ e ? querem dizer';
export const LEGEND = [
  ['Sem marca', 'lucro firme. O que entrou na conta foi lido e tem preço; um mapa em andamento ainda pode mudar o total.'],
  [
    '~ antes do número',
    'lucro estimado. Parte do valor é estimativa ou ficou fora da soma. Por exemplo: item sem preço, sem nome ou com preço incerto, base antiga ou liga não confirmada.',
  ],
  [
    '? depois do número',
    'lucro incompleto. Falta valor que não dá para estimar: um item não lido, o inventário antes do mapa ou na volta, uma quantidade do consumo, mais da metade do loot sem preço, ou um mapa gravado que não se lê.',
  ],
];

export function reasonLines(confidence) {
  return (confidence?.reasons || []).map(({ code, count }) => (REASONS[code] ? REASONS[code](count) : code));
}

// Uma frase para title/aria: nível, parte firme e motivos.
export function confidenceTitle(confidence) {
  if (!confidence) return '';
  const lines = [LEVEL_TEXT[confidence.level] || ''];
  const share = shownFirmPercent(confidence);
  if (share != null) lines.push(`Preço firme em ${share}% do valor`);
  lines.push(...reasonLines(confidence));
  if (confidence.manual_base) lines.push('Base escolhida à mão');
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
