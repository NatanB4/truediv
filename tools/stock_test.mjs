// Testes do texto de "estoque para N mapas" (overlay/src/stock.js) e do contrato de formatação, taxa, confiança e
// estatística (format.js, rates.js, confidence.js, dashboard/stats.js). Rodar: node --test tools/stock_test.mjs
import assert from 'node:assert/strict';
import { test } from 'node:test';
import * as confidence from '../overlay/src/confidence.js';
import * as stats from '../overlay/src/dashboard/stats.js';
import * as format from '../overlay/src/format.js';
import { stockRows, stockView } from '../overlay/src/stock.js';
import { provisionalRate } from '../overlay/src/rates.js';
import './map_drops_checks.mjs'; // os mapas de fora da tabela de drops rodam junto

const items = [
  { id: 'breach-tablet', name: 'Breach Tablet', need: 1, have: 3, maps: 3 },
  { id: 'crisis', name: 'Ancient Crisis Fragment', need: 2, have: 9, maps: 4 },
];
const stock = (extra) => ({
  profile: 'Breach',
  maps: 3,
  short: ['Breach Tablet'],
  items,
  unchecked: ['Waystone T15'],
  ...extra,
});

test('mostra quantos mapas e o item que acaba primeiro', () => {
  const view = stockView(stock());
  assert.equal(view.text, 'Dá para 3 mapas · depois falta Breach Tablet');
  assert.equal(view.short, 'Dá para 3 mapas');
  assert.equal(view.tone, 'good');
  assert.match(view.detail, /Não conferido \(fora do catálogo\): Waystone T15/);
});

test('um mapa só fica em alerta; estoque zero diz o que falta', () => {
  assert.equal(stockView(stock({ maps: 1 })).text, 'Dá para 1 mapa · depois falta Breach Tablet');
  assert.equal(stockView(stock({ maps: 1 })).tone, 'warn');
  const empty = stockView(stock({ maps: 0, short: ['Breach Tablet', 'Ancient Crisis Fragment'] }));
  assert.equal(empty.text, 'Sem estoque para outro mapa · falta Breach Tablet e mais 1');
  assert.equal(empty.tone, 'bad');
  const many = stockView(stock({ maps: 0, short: ['A', 'B', 'C'] }));
  assert.equal(many.short, 'Falta A e mais 2');
});

test('leitura parcial ou velha não mostra número', () => {
  const view = stockView(stock({ maps: null, short: [] }));
  assert.doesNotMatch(view.text, /\d/);
  assert.equal(view.tone, 'quiet');
  assert.ok(stockRows(stock({ maps: null })).every((row) => row.have === null && row.maps === null));
});

test('sem estratégia com item de catálogo não mostra nada', () => {
  assert.equal(stockView(null), null);
  assert.equal(stockView({ items: [] }), null);
  assert.deepEqual(stockRows(null), []);
});

test('linhas da dashboard marcam o item que limita', () => {
  const rows = stockRows(stock());
  assert.deepEqual(
    rows.map((r) => [r.name, r.have, r.maps, r.limiting]),
    [
      ['Breach Tablet', 3, 3, true],
      ['Ancient Crisis Fragment', 9, 4, false],
    ],
  );
});

// ---- Contrato dos números na tela: format.js, rates.js, confidence.js e dashboard/stats.js ----
const MINUS = '−';
const toNumber = (text) => Number(text.replace(MINUS, '-').replace('+', '').replace(',', '.'));
const decimals = (text) => (text.split(',')[1] || '').length;

test('div: casas por faixa, simétrico e sem esconder valor pequeno', () => {
  for (const [value, text] of [
    [0, '0,00'],
    [null, '0,00'],
    [1, '1,00'],
    [9.99, '9,99'],
    [10, '10,0'],
    [99.9, '99,9'],
    [100, '100'],
    [1234.4, '1234'],
  ]) {
    assert.equal(format.div(value), text, `${value}`);
  }
  assert.deepEqual([format.div(0.0025), format.div(0.1), format.div(0.05), format.div(0.000001)], ['0,0025', '0,10', '0,050', '0,000001']);
  for (let e = -6; e < 5; e += 0.01) {
    const value = 10 ** e;
    const text = format.div(value);
    assert.ok(toNumber(text) > 0, `${value} apareceu como zero`);
    assert.ok(Math.abs(toNumber(text) - value) <= 0.5000001 * 10 ** -decimals(text), `${value} virou ${text}`);
    assert.equal(format.div(-value), `-${text}`);
  }
});

