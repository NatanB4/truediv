// Cases imported by tools/quotes_test.mjs: each line in the profit badge legend checked against the confidence reasons.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { legend, REASONS, combineConfidence } from '../overlay/src/confidence.js';

// Rule from truediv/confidence.py: the level of each reason, its text, and how the legend describes it. When `legend` is absent,
// the ~ wording does not list this reason ("for example").
const RULE = {
  unreadable: {
    level: 'unknown',
    text: '1 mapa ilegível fora da soma',
    legend: 'um mapa gravado que não se lê',
  },
  unknown_cells: {
    level: 'unknown',
    text: '1 item não lido a conferir',
    legend: 'um item não lido',
  },
  stack_unverified: {
    level: 'unknown',
    text: 'Uma leitura antiga do inventário não permite confirmar o ganho de uma pilha revisada',
    legend: 'o ganho de uma pilha sem confirmação',
  },
  no_base: {
    level: 'unknown',
    text: 'Faltou uma leitura válida do inventário antes do mapa ou na volta.',
    legend: 'o inventário antes do mapa ou na volta',
  },
  tooltip_partial: {
    level: 'unknown',
    text: 'O loot de uma entrada é parcial: um tooltip do jogo cobriu células na volta do mapa e elas não foram conferidas',
    legend: 'células cobertas por um tooltip do jogo',
  },
  consumption_pending: {
    level: 'unknown',
    text: 'Quantidade do consumo a confirmar',
    legend: 'uma quantidade do consumo',
  },
  mostly_unpriced: {
    level: 'unknown',
    text: 'Mais da metade do loot sem cotação: o lucro do mapa não se sabe',
    legend: 'mais da metade do loot sem preço',
  },
  stale_base: {
    level: 'approx',
    text: 'Base antiga. O loot pode incluir itens que já estavam no inventário.',
    legend: 'base antiga',
  },
  estimated_counts: {
    level: 'approx',
    text: 'As quantidades das pilhas foram lidas em um tamanho de inventário ainda não validado',
  },
  damaged: {
    level: 'approx',
    text: '1 mapa com um campo gravado ilegível: o lucro conta, os outros números podem mudar',
  },
  league_unconfirmed: {
    level: 'approx',
    text: 'Liga não confirmada na hora do mapa: os preços podem ser de outra liga',
    legend: 'liga não confirmada',
  },
  unpriced: {
    level: 'approx',
    text: '1 item sem cotação: fora da soma (não valem 0)',
    legend: 'item sem preço',
  },
  unnamed_unique: {
    level: 'approx',
    text: '1 único sem nome: fora da soma até você escolher o nome',
    legend: 'sem nome',
  },
  cost_unpriced: {
    level: 'approx',
    text: '1 item do custo sem cotação: o custo ficou menor do que é',
  },
  wide_range: {
    level: 'approx',
    text: '1 item com preço incerto (faixa de preço muito ampla para a fonte)',
    legend: 'preço incerto',
  },
  range_unknown: {
    level: 'approx',
    text: '1 item com preço incerto (faixa de preço indisponível)',
    legend: 'preço incerto',
  },
  outside_range: {
    level: 'approx',
    text: '1 item com preço incerto (preço fora da faixa da cotação)',
    legend: 'preço incerto',
  },
  low_volume: {
    level: 'approx',
    text: '1 item com preço incerto (pouca atividade no mercado ou dados de liquidez inválidos)',
    legend: 'preço incerto',
  },
  damaged_price: {
    level: 'approx',
    text: '1 item com preço incerto (preço salvo incompleto)',
    legend: 'preço incerto',
  },
  dismissed: { level: 'approx', text: '1 aviso dispensado por você' },
};
const LEVELS = ['firm', 'approx', 'unknown'];
const meaning = (level) => legend()[LEVELS.indexOf(level)][1];

test('legenda dos selos: o texto de cada frase', () => {
  assert.deepEqual(legend(), [
    ['Sem marca', 'lucro firme. O que entrou na conta foi lido e tem preço; um mapa em andamento ainda pode mudar o total.'],
    [
      '~ antes do número',
      'lucro estimado. Parte do valor é estimativa ou ficou fora da soma. Por exemplo: item sem preço, sem nome ou com preço incerto, base antiga ou liga não confirmada.',
    ],
    [
      '? depois do número',
      'lucro incompleto. Falta valor que não dá para estimar: um item não lido, o ganho de uma pilha sem confirmação, o inventário antes do mapa ou na volta, células cobertas por um tooltip do jogo, uma quantidade do consumo, mais da metade do loot sem preço, ou um mapa gravado que não se lê.',
    ],
  ]);
});

test('legenda dos selos: cada motivo é dito na frase do nível dele, e só nela', () => {
  assert.deepEqual(Object.keys(RULE).sort(), Object.keys(REASONS).sort(), 'motivo novo entra nesta tabela (e na legenda, se for do ?)');
  for (const [code, { level, text, legend }] of Object.entries(RULE)) {
    assert.equal(REASONS[code](1), text, code);
    assert.ok(legend || level === 'approx', `${code}: a frase do ? lista todos os motivos dela`);
    if (!legend) continue;
    for (const other of LEVELS) assert.equal(meaning(other).includes(legend), other === level, `${code} na frase do ${other}`);
  }
});

test('legenda dos selos: a soma de mapas dá o nível que a legenda promete', () => {
  const run = (code) => ({
    confidence: {
      level: code ? RULE[code].level : 'firm',
      loot_divine: 1,
      firm_divine: 1,
      reasons: code ? [{ code, count: 1 }] : [],
    },
  });
  for (const code of Object.keys(RULE)) {
    const total = combineConfidence([run(null), run(code)]);
    assert.deepEqual([total.level, total.reasons], [RULE[code].level, [{ code, count: 1 }]], code);
  }
  assert.equal(combineConfidence([run('unpriced'), run('no_base')]).level, 'unknown', 'o pior nível vale');
  assert.equal(combineConfidence([run(null), run(null)]).level, 'firm');
});
