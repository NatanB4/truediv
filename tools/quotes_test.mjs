// Tests for loot provenance in the UI (overlay/src/quotes.js). Run: node --test tools/quotes_test.mjs
import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  isUnpriced,
  mergeLoot,
  partMark,
  partlyUnpriced,
  quoteLines,
  recordTitle,
  totalText,
  unitText,
  unpricedItems,
  unpricedText,
} from '../overlay/src/quotes.js';
import './legend_cases.mjs'; // badge legend (runs here so the package.json test list stays unchanged)
import './popover_cases.mjs'; // open legend position

const fmt = (value) => Number(value).toFixed(2);
const AT = '2026-11-27T12:00:00+00:00';
const lot = (quantity, unit, extra = {}) => ({
  quantity,
  unit,
  source: 'ninja',
  quoted_at: AT,
  rate: 400,
  ninja: null,
  ...extra,
});
const row = (id, quantity, unit, extra = {}) => ({
  id,
  name: id,
  quantity,
  unit,
  total: unit == null ? 0 : quantity * unit,
  unpriced: unit == null ? quantity : 0,
  recorded: true,
  source: unit == null ? 'none' : 'ninja',
  quotes: [
    unit == null
      ? {
          quantity,
          unit: null,
          source: 'none',
          quoted_at: null,
          rate: 400,
          ninja: null,
        }
      : lot(quantity, unit),
  ],
  ...extra,
});

test('merged loot sums firm lots even when identical quotes have different firmness', () => {
  const first = row('chaos', 2, 1, { firm_divine: 1, quotes: [lot(1, 1, { firm: true }), lot(1, 1, { firm: false })] });
  const second = row('chaos', 5, 1, {
    firm_divine: 4,
    total: 4,
    unpriced: 1,
    quotes: [lot(2, 1, { firm: true }), lot(2, 1, { source: 'unrecorded' }), lot(1, null, { source: 'none', firm: false })],
  });
  for (const rows of [[first, second], [second, first]]) {
    const [merged] = mergeLoot(rows.map((item) => ({ loot: [item] })));
    assert.equal(merged.firm_divine, 5);
    assert.equal(merged.total, 6);
    assert.deepEqual(
      merged.quotes.filter((quote) => quote.firm).map((quote) => quote.quantity),
      [3],
    );
  }
});

test('merged loot counts positive legacy prices toward the historical firm share', () => {
  const legacy = row('chaos', 2, 1, { recorded: false, quotes: [] });
  const current = row('chaos', 3, 1, {
    total: 2,
    unpriced: 1,
    quotes: [lot(1, 1, { firm: true }), lot(1, 1, { firm: false }), lot(1, null, { source: 'none', firm: false })],
  });
  const [merged] = mergeLoot([{ loot: [legacy] }, { loot: [current] }]);
  assert.equal(merged.total, 4);
  assert.equal(merged.firm_divine / merged.total, 0.75);
  assert.equal(merged.unpriced, 1);
});

test('sem cotação nunca aparece como 0', () => {
  const missing = row('rune', 3, null);
  assert.equal(isUnpriced(missing), true);
  assert.equal(unitText(missing, fmt), 'sem cotação');
  assert.equal(totalText(missing, fmt), '—');
  const free = row('scrap', 5, 0); // quoted at 0 counts as having a price
  assert.equal(isUnpriced(free), false);
  assert.equal(unitText(free, fmt), '0.00/un');
  assert.equal(totalText(free, fmt), '0.00');
});

test('conta os itens fora do total, também em linha de motor antigo', () => {
  const items = [row('chaos', 10, 0.07), row('rune', 3, null), { id: 'old', quantity: 2, unit: 0, total: 0 }];
  assert.equal(unpricedItems(items), 2);
  assert.equal(unpricedText(2), '2 itens sem cotação: fora do total');
  assert.equal(unpricedText(1), '1 item sem cotação: fora do total');
  assert.equal(unpricedText(0), '');
  assert.equal(partlyUnpriced({ ...row('chaos', 15, 0.07), unpriced: 5 }), '5 de 15 sem cotação');
  assert.equal(partlyUnpriced(row('rune', 3, null)), '');
});