test('signed e signedRate: sinal sempre à vista (U+2212), e zero sem sinal', () => {
  assert.deepEqual([15.4, -0.35, 0, null].map(format.signed), ['+15,4', `${MINUS}0,35`, '0,00', '0,00']);
  assert.deepEqual([250.6, 100, 99.94, 1, 0.5, 0.004, -0.004, -2.2, -300].map(format.signedRate), [
    '+251',
    '+100',
    '+99,9',
    '+1,0',
    '+0,50',
    '0,00',
    '0,00',
    `${MINUS}2,2`,
    `${MINUS}300`,
  ]);
  assert.equal(format.signedRate(null), '—');
  for (const f of [format.signed, format.signedRate]) {
    for (const value of [0.006, 0.5, 1, 7.3, 12, 99, 100, 4321]) {
      assert.match(f(value), /^\+/);
      assert.equal(f(-value), f(value).replace('+', MINUS), 'perda e lucro têm o mesmo texto, só muda o sinal');
      assert.ok(Math.abs(toNumber(f(-value)) + value) <= 0.5);
    }
  }
});

test('duration: relógio que volta para os mesmos segundos, sem negativo', () => {
  assert.deepEqual([0, 59, 60, 3599, 3600, 36061].map(format.duration), ['00:00', '00:59', '01:00', '59:59', '1:00:00', '10:01:01']);
  assert.deepEqual([null, undefined, -5, 59.99].map(format.duration), ['00:00', '00:00', '00:00', '00:59']);
  for (let s = 0; s < 90000; s += 37) {
    const back = format
      .duration(s)
      .split(':')
      .reduce((total, part) => total * 60 + Number(part), 0);
    assert.equal(back, s);
  }
});

test('durationWords: unidade escrita, e nunca "60 s" nem "60 min"', () => {
  assert.deepEqual([0, 45, 59.6, 60, 1797, 1800, 3600, 25500].map(format.durationWords), [
    '0 s',
    '45 s',
    '1 min',
    '1 min',
    '29 min 57 s',
    '30 min',
    '1 h 00 min',
    '7 h 05 min',
  ]);
  assert.deepEqual([null, undefined, -5].map(format.durationWords), ['0 s', '0 s', '0 s']);
  for (let s = 0; s < 90000; s += 7) {
    const [, h, min, sec] = format.durationWords(s).match(/^(?:(\d+) h )?(?:(\d+) min)?(?: ?(\d+) s)?$/);
    assert.ok(!(Number(min) >= 60) && !(Number(sec) >= 60), format.durationWords(s));
    const shown = (Number(h) || 0) * 3600 + (Number(min) || 0) * 60 + (Number(sec) || 0);
    assert.ok(Math.abs(shown - s) <= (h ? 30 : 0), `${s}: ${format.durationWords(s)}`);
  }
});

test('taxa por tempo: sem o mínimo de mapa não há número', () => {
  assert.equal(format.perTime(7, 7), null);
  assert.equal(format.perTime(7, format.MIN_RATE_SECONDS - 0.01), null);
  assert.equal(format.perTime(7, undefined), null);
  assert.equal(format.perTime(1, 60), 60);
  assert.equal(format.perTime(-3, 1800), -6);
  assert.equal(format.perTime(6, 120, 60), 3);
  assert.equal(format.rateText(null), '—');
  assert.equal(format.rateText(12.34), format.div(12.34));
});

test('base velha: o aviso diz quais entradas, e some quando não há', () => {
  for (const run of [null, undefined, {}, { entries: 2, stale_entries: [] }]) assert.equal(format.staleText(run), '');
  assert.equal(format.staleText({ entries: 1, stale_entries: [1] }), format.staleBaseline());
  assert.match(format.staleText({ entries: 3, stale_entries: [2] }), /^Entrada 2: base antiga/);
  assert.match(format.staleText({ entries: 3, stale_entries: [1, 3] }), /^Entradas 1, 3: base antiga/);
});

test('hora da cotação: o mesmo instante dá o mesmo texto, no fuso de quem vê', () => {
  for (const bad of ['', null, undefined, 'ontem']) assert.equal(format.quoteTime(bad), 'sem cotação');
  const text = format.quoteTime('2026-11-25T14:32:00+00:00');
  assert.equal(text, format.quoteTime('2026-11-25T11:32:00-03:00'));
  const local = new Date('2026-11-25T14:32:00Z');
  const two = (n) => String(n).padStart(2, '0');
  assert.equal(text, `${two(local.getDate())}/${two(local.getMonth() + 1)} ${two(local.getHours())}:${two(local.getMinutes())}`);
});

