// Div/h and the badge in the UI: the rules (coverage.js, rates.js) and the engine contract. tools/coverage_test.mjs imports it,
// so it runs in `npm test`.
// The sample comes from the real engine and the expected result from the calculation by hand in tests/rate_oracle.py (tests/test_screen_contract.py).
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { REASONS } from '../overlay/src/confidence.js';
import { coverageNote, mapRate, rateBlocked, rateTotals, ratePartial, rateUnknown, rateWaiting } from '../overlay/src/coverage.js';
import { perTime } from '../overlay/src/format.js';
import { markedRate, provisionalRate, RATE_FIRM_SECONDS, RATE_MIN_SECONDS } from '../overlay/src/rates.js';
import { Motor, near, screen } from './history_kit.mjs';

const run = (state, profit, seconds) => ({ state, profit_divine: profit, seconds });
const marked = (level, ...args) => ({ ...run(...args), confidence: { level } });
const NO_RATE = { profit: 0, seconds: 0, confirmed: 0, partial: 0, waiting: 0, counted: 0, left_out: 0, level: null };

test('Div/h deixa de fora só o mapa "?" e o que espera a volta: lucro e tempo dos mesmos mapas', () => {
  const runs = [run('confirmed', 6, 600), run('partial', 9, 600), run('waiting', -1, 300), run('confirmed', 6, 600)];
  assert.deepEqual(rateTotals(runs), { ...NO_RATE, profit: 12, seconds: 1200, confirmed: 2, partial: 1, waiting: 1, counted: 2, left_out: 1, level: 'firm' });
  // The map that was read with more than half its loot unpriced is confirmed and marked "?": its 50 min used to depress the rate.
  const unknown = marked('unknown', 'confirmed', -0.3, 3000);
  assert.deepEqual(rateTotals([...runs, unknown]), { ...rateTotals(runs), confirmed: 3, left_out: 2 });
  assert.deepEqual(rateTotals([unknown]), { ...NO_RATE, confirmed: 1, left_out: 1 });
  assert.deepEqual(rateTotals([]), NO_RATE);
});

test('o mapa "~" entra na taxa e a marca; o "?" e o que espera a volta não marcam', () => {
  const firm = marked('firm', 'confirmed', 1, 600);
  const approx = marked('approx', 'confirmed', 2, 600);
  const out = [marked('unknown', 'confirmed', 9, 60), marked('unknown', 'partial', 9, 60), marked('approx', 'waiting', -1, 60)];
  assert.equal(rateTotals([firm, ...out]).level, 'firm');
  assert.equal(rateTotals([firm, approx, ...out]).level, 'approx');
  assert.equal(rateTotals([approx, firm]).level, 'approx');
  assert.equal(rateTotals(out).level, null);
  assert.equal(rateTotals([firm], { level: 'approx' }).level, 'approx', 'o que o motor já contou também marca');
  assert.equal(rateTotals([approx, firm]).profit, 3);
});

test('Div/h de um mapa só: o mesmo na tabela, no overlay e na barra mínima', () => {
  assert.deepEqual(mapRate(marked('firm', 'confirmed', 2, 600)), { value: 12, level: 'firm', blocked: '' });
  assert.deepEqual(mapRate(marked('approx', 'confirmed', -2, 600)), { value: -12, level: 'approx', blocked: '' });
  assert.deepEqual(mapRate(run('confirmed', 2, 600)), { value: 12, level: 'firm', blocked: '' });
  assert.deepEqual(mapRate(marked('firm', 'confirmed', 2, 59.9)), { value: null, level: 'firm', blocked: '' });
  assert.deepEqual(mapRate(marked('unknown', 'confirmed', 2, 600)), { value: null, level: null, blocked: rateUnknown() });
  assert.deepEqual(mapRate(marked('unknown', 'partial', 2, 600)), { value: null, level: null, blocked: ratePartial() });
  assert.deepEqual(mapRate(marked('approx', 'waiting', 2, 600)), { value: null, level: null, blocked: rateWaiting() });
});