test('o cartão marca a pilha em que só parte tem cotação, no lugar do preço por unidade', () => {
  // W7 QA (B1): 3 Chaos in a priced league + 3 in an unpriced league used to become "6 · 0.18 · 0.060/un".
  const mixed = mergeLoot([{ loot: [row('chaos', 3, 0.06)] }, { loot: [row('chaos', 3, null)] }])[0];
  assert.deepEqual([mixed.quantity, mixed.unpriced, mixed.unit], [6, 3, 0.06]);
  assert.equal(partMark(mixed), '3 s/ cotação');
  assert.equal(partlyUnpriced(mixed), '3 de 6 sem cotação');
  assert.equal(partMark(row('chaos', 10, 0.07)), ''); // fully priced: the card shows the per-unit price
  assert.equal(partMark(row('rune', 3, null)), ''); // fully unpriced: the card already says "sem cotação"
  assert.equal(partMark({ id: 'old', quantity: 2, unit: 0.5, total: 1 }), ''); // line from an engine predating W7
});

test('cada lote explica o valor com fonte, data e taxa gravadas', () => {
  const item = {
    ...row('chaos', 15, 0.073),
    quotes: [lot(10, 0.07), lot(5, 0.09, { source: 'community', ninja: 0.08, rate: 95.5 })],
  };
  const lines = quoteLines(item, fmt);
  assert.deepEqual(
    lines.map((line) => [line.quantity, line.value, line.priced]),
    [
      [10, '0.07 div', true],
      [5, '0.09 div', true],
    ],
  );
  assert.match(lines[0].detail, /^poe\.ninja · cotação de \d{2}\/\d{2} \d{2}:\d{2} · 1 div = 400 ex$/);
  assert.match(lines[1].detail, /^comunitário · cotação de .* · 1 div = 95,5 ex · poe\.ninja na hora: 0\.08 div$/);
  const none = quoteLines(row('rune', 3, null), fmt)[0];
  assert.deepEqual([none.value, none.priced, none.detail], ['sem cotação', false, 'sem cotação · fora da soma']);
  const undated = quoteLines({ quotes: [lot(1, 2, { quoted_at: null, rate: null })] }, fmt)[0];
  assert.equal(undated.detail, 'poe.ninja · data da cotação não registrada');
  assert.deepEqual(quoteLines({ quotes: [] }, fmt), []);
});

test('o title separa o valor gravado das cotações de agora', () => {
  const recorded = recordTitle(
    {
      ...row('chaos', 10, 0.07),
      ninja_divine: 0.5,
      community_divine: 0.6,
      votes: 1,
    },
    fmt,
  );
  assert.match(recorded, /^Valor gravado: 0\.07 div\/un · poe\.ninja · cotação de/);
  assert.match(recorded, /\nAgora: poe\.ninja 0\.50 div · comunitário 0\.60 div \(1 voto\)$/);
  const old = recordTitle(
    {
      id: 'x',
      quantity: 2,
      unit: 0.5,
      total: 1,
      recorded: false,
      quotes: [],
      ninja_divine: null,
      community_divine: null,
    },
    fmt,
  );
  assert.match(old, /^Valor gravado: 0\.50 div\/un · procedência não registrada\.\nAgora: poe\.ninja sem cotação · comunitário sem votos$/);
  assert.match(recordTitle(row('rune', 3, null), fmt), /^Sem cotação na hora da leitura: fora da soma \(não vale 0\)\./);
});

test('a soma do período junta lotes iguais e não reavalia nada', () => {
  const runs = [
    { loot: [row('chaos', 10, 0.07), row('rune', 3, null)] },
    {
      loot: [
        {
          ...row('chaos', 5, 0.09),
          quotes: [lot(5, 0.09, { quoted_at: '2026-11-27T13:00:00+00:00' })],
        },
      ],
    },
    { loot: [row('chaos', 2, 0.07)] },
    {
      loot: [
        {
          id: 'chaos',
          name: 'chaos',
          quantity: 4,
          unit: 0.1,
          total: 0.4,
          unpriced: 0,
          recorded: false,
          source: null,
          quotes: [],
        },
      ],
    },
    {
      loot: [
        {
          id: 'old',
          name: 'old',
          quantity: 2,
          unit: 0.5,
          total: 1,
          unpriced: 0,
          recorded: false,
          source: null,
          quotes: [],
        },
      ],
    },
  ];
  const [chaos, old, rune] = mergeLoot(runs);
  assert.equal(chaos.quantity, 21);
  assert.ok(Math.abs(chaos.total - (12 * 0.07 + 5 * 0.09 + 0.4)) < 1e-9);
  assert.ok(Math.abs(chaos.unit - chaos.total / 21) < 1e-9);
  assert.deepEqual(
    chaos.quotes.map((q) => [q.quantity, q.unit, q.source]),
    [
      [12, 0.07, 'ninja'],
      [5, 0.09, 'ninja'],
      [4, 0.1, 'unrecorded'],
    ],
  );
  assert.deepEqual([chaos.source, chaos.recorded], ['mixed', true]);
  // old maps only: stays as "não registrada", with no invented lots
  assert.deepEqual([old.recorded, old.source, old.quotes.length, old.unit], [false, null, 0, 0.5]);
  assert.deepEqual([rune.unit, rune.total, rune.unpriced, rune.reason], [null, 0, 3, 'unpriced']);
  assert.deepEqual(mergeLoot([]), []);
  // totaling does not modify map rows
  assert.equal(runs[0].loot[0].quotes[0].quantity, 10);
});