test('taxa provisória: sem número abaixo de 5 min, "~" até 10 min, firme depois', () => {
  const at = (seconds, value = 12) => provisionalRate(value, seconds);
  for (const seconds of [0, 299.99, undefined, null, NaN]) assert.deepEqual([at(seconds).state, at(seconds).text], ['none', '—']);
  for (const seconds of [300, 599.99]) assert.deepEqual([at(seconds).state, at(seconds).text], ['provisional', `~${format.signedRate(12)}`]);
  for (const seconds of [600, 90000]) assert.deepEqual([at(seconds).state, at(seconds).text], ['firm', format.signedRate(12)]);
  assert.equal(at(90000, null).state, 'none', 'sem valor não há taxa, por mais tempo que tenha');
  assert.equal(at(600, 0).state, 'firm', 'zero é valor');
  assert.ok(at(0).title && at(300).title && !at(600).title, 'só o que não é firme se explica');
});

const CONF = { level: 'approx', firm_share: 0.5, loot_divine: 4, firm_divine: 2, reasons: [{ code: 'wide_range', count: 1 }] };

test('confiança: cada motivo tem texto, e o desconhecido não some', () => {
  for (const [code, text] of Object.entries(confidence.REASONS)) {
    for (const n of [1, 3]) assert.ok(text(n).length > 10 && !/undefined|NaN/.test(text(n)), code);
  }
  const lines = confidence.reasonLines({
    reasons: [
      { code: 'unpriced', count: 2 },
      { code: 'codigo_novo', count: 1 },
    ],
  });
  assert.match(lines[0], /^2 itens sem cotação/);
  assert.equal(lines[1], 'codigo_novo');
  assert.match(confidence.reasonLines({ reasons: [{ code: 'unpriced', count: 1 }] })[0], /^1 item sem cotação/);
  for (const none of [null, undefined, {}]) assert.deepEqual(confidence.reasonLines(none), []);
});

test('parte firme: nunca maior que a real, e 100% só quando é tudo', () => {
  const percent = (firm_share) => confidence.firmPercent({ firm_share });
  assert.deepEqual([percent(0), percent(1), percent(0.999), percent(0.9999999999999999), percent(0.5)], [0, 100, 99, 99, 50]);
  for (const none of [null, undefined, {}, { firm_share: null }]) assert.equal(confidence.firmPercent(none), null);
  for (let share = 0; share < 1; share += 0.0007) {
    assert.ok(Number.isInteger(percent(share)) && percent(share) <= share * 100 && percent(share) > share * 100 - 1 - 1e-9, `${share}`);
  }
});

test('marca do número: "~" antes do estimado, "?" depois do incompleto, nada no firme', () => {
  const marks = (level) => [confidence.prefixOf({ level }), confidence.suffixOf({ level })];
  assert.deepEqual(
    [marks('firm'), marks('approx'), marks('unknown')],
    [
      ['', ''],
      ['~', ''],
      ['', '?'],
    ],
  );
  assert.deepEqual([confidence.prefixOf(null), confidence.suffixOf(undefined)], ['', '']);
});

test('frase da confiança: nível, parte firme (só fora do firme), motivos e base à mão', () => {
  assert.equal(confidence.confidenceTitle(null), '');
  const text = confidence.confidenceTitle({ ...CONF, manual_base: true }).split('\n');
  assert.equal(text[0], confidence.LEVEL_TEXT.approx);
  assert.match(text[1], /50%/);
  assert.deepEqual([text[2], text.length], [confidence.reasonLines(CONF)[0], 4]);
  const firm = confidence.confidenceTitle({ level: 'firm', firm_share: 1, reasons: [] });
  assert.equal(firm, confidence.LEVEL_TEXT.firm);
});