test('taxa com algum mapa "~" sai marcada; pouco tempo continua valendo primeiro', () => {
  assert.deepEqual(markedRate(12, 900), provisionalRate(12, 900));
  assert.deepEqual([markedRate(12, 900).text, markedRate(12, 900).state], ['+12,0', 'firm']);
  assert.deepEqual([markedRate(12, 900, 'firm').text, markedRate(12, 900, null).text], ['+12,0', '+12,0']);
  const approx = markedRate(-12, 900, 'approx');
  assert.deepEqual([approx.text, approx.state], ['~\u221212,0', 'approx']);
  assert.match(approx.title, /estimado/);
  assert.deepEqual([markedRate(12, 599, 'approx').text, markedRate(12, 599, 'approx').state], ['~+12,0', 'provisional']);
  assert.equal(markedRate(12, 299, 'approx').text, '—');
  assert.equal(markedRate(null, 900, 'approx').text, '—');
});

test('mapa "?" lido fica fora do Div/h e diz o motivo; o "~" não', () => {
  assert.equal(rateBlocked(marked('unknown', 'confirmed', 1, 600)), rateUnknown());
  assert.equal(rateBlocked(marked('approx', 'confirmed', 1, 600)), '');
});

const sample = JSON.parse(readFileSync(new URL('../tests/fixtures/history_totals.json', import.meta.url), 'utf8'));
// The same rate, or both rates absent (null = no rate, never 0).
function sameRate(found, expected, text) {
  if (expected === null) assert.equal(found, null, `${text}: ${found} no lugar de nada`);
  else assert.ok(found !== null && Math.abs(found - expected) <= 1e-9 * Math.max(1, Math.abs(expected)), `${text}: ${found} em vez de ${expected}`);
}
const BLOCKED = { waiting: rateWaiting(), partial: ratePartial(), unknown: rateUnknown() };

test('contrato com o motor: o Div/h do período sai dos mesmos mapas, com a mesma marca e a mesma contagem', (t) => {
  for (const { name, choice, range, messages, rate } of sample.scenes) {
    const view = screen(t, { choice, range });
    view.feed(...messages);
    const totals = view.history.totals.value;
    near(totals.coverage.profit, rate.profit, `${name}: lucro`);
    near(totals.rateSeconds, rate.seconds, `${name}: tempo`);
    sameRate(totals.perHour, rate.rate_map, `${name}: Div/h`);
    assert.deepEqual([totals.coverage.counted, totals.leftOut, totals.rateLevel], [rate.counted, rate.left_out, rate.level], name);
    const shown = markedRate(totals.perHour, totals.rateSeconds, totals.rateLevel);
    if (rate.rate_map !== null && rate.seconds >= 600) assert.equal(shown.text.startsWith('~'), rate.level === 'approx', `${name}: ${shown.text}`);
    if (rate.rate_map === null) assert.equal(shown.text, '—', name);
    const note = coverageNote(totals.coverage);
    assert.equal(note === null, rate.left_out === 0 && totals.coverage.waiting === 0, `${name}: aviso`);
    if (rate.left_out) assert.match(note.title, new RegExp(`${rate.left_out} com lucro incompleto`), name);
  }
});

test('contrato com o motor: o Div/h e o selo de cada mapa da lista são os da conta à mão', (t) => {
  let seen = 0;
  for (const { name, choice, range, messages, maps } of sample.scenes) {
    const view = screen(t, { choice, range });
    view.feed(...messages);
    const expected = new Map(maps.map((map) => [map.key, map]));
    for (const row of view.history.runs.value) {
      const map = expected.get(`${row.started_at}|${row.seed}`);
      const shown = mapRate(row);
      sameRate(shown.value, map.value, `${name}: ${map.key}`);
      assert.deepEqual([shown.level, shown.blocked], [map.level, BLOCKED[map.blocked] ?? ''], `${name}: ${map.key}`);
      assert.equal(rateBlocked(row), shown.blocked);
      if (map.confidence) assert.equal(row.confidence.level, map.confidence, `${name}: selo de ${map.key}`);
      seen += 1;
    }
  }
  assert.ok(seen > 50);
});