// ---- Non-finite numbers and summation remainders (format.js, rates.js, stats.js) ----
test('formatação nunca mostra Infinity nem NaN', async () => {
  const f = await import('../overlay/src/format.js');
  const { provisionalRate } = await import('../overlay/src/rates.js');
  const { axisTicks, percent, rateLabel } = await import('../overlay/src/dashboard/stats.js');
  assert.deepEqual([axisTicks(0, 0.3), axisTicks(-0.3, 0)], [[0, 0.1, 0.2, 0.3], [-0.3, -0.2, -0.1, 0]], 'a ponta que é uma marca aparece, mesmo com o resto da divisão');
  for (const bad of [Infinity, -Infinity, NaN, 'x', 1e300, -1e21]) {
    assert.equal(f.div(bad), '—', String(bad));
    assert.equal(f.signed(bad), '—');
    assert.equal(f.writable(bad), false);
    assert.equal(f.signedRate(bad), '—');
    assert.equal(f.rateText(bad), '—');
    assert.equal(percent(bad), '—');
    assert.equal(rateLabel(bad), '—');
    assert.deepEqual(provisionalRate(bad, 3600).state, 'none');
  }
  for (const bad of [Infinity, -Infinity, NaN]) {
    assert.deepEqual([f.duration(bad), f.durationWords(bad), f.perTime(bad, 3600)], ['00:00', '0 s', null]);
    assert.deepEqual([axisTicks(0, bad), axisTicks(bad, 0)], [[0], [0]]);
  }
  for (const odd of ['5', null, undefined, true, {}]) assert.equal(f.writable(odd), false, 'só número');
  for (const missing of [null, undefined]) assert.deepEqual([f.div(missing), f.signed(missing), f.signedRate(missing)], ['0,00', '0,00', '—']);
  assert.equal(f.perTime(1e308, 60), null, 'a conta que estoura também');
  assert.equal(f.div(5.55e-17), '0,00', 'resto de soma não vira 0,000000');
  assert.equal(f.signed(-5.55e-17), '0,00');
  assert.deepEqual([f.div(0.0025), f.signed(-0.35), f.div(0.000001), f.div(1234)], ['0,0025', '−0,35', '0,000001', '1234']);
  assert.deepEqual([f.duration(3725), f.durationWords(1797), f.signedRate(-0.5), percent(0.5)], ['1:02:05', '29 min 57 s', '−0,50', '50%']);
});

test('eixo: poucas marcas, sempre com o zero, também com resto de soma e valores extremos', async () => {
  const { axisTicks } = await import('../overlay/src/dashboard/stats.js');
  assert.deepEqual(axisTicks(0, 5.55e-17), [0], 'gerava 50 milhões de marcas');
  assert.deepEqual(axisTicks(0, 5e-324), [0], 'passo zero: laço sem fim');
  assert.deepEqual(axisTicks(0, 0), [0]);
  assert.deepEqual(axisTicks(-1e308, 1e308), [0]);
  assert.deepEqual(axisTicks(0, 10), [0, 2.5, 5, 7.5, 10]);
  assert.deepEqual(axisTicks(-2, 6), [-2, 0, 2, 4, 6]);
  assert.deepEqual(axisTicks(-0.4, 0.3), [-0.4, -0.2, 0, 0.2]);
  for (const [lo, hi] of [[0, 1e-4], [-3e-5, 0], [0, 7.3], [-11.2, 3.4], [0, 123456], [-1e12, 5], [0, 1e300]]) {
    const ticks = axisTicks(lo, hi);
    assert.ok(ticks.length >= 1 && ticks.length <= 6, `${lo}..${hi}: ${ticks.length}`);
    assert.ok(ticks.includes(0) || ticks.some((t) => Object.is(t, -0)), `${lo}..${hi} com o zero`);
    assert.equal(new Set(ticks).size, ticks.length, 'sem marca repetida');
    assert.ok(ticks.every((t) => Number.isFinite(t)));
  }
});