test('vários mapas: vale o pior nível, e valores e motivos somam em qualquer ordem', () => {
  const firm = { confidence: { level: 'firm', loot_divine: 6, firm_divine: 6, reasons: [] } };
  const approx = { confidence: CONF };
  const unknown = {
    confidence: {
      level: 'unknown',
      loot_divine: 0,
      firm_divine: 0,
      reasons: [
        { code: 'unpriced', count: 2 },
        { code: 'wide_range', count: 4 },
      ],
    },
  };
  const level = (...runs) => confidence.combineConfidence(runs).level;
  assert.deepEqual([level(firm), level(firm, approx), level(approx, unknown, firm), level(unknown, approx)], ['firm', 'approx', 'unknown', 'unknown']);
  const before = JSON.stringify([firm, approx, unknown]);
  const all = confidence.combineConfidence([firm, approx, unknown, { confidence: null }, {}]);
  assert.deepEqual(all, confidence.combineConfidence([unknown, approx, firm]), 'a ordem dos mapas não muda nada');
  assert.deepEqual([all.loot_divine, all.firm_divine, all.firm_share], [10, 8, 0.8]);
  assert.deepEqual(all.maps, { firm: 1, approx: 1, unknown: 1 });
  assert.deepEqual(confidence.combineConfidence([firm, firm, approx, firm]).maps, { firm: 3, approx: 1, unknown: 0 });
  assert.deepEqual(
    new Map(all.reasons.map((r) => [r.code, r.count])),
    new Map([
      ['unpriced', 2],
      ['wide_range', 5],
    ]),
  );
  assert.equal(JSON.stringify([firm, approx, unknown]), before, 'não muda os mapas recebidos');
  assert.equal(confidence.combineConfidence([]), null);
  assert.equal(confidence.combineConfidence([{}, { confidence: null }]), null);
  assert.equal(confidence.combineConfidence([unknown]).firm_share, null, 'sem loot não há parte firme (nunca 0/0)');
});

const row = (name, runs, real, extra = {}) => ({ profile_name: name, runs, div_per_hour_real: real, div_per_hour_map: null, ...extra });
const names = (rows) => rows.map((r) => r.profile_name);

test('amostra mínima: quem tem menos de 5 mapas não é comparado, e o texto diz quantos faltam', () => {
  assert.deepEqual(
    [4, 5, 6, undefined].map((runs) => stats.enough({ runs })),
    [false, true, true, false],
  );
  assert.equal(stats.enough(null), false);
  assert.deepEqual([4, 0, undefined].map(stats.missingText), ['Falta 1 mapa (4 de 5)', 'Faltam 5 mapas (0 de 5)', 'Faltam 5 mapas (0 de 5)']);
});

test('métrica de decisão: Div/h com Hideout, depois em mapa; zero é valor', () => {
  assert.equal(stats.decision({ div_per_hour_real: 0, div_per_hour_map: 9 }), 0);
  assert.equal(stats.decision({ div_per_hour_real: null, div_per_hour_map: 9 }), 9);
  assert.deepEqual([stats.decision({}), stats.decision(null)], [null, null]);
});

test('ranking: com amostra pela Div/h, sem amostra no fim por número de mapas, sem mexer na lista', () => {
  const rows = [row('poucos', 2, 99), row('prejuízo', 9, -1), row('melhor', 8, 12), row('sem taxa', 30, null), row('quase', 4, 50), row('zero', 5, 0)];
  const before = names(rows);
  assert.deepEqual(names(stats.rankStrategies(rows)), ['melhor', 'zero', 'prejuízo', 'sem taxa', 'quase', 'poucos']);
  assert.deepEqual(names(rows), before);
  assert.deepEqual(names(stats.rankStrategies([...rows].reverse())), names(stats.rankStrategies(rows)));
  assert.deepEqual([stats.rankStrategies(null), stats.rankStrategies([])], [[], []]);
});

test('grupos: mapa × nível separados, o melhor grupo primeiro e nenhuma linha perdida', () => {
  const at = (area, level, name, runs, real) => ({ ...row(name, runs, real), area, area_name: `Mapa ${area}`, area_level: level });
  const rows = [at('a', 79, 'x', 6, 3), at('b', 79, 'y', 6, 9), at('a', 80, 'z', 6, 5), at('a', 79, 'w', 6, 8), at('c', null, 'v', 1, 99)];
  const groups = stats.groupByMap(rows);
  assert.deepEqual(
    groups.map((g) => [g.name, g.level, names(g.rows)]),
    [
      ['Mapa b', 79, ['y']],
      ['Mapa a', 79, ['w', 'x']],
      ['Mapa a', 80, ['z']],
      ['Mapa c', null, ['v']],
    ],
  );
  assert.equal(groups.flatMap((g) => g.rows).length, rows.length);
  assert.equal(new Set(groups.map((g) => g.area)).size, groups.length, 'chave única por grupo');
  assert.deepEqual(stats.groupByMap(null), []);
});

test('jackpot: vale o instante, não o texto do ISO; data inválida não casa com nada', () => {
  const moments = stats.jackpotMoments({ by_map: [{ jackpot_runs: ['2026-11-25T14:00:00+00:00', 'lixo'] }, {}] });
  assert.ok(stats.isJackpot(moments, { started_at: '2026-11-25T11:00:00-03:00' }));
  assert.ok(!stats.isJackpot(moments, { started_at: '2026-11-25T14:00:01+00:00' }));
  for (const started_at of ['lixo', undefined, '']) assert.ok(!stats.isJackpot(moments, { started_at }));
  for (const none of [null, undefined, {}]) assert.equal(stats.jackpotMoments(none).size, 0);
});