test('contrato com o motor: overlay e Div/h com Hideout da sessão ativa', (t) => {
  let seen = 0;
  for (const { name, choice, range, messages, session, rate, stale } of sample.scenes) {
    if (stale) continue; // the last `state` predates what the expected result describes
    const { session: live, stats } = messages.filter((message) => message.type === 'state').at(-1);
    sameRate(perTime(live.rate_divine, live.rate_map_seconds), session.rate_map, `${name}: overlay`);
    sameRate(stats.session.div_per_hour_map, session.rate_map, `${name}: stats em mapa`);
    sameRate(stats.session.div_per_hour_real, session.rate_real, `${name}: stats com Hideout`);
    for (const found of [live, stats.session]) {
      assert.deepEqual([found.rate_level, found.coverage.counted, found.coverage.left_out], [session.level, session.counted, session.left_out], name);
    }
    if (choice !== 'active' || range !== 'all') continue;
    const view = screen(t, { choice, range, whole: true });
    view.feed(...messages);
    const totals = view.history.totals.value;
    sameRate(totals.realPerHour, rate.rate_real, `${name}: Div/h com Hideout`);
    near(totals.realRateSeconds, rate.real_seconds, `${name}: tempo dele`);
    assert.equal(totals.realRateLevel, rate.level, `${name}: marca dele`);
    seen += 1;
  }
  assert.ok(seen >= 5);
});

test('Div/h com Hideout: a taxa que o motor diz que não existe não é refeita com outro tempo', (t) => {
  const motor = new Motor().session(1).add(1);
  const view = screen(t, { whole: true });
  const session = { rate_divine: 5, rate_real_seconds: 600, rate_level: 'firm', session_seconds: 600 };
  const none = { div_per_hour_real: null, seconds: 30, rate_real_seconds: 30, rate_level: 'firm' };
  view.feed({ ...motor.state(), session, stats: { session: none } }, motor.history());
  assert.equal(view.history.totals.value.realPerHour, null);
  assert.equal(view.history.totals.value.realRateSeconds, 30);
  view.feed({ ...motor.state(), session, stats: {} });
  assert.equal(view.history.totals.value.realPerHour, 30, 'sem stats.session, a conta é a da sessão');
  assert.equal(view.history.totals.value.realRateSeconds, 600);
  assert.equal(view.history.totals.value.realRateLevel, 'firm');
  view.feed({ ...motor.state(), session: { ...session, rate_level: 'approx' }, stats: {} });
  assert.equal(view.history.totals.value.realRateLevel, 'approx', 'a marca também vem da sessão');
});

test('contrato com o motor: o tempo mínimo da taxa é o mesmo, e 60 s exatos bastam', () => {
  for (const [profit, seconds, expected] of sample.per_hour) sameRate(perTime(profit, seconds), expected, `${profit} em ${seconds} s`);
  assert.equal(perTime(1, 60), 60);
  assert.equal(perTime(1, 59.999), null);
});

test('contrato com o motor: a taxa que o recibo compara é a que a tela mostra', () => {
  assert.deepEqual(sample.shown_rate, [RATE_MIN_SECONDS, RATE_FIRM_SECONDS]);
});

test('contrato com o motor: todo motivo do selo tem texto, na mesma ordem', () => {
  assert.deepEqual(Object.keys(REASONS), sample.reasons);
  for (const code of sample.reasons) for (const n of [1, 2]) assert.ok(REASONS[code](n).length > 10, code);
  assert.match(REASONS.mostly_unpriced(1), /Mais da metade do loot sem cotação/);
  assert.match(REASONS.mostly_unpriced(3), /3 mapas/);
});