test('comparação entre estratégias: taxa abaixo de 0,00 vale zero, nunca vira "9009009009009008000%" nem "Infinity%"', async () => {
  const { decision, leadPercent, missingText, spanOf, verdicts } = await import('../overlay/src/dashboard/stats.js');
  const row = (name, rate, more = {}) => ({ profile_name: name, runs: 8, div_per_hour_real: rate, div_per_hour_map: rate, p50: 1, ...more });
  const best = (...rates) => verdicts({ strategies: rates.map((rate, i) => row('ABC'[i], rate)) }).best;
  const note = (...rows) => verdicts({ strategies: rows }).best.note;
  assert.equal(best(5, 4).note, '25% acima de B');
  // Below the threshold, show the true value of the second one with the rate name: the table just below never contradicts it.
  for (const [second, shown] of [[5.55e-17, '0,00'], [5e-324, '0,00'], [1e-6, '0,00'], [0.00499, '0,00'], [0, '0,00'], [-3, '−3,0']]) {
    assert.equal(best(5, second).note, `A outra com amostra e Div/h não passa de ${shown} div/h com Refúgio`, String(second));
  }
  assert.equal(best(5, 0.005).note, '99900% acima de B', 'o piso é 0.005: o que aparece como 0,01');
  assert.equal(best(0.005, 0.005).note, '0% acima de B');
  assert.equal(best(1e-6, 1e-7).note, 'A outra com amostra e Div/h não passa de 0,00 div/h com Refúgio', 'as duas abaixo do piso');
  assert.equal(best(-1, -3, -4).note, 'As outras com amostra e Div/h não passam de −3,0 div/h com Refúgio');
  assert.equal(best(1e14, 5, 4).note, 'As outras com amostra e Div/h não passam de +5,0 div/h com Refúgio', 'percentual que não cabe: o valor real');
  // Third strategy with fewer than 5 maps and a high rate: excluded from the message, which only mentions those with a sample.
  const few = row('C', 20, { runs: 3 });
  assert.equal(note(row('A', 5), row('B', 0), few), 'A outra com amostra e Div/h não passa de 0,00 div/h com Refúgio');
  assert.equal(note(row('A', 5), few), 'Única estratégia com amostra');
  assert.equal(note(row('A', 5), row('B', null)), 'A outra com amostra ainda não tem Div/h', 'amostra sem taxa não é "única"');
  assert.equal(note(row('A', 5), row('B', null), row('C', null), few), 'As outras com amostra ainda não têm Div/h');
  assert.equal(note(row('A', 5), row('B', 0, { div_per_hour_map: 9 })), 'A outra com amostra e Div/h não passa de 0,00 div/h com Refúgio');
  assert.equal(note(row('A', 5), row('B', null, { div_per_hour_map: 0 })), 'A outra com amostra e Div/h não passa de 0,00 div/h em mapa');
  assert.equal(best(5).note, 'Única estratégia com amostra');
  assert.deepEqual([leadPercent(0.00499, 0.005), leadPercent(0.005, 0.00499), leadPercent(0.01, 0.005)], [null, null, 100]);
  assert.equal(best(Infinity, 4).name, 'B', 'taxa que não dá para escrever não é coroada');
  assert.equal(best(1e300, 4).name, 'B');
  assert.equal(leadPercent(1e14, 0.005), null, 'nem notação exponencial');
  assert.equal(decision({ div_per_hour_real: NaN, div_per_hour_map: 3 }), 3);
  assert.equal(decision({ div_per_hour_real: 2, div_per_hour_map: Infinity }), 2);
  assert.equal(decision({}), null);
  assert.deepEqual([spanOf(0, 5.55e-17), spanOf(0, 0), spanOf(-2, 6)], [1, 1, 8], 'resto de soma não vira a escala inteira');
  assert.equal(missingText(8), 'Faltam 0 mapas (8 de 5)', 'nunca negativo');
  assert.equal(verdicts({ overall: { runs: 9, p25: 1, p50: Infinity, p75: 2 } }).typical, false);
});