test('vereditos: só com amostra, com o aviso de amostra pequena, vantagem e ruído', () => {
  const none = stats.verdicts(null);
  assert.ok(!none.best && !none.map && !none.typical);
  const few = stats.verdicts({ strategies: [row('poucos', 4, 99)], by_map: [row('poucos', 4, 99)], overall: { runs: 4, p50: 1, p25: 0, p75: 2 } });
  assert.ok(!few.best && !few.map && !few.typical, 'menos de 5 mapas não decide nada');

  const noise = { status: 'noise', maps_needed: 14 };
  const full = stats.verdicts({
    strategies: [row('b', 20, 10), row('a', 9, 15), row('poucos', 2, 99)],
    by_map: [{ ...row(null, 6, 7), area: 'm', area_name: 'Savana', area_level: 79 }],
    overall: { runs: 29, p50: 0, p25: -1, p75: 2 },
    noise,
  });
  assert.deepEqual([full.best.name, full.best.value, full.best.small, full.best.uncertain], ['a', 15, true, true]);
  assert.equal(full.best.note, '50% acima de b');
  assert.deepEqual([full.map.name, full.map.strategy, full.map.level, full.map.uncertain], ['Savana', stats.noStrategy(), 79, false]);
  assert.deepEqual(full.typical, { value: 0, low: -1, high: 2 }, 'mediana zero é resultado, não falta de dado');
  const firm = stats.verdicts({ strategies: [row('b', 10, 10), row('c', 10, -3)], noise: { status: 'decided' } }).best;
  assert.deepEqual([firm.small, firm.uncertain, firm.note], [false, false, 'A outra com amostra e Div/h não passa de −3,0 div/h com Hideout'], 'vantagem sobre prejuízo não vira porcentagem');
});

test('ruído: o texto diz quantos mapas faltam', () => {
  assert.match(stats.noiseText(null), /medianas empatadas/);
  assert.match(stats.noiseText({ maps_needed: 1 }), /faltam ~1 mapa\)/);
  assert.match(stats.noiseText({ maps_needed: 14 }), /faltam ~14 mapas\)/);
  assert.match(stats.noiseText({ maps_needed: 900, over_limit: true }), /mais de 500 mapas/);
  assert.deepEqual([{ status: 'noise' }, { status: 'decided' }, null].map(stats.isNoise), [true, false, false]);
});

test('eixo: marcas em ordem, igualmente espaçadas, dentro da faixa e com o zero', () => {
  let seed = 1;
  const random = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  for (let i = 0; i < 5000; i += 1) {
    const size = 10 ** (random() * 6 - 2);
    const [lo, hi] = [-random() * size * (i % 3 ? 1 : 0), random() * size * (i % 5 ? 1 : 0)];
    if (hi - lo < 1e-2) continue;
    const ticks = stats.axisTicks(lo, hi);
    assert.ok(ticks.length >= 1 && ticks.length <= 6, `${lo}..${hi}: ${ticks.length} marcas`);
    assert.ok(
      ticks.some((t) => t === 0),
      `${lo}..${hi} sem o zero`,
    );
    assert.ok(
      ticks.every((t) => t >= lo - 1e-5 && t <= hi + 1e-5),
      `${lo}..${hi}: ${ticks}`,
    );
    const gaps = ticks.slice(1).map((t, k) => t - ticks[k]);
    assert.ok(
      gaps.every((g) => g > 0 && Math.abs(g - gaps[0]) < 2e-5 * Math.max(1, gaps[0])),
      `${lo}..${hi}: ${ticks}`,
    );
  }
  assert.deepEqual(stats.axisTicks(0, 10), [0, 2.5, 5, 7.5, 10]);
});

test('rótulos: sem valor é "—" ou "?", e zero continua sendo zero', () => {
  assert.deepEqual([null, undefined, 0, 0.5, 1].map(stats.percent), ['—', '—', '0%', '50%', '100%']);
  assert.deepEqual([stats.rateLabel(null), stats.rateLabel(0), stats.rateLabel(12)], ['—', '0,00 div/h', '+12,0 div/h']);
  assert.deepEqual([null, undefined, 79].map(stats.levelText), ['nível ?', 'nível ?', 'nível 79']);
  assert.deepEqual([stats.strategyName({ profile_name: 'x' }), stats.strategyName({}), stats.strategyName(null)], ['x', stats.noStrategy(), stats.noStrategy()]);
});