test('a frase do veredito fala só das estratégias com amostra e Div/h na tela, e nenhuma delas a desmente', async () => {
  const { verdicts } = await import('../overlay/src/dashboard/stats.js');
  const row = (profile_name, runs, rate, seconds) => ({ profile_name, runs, div_per_hour_real: rate, div_per_hour_map: rate, real_seconds: seconds, map_seconds: seconds });
  // The group named by the message, computed by hand: 5 or more maps and 5 or more minutes of map time, excluding the winner.
  const named = (rows, name) => rows.filter((x) => x.profile_name !== name && x.runs >= 5 && x.real_seconds >= 300).map((x) => x.div_per_hour_real);
  const nova = row('Nova', 4, 30, 900); // the table shows +30.0, but it has no sample
  const curta = row('Curta', 8, 40, 200); // it has a sample, and the table hides the rate
  const [e1, e2, e3] = [row('E1', 8, -0.5, 900), row('E2', 8, -5, 900), row('E3', 5, -7, 300)];
  for (const [rows, start, top] of [
    [[e1, e2, nova], 'A outra com amostra e Div/h não passa de', '−5,0'],
    [[nova, e2, e1], 'A outra com amostra e Div/h não passa de', '−5,0'],
    [[curta, e1, e2, nova], 'A outra com amostra e Div/h não passa de', '−5,0'],
    [[e3, e1, nova, e2], 'As outras com amostra e Div/h não passam de', '−5,0'],
  ]) {
    const { name, note } = verdicts({ strategies: rows }).best;
    const rates = named(rows, name);
    assert.deepEqual([name, note], ['E1', `${start} ${top} div/h com Refúgio`]);
    assert.equal(note.startsWith('A outra '), rates.length === 1, 'o plural é o do conjunto');
    const said = Number(/de ([−\d,]+) div/.exec(note)[1].replace('−', '-').replace(',', '.'));
    assert.equal(Math.max(...rates), said, 'nenhuma das nomeadas passa do valor, e uma delas tem esse valor');
  }
  assert.equal(verdicts({ strategies: [e1, nova] }).best.note, 'Única estratégia com amostra');
  assert.equal(verdicts({ strategies: [e1, curta, nova] }).best.note, 'A outra com amostra ainda não tem Div/h');
});

test('fatias do loot: total que é só resto ou negativo não divide', async () => {
  const { distribution } = await import('../overlay/src/dashboard/categories.js');
  const item = (category, total) => ({ category, total });
  assert.deepEqual(distribution([item('Currency', 3), item('Currency', 1)]).map((g) => g.share), [1]);
  assert.deepEqual(distribution([item('Currency', 2), item('Outra', -5)]).map((g) => g.share), [0]);
});

test('legenda dos selos: uma frase por nível, com a mesma marca que o número leva e os motivos que o motor usa', async () => {
  const { legend, prefixOf, suffixOf } = await import('../overlay/src/confidence.js');
  const [firm, approx, unknown] = legend();
  assert.equal(legend().length, 3);
  assert.deepEqual([prefixOf({ level: 'firm' }), suffixOf({ level: 'firm' }), firm[0]], ['', '', 'Sem marca']);
  assert.ok(approx[0].startsWith(`${prefixOf({ level: 'approx' })} antes`));
  assert.ok(unknown[0].startsWith(`${suffixOf({ level: 'unknown' })} depois`));
  assert.deepEqual([firm, approx, unknown].map(([, text]) => /lucro (firme|estimado|incompleto)/.exec(text)[1]), ['firme', 'estimado', 'incompleto']);
  for (const reason of [/sem preço/, /sem nome/, /preço incerto/, /\bbase antiga ou liga não confirmada\.$/]) assert.match(approx[1], reason);
  const half = /mais da metade do loot sem preço/; // the more-than-half rule (truediv/confidence.py) applies to ?
  assert.match(unknown[1], half);
  for (const [, text] of [firm, approx]) assert.doesNotMatch(text, half);
});

test('period loot preserves the confirmation action per item, league, and recorded price', () => {
  const a = { league: 'League A', unit: 2, confirmed: true, started_at: AT, seed: 1 };
  const b = { league: 'League B', unit: 2, confirmed: false, started_at: AT, seed: 2 };
  const first = row('chaos', 1, 2, { reason: null, price_reliability: [a] });
  const second = row('chaos', 1, 2, { reason: 'wide_range', price_reliability: [b] });
  const [chaos, rune] = mergeLoot([{ loot: [first, row('rune', 1, null)] }, { loot: [second] }]);
  assert.deepEqual(chaos.price_reliability, [a, b]);
  assert.equal(chaos.reason, 'wide_range');
  assert.deepEqual(rune.price_reliability, []);
  assert.equal(mergeLoot([{ loot: [first, first] }])[0].price_reliability.length, 1);
});
