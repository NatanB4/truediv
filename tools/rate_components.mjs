// Div/h in the real components (cards, table, overlay, minimal bar, receipt, and stats): minimum time and the "~" mark
// come from the maps included in the calculation, and a "?" map has no rate. Messages are from the real engine and expectations are calculated by hand
// (tests/fixtures/history_totals.json, the sample from tools/rate_contract.mjs). Imported by tools/dashboard_interactions_test.mjs.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { before, test } from 'node:test';
import { legendLabel } from '../overlay/src/confidence.js';
import { ratePartial, rateUnknown, rateWaiting } from '../overlay/src/coverage.js';
import { decision, decisionRate, glossary, levelNoise, mapNoise, rankStrategies, rowRate, strategyNoise, verdicts } from '../overlay/src/dashboard/stats.js';
import { signedRate } from '../overlay/src/format.js';
import { biggestLeak, gainText } from '../overlay/src/dashboard/timeSplit.js';
import { tooShort, mapRateText } from '../overlay/src/rates.js';
import { Motor, screen } from './history_kit.mjs';
import { renderer } from './render_kit.mjs';

let draw;
before(async () => {
  draw = await renderer({
    KpiCards: 'dashboard/KpiCards.vue',
    MapLog: 'dashboard/MapLog.vue',
    SessionReceipt: 'dashboard/SessionReceipt.vue',
    StatsView: 'dashboard/StatsView.vue',
    LeagueTabs: 'dashboard/LeagueTabs.vue',
    OverlayStats: 'components/OverlayStats.vue',
    MinimalBar: 'components/MinimalBar.vue',
  });
});

const { scenes } = JSON.parse(readFileSync(new URL('../tests/fixtures/history_totals.json', import.meta.url), 'utf8'));
// How the rate should appear: without a map in the calculation or with less than 5 min, "—"; up to 10 min or with any "~" map, "~".
const expected = (value, seconds, level) =>
  value === null || seconds < 300 ? '—' : `${seconds < 600 || level === 'approx' ? '~' : ''}${signedRate(value)}`;
const BLOCKED = { waiting: rateWaiting(), partial: ratePartial(), unknown: rateUnknown() };
const pick = (text, pattern) => text.match(pattern)?.[1] ?? `não achei ${pattern} em: ${text}`;

// Table buttons that represent maps (the first one in the header opens the badge legend).
const rowsIn = (html) => html.split('<button').slice(1).filter((piece) => !piece.includes(legendLabel()));

const card = (text) => [pick(text, /Div\/h em mapa (\S+) div\/h/), pick(text, /Div\/h com Refúgio (\S+)/)];

test('cartões: o Div/h do período e o com Hideout, com o tempo e a marca dos mapas da conta', async (t) => {
  for (const { name, choice, range, messages, rate, stale } of scenes) {
    const whole = choice === 'active' && range === 'all' && !stale;
    const view = screen(t, { choice, range, whole });
    view.feed(...messages);
    const { text } = await draw('KpiCards', { totals: view.history.totals.value, inSession: whole, confidence: view.history.confidence.value });
    assert.equal(card(text)[0], expected(rate.rate_map, rate.seconds, rate.level), name);
    if (whole) assert.equal(card(text)[1], expected(rate.rate_real, rate.real_seconds, rate.level), name);
  }
});

test('cartões: só um mapa esperando a volta não diz "Lucro firme" nem leva marca; a dúvida dele aparece', async (t) => {
  const shown = async (motor) => {
    const view = screen(t);
    view.feed(motor.state(), motor.history());
    const { text } = await draw('KpiCards', { totals: view.history.totals.value, inSession: false, confidence: view.history.confidence.value });
    return { firm: /firme/i.test(text), text };
  };
  const only = (level) => new Motor().session(1).enter(level);
  const none = await shown(only('firm'));
  assert.equal(none.firm, false, none.text);
  assert.doesNotMatch(none.text, /[~?]/, none.text);
  assert.equal((await shown(only('firm').back(3))).firm, true);
  assert.match((await shown(only('approx'))).text, /1 mapa a conferir/);
  const doubt = await shown(only('unknown').back(3).again());
  assert.match(doubt.text, /1 mapa a conferir/);
  assert.match(doubt.text, /\+2,88 \?/, doubt.text);
});

test('cartões: 5 h de sessão não firmam a taxa de um mapa de 2 min, e a marca de cada taxa é a dela', async () => {
  const totals = { perHour: 60, rateSeconds: 120, rateLevel: 'firm', realPerHour: 50, realRateSeconds: 140, realRateLevel: 'firm', sessionSeconds: 18000 };
  const shown = async (over) => card((await draw('KpiCards', { totals: { ...totals, ...over }, inSession: true, confidence: { level: 'firm', reasons: [] } })).text);
  assert.deepEqual(await shown({}), ['—', '—']);
  assert.deepEqual(await shown({ rateSeconds: 900, realRateSeconds: 900, rateLevel: 'approx' }), ['~+60,0', '+50,0']);
  assert.deepEqual(await shown({ rateSeconds: 900, realRateSeconds: 900, realRateLevel: 'approx' }), ['+60,0', '~+50,0']);
});

test('tabela: a taxa de cada mapa e, quando não existe, o motivo', async (t) => {
  let seen = 0;
  for (const { name, choice, range, messages, maps } of scenes) {
    const view = screen(t, { choice, range });
    view.feed(...messages);
    const rows = view.history.runs.value;
    const { html } = await draw('MapLog', { runs: rows, range: 'all', total: rows.length });
    const drawn = rowsIn(html).slice(0, Math.min(12, rows.length));
    for (const [index, piece] of drawn.entries()) {
      const run = rows[index];
      const map = maps.find(({ key }) => key === `${run.started_at}|${run.seed}`);
      const cells = piece.replace(/<!--.*?-->/gs, '').replace(/<[^>]+>/g, ' ').trim().split(/\s+/);
      assert.equal(cells.at(-2), expected(map.value, run.seconds, map.level), `${name}: ${map.key} em ${cells.join(' ')}`);
      if (map.blocked) assert.ok(piece.includes(`title="${BLOCKED[map.blocked]}"`), `${name}: motivo de ${map.key}`);
      seen += 1;
    }
  }
  assert.ok(seen > 50, `só ${seen} linhas`);
});

test('overlay e barra mínima: a taxa do mapa é a da tabela (o "?" não tem), e a da sessão não usa a confiança da sessão', async () => {
  const seen = new Set();
  for (const { name, messages, maps, session, stale } of scenes) {
    const state = messages.filter((message) => message.type === 'state').at(-1);
    if (stale) continue;
    for (const run of [state.current, ...state.runs].filter(Boolean)) {
      const map = maps.find(({ key }) => key === `${run.started_at}|${run.seed}`);
      if (!map) continue;
      const want = expected(map.value, run.seconds, map.level);
      // deliberately incorrect confidence: the session rate only checks `rate_level`
      const sessionConfidence = { level: session.level === 'approx' ? 'firm' : 'approx', reasons: [] };
      const overlay = await draw('OverlayStats', { run, session: { ...state.session, runs: 3 }, extended: true, sessionConfidence });
      assert.equal(pick(overlay.text, /div (\S+) div\/h Sessão/), want, `${name}: overlay, ${map.key}`);
      assert.equal(pick(overlay.text, /Sessão: (.+?) div\/h/), expected(session.rate_map, state.session.rate_map_seconds, session.level), `${name}: sessão`);
      const bar = await draw('MinimalBar', { run, location: 'map' });
      assert.equal(pick(bar.text, /(\S+) \/h/), want, `${name}: barra, ${map.key}`);
      if (map.blocked && map.blocked !== 'waiting') for (const { html } of [overlay, bar]) assert.ok(html.includes(BLOCKED[map.blocked]), `${name}: motivo`);
      seen.add(map.blocked || map.level);
    }
  }
  assert.deepEqual([...seen].sort(), ['approx', 'firm', 'partial', 'unknown', 'waiting']);
});

test('tabela: mapa "?" lido, "~" e firme, um de cada', async () => {
  const run = (number, level, state = 'confirmed') => ({ number, seed: number, started_at: null, name: 'M', state, seconds: 900, profit_divine: 5, loot_divine: 5, cost_divine: 0, entries: 1, loot: [], confidence: { level, reasons: [] } });
  const { html } = await draw('MapLog', { runs: [run(1, 'unknown'), run(2, 'approx'), run(3, 'firm'), run(4, 'firm', 'waiting')], range: 'all', total: 4 });
  const rows = rowsIn(html).slice(0, 4).map((piece) => piece.replace(/<!--.*?-->/gs, '').replace(/<[^>]+>/g, ' ').trim().split(/\s+/).at(-2));
  assert.deepEqual(rows, ['—', '~+20,0', '+20,0', '—']);
  assert.equal(mapRateText(run(3, 'firm'), 7.5).text, '+7,5', 'a animação mostra o número do caminho, com a marca do mapa');
  assert.equal(mapRateText(run(2, 'approx'), 7.5).text, '~+7,5');
});

test('overlay: durante a revelação, a taxa do mapa e a da sessão são as de antes dela', async () => {
  const run = { number: 1, state: 'confirmed', profit_divine: 9, seconds: 900, loot: [], confidence: { level: 'unknown', reasons: [] } };
  const session = { runs: 2, rate_divine: 9, rate_map_seconds: 900, rate_level: 'approx' };
  const rateSnapshot = { run: { ...run, profit_divine: 5, confidence: { level: 'approx', reasons: [] } }, session: { ...session, rate_divine: 4, rate_level: 'firm' } };
  const { text } = await draw('OverlayStats', { run, session, rateSnapshot, extended: true });
  assert.deepEqual([pick(text, /div (\S+) div\/h Sessão/), pick(text, /Sessão: (\S+) div\/h/)], ['~+20,0', '+16,0']);
  assert.equal(pick((await draw('MinimalBar', { run, rateSnapshot, location: 'map' })).text, /(\S+) \/h/), '~+20,0');
  assert.equal(pick((await draw('MinimalBar', { run: { ...run, state: 'waiting' }, rateSnapshot, location: 'map' })).text, /(\S+) \/h/), '—', 'esperando a volta');
  const waiting = await draw('OverlayStats', { run: { ...run, state: 'waiting' }, session, rateSnapshot, extended: true });
  assert.equal(pick(waiting.text, /div (\S+) div\/h Sessão/), '—');
  const none = await draw('MinimalBar', { run: null, location: 'hideout' });
  assert.ok(!none.html.includes('title="Lucro'), 'sem mapa, nenhum motivo de mapa');
});

test('recibo: as duas taxas saem marcadas pelo `rate_level`, não pela confiança da sessão', async () => {
  const receipt = (over) => ({
    session: { id: 1, name: 'S', started_at: null, ended_at: null },
    ...{ maps: 3, profit_divine: 9, loot_divine: 9, cost_divine: 0, map_seconds: 1800, session_seconds: 2000, deaths: 0, compare: {} },
    ...{ rate_map: 18, rate_map_seconds: 1800, rate_real: 16, rate_real_seconds: 2000, rate_level: 'firm', confidence: { level: 'approx', reasons: [] } },
    ...over,
  });
  const rates = async (over) => {
    const { text } = await draw('SessionReceipt', { receipt: receipt(over) });
    return [pick(text, /Div\/h em mapa (\S+)/), pick(text, /Div\/h com Refúgio (\S+)/)];
  };
  assert.deepEqual(await rates({}), ['+18,0', '+16,0']);
  assert.deepEqual(await rates({ rate_level: 'approx', confidence: { level: 'firm', reasons: [] } }), ['~+18,0', '~+16,0']);
  assert.deepEqual(await rates({ rate_map_seconds: 120, rate_real_seconds: 140 }), ['—', '—']);
  const compare = { enough: true, sessions: 3, profit_p50: 5, profit_better_than: 50, rate_p50: 12, rate_better_than: 67 };
  const phrase = async (over, more = {}) => (await draw('SessionReceipt', { receipt: receipt({ compare: { ...compare, ...more }, ...over }) })).text.match(/Div\/h em mapa acima de .*? delas \(mediana (.*?)\)/)?.[1] ?? null;
  assert.deepEqual([await phrase({}), await phrase({}, { rate_level: 'firm' }), await phrase({}, { rate_level: 'approx' })], ['+12,0', '+12,0', '~+12,0']);
  assert.equal(await phrase({ rate_level: 'approx' }), '+12,0', 'a marca da mediana é a das anteriores, não a desta');
  assert.equal(await phrase({ rate_map_seconds: 400 }), '+12,0', 'taxa provisória aparece, e a comparação também');
  for (const hidden of [{ rate_map_seconds: 299 }, { rate_map: null }]) assert.equal(await phrase(hidden), null, 'não compara uma taxa que o recibo esconde');
  assert.equal(await phrase({}, { rate_better_than: null }), null);
  const group = async (more) => pick((await draw('SessionReceipt', { receipt: receipt({ compare: { ...compare, ...more } }) })).text, /Div\/h em mapa acima de (.*?) \(mediana/);
  assert.deepEqual([await group({}), await group({ rate_sessions: 3 })], ['67% delas', '67% delas'], 'motor antigo e todas com taxa');
  assert.equal(await group({ sessions: 10, rate_sessions: 4 }), '67% das 4 com Div/h', 'as de tempo curto não entram na conta nem na frase');
  assert.equal(await group({ sessions: 5, rate_sessions: 3 }), '67% das 3 com Div/h', '3 é o mínimo');
  // With 0, 1, or 2 previous sessions with Div/h, the engine sends this (tests/test_session_receipt.py): profit has a comparison, rate has no message.
  assert.match(await group({ sessions: 5, rate_sessions: 0, rate_better_than: null, rate_p50: null, rate_level: null }), /^não achei .*Lucro acima de 50% delas/);
});

test('receipt: the top drop shows the same price qualifiers as Loot', async () => {
  const topDrop = { id: 'synthetic', name: 'Synthetic Orb', quantity: 2 };
  const show = async (over) =>
    draw('SessionReceipt', { receipt: { session: { id: 1, name: 'S' }, profit_divine: 1, compare: {}, top_drop: { ...topDrop, ...over } } });
  assert.match((await show({ unit: null, total: 0, reason: 'unpriced' })).text, /Maior drop Synthetic Orb ×2 sem cotação/);
  assert.match((await show({ total: 0 })).text, /Maior drop Synthetic Orb ×2 sem cotação/);
  assert.match((await show({ unit: 0, total: 0, reason: null })).text, /Maior drop Synthetic Orb ×2 0,00/);
  assert.match((await show({ total: 2 })).text, /Maior drop Synthetic Orb ×2 2,00/);
  const partial = await show({ unit: 1, total: 1, unpriced: 1, reason: 'unpriced' });
  assert.match(partial.text, /Maior drop Synthetic Orb ×2 1,00 1 s\/ cotação/);
  const uncertain = await show({ unit: 1, total: 2, price_reasons: ['outside_range'] });
  assert.match(uncertain.text, /Maior drop Synthetic Orb ×2 2,00 Preço incerto/);
  assert.match(uncertain.html, /title="[^"]*fora da faixa/);
});

test('recibo: a mediana de lucro anterior tem a própria marca de confiança', async () => {
  const shown = (level, rate_level, profit_p50 = 5) => draw('SessionReceipt', {
    receipt: {
      session: { id: 1, name: 'S' },
      profit_divine: 9,
      compare: { enough: true, sessions: 3, profit_p50, profit_better_than: 50, profit_level: level, rate_level },
    },
  });
  assert.match((await shown('approx', null)).text, /\(mediana ~\+5,00 div\)/);
  assert.match((await shown('unknown', 'approx')).text, /\(mediana \+5,00 \? div\)/);
  assert.match((await shown('firm', 'approx')).text, /\(mediana \+5,00 div\)/);
  assert.match((await shown(undefined, 'approx')).text, /\(mediana \+5,00 div\)/);
  assert.doesNotMatch((await shown('approx', null, null)).text, /\(mediana/);
});

const row = (over) => ({ profile_id: 1, profile_name: 'A', runs: 12, p25: 1, p50: 2, p75: 3, base_p50: 2, p50_low: 1, p50_high: 3, jackpots: 0, jackpot_rate: 0, avg_cost: 1, left_out: 0, rate_level: 'firm', div_per_hour_map: 20, div_per_hour_real: 10, ...over });
const time = (over) => ({ runs: 12, runs_measured: 12, total: 600, deaths: 0, seconds: { map: 600 }, gain: {}, ...over });
function period(over = {}, other = {}) {
  const b = { profile_id: 2, profile_name: 'B', div_per_hour_map: 8, div_per_hour_real: 4, ...other };
  return {
    by_map: [row({ area: 'm', area_name: 'Savana', area_level: 79, ...over })],
    strategies: [row(over), row(b)],
    by_level: [row({ level: 79, ...over })],
    overall: { runs: 12, left_out: over.left_out ?? 0, p25: 1, p50: 2, p75: 3 },
    time: time({ left_out: over.left_out ?? 0, ...(over.runs === 0 && { runs: 0, runs_measured: 0, total: 0, seconds: {} }) }),
  };
}
const stats = async (value) => (await draw('StatsView', { period: value })).text;

test('estatísticas: toda taxa de uma linha estimada sai "~"; sem mapa "~" e sem "?", nada muda', async () => {
  const firm = await stats(period());
  assert.ok(!firm.includes('~') && !firm.includes('(?)'), firm);
  const approx = await stats(period({ rate_level: 'approx' }));
  assert.equal(approx.replaceAll('~', ''), firm, 'só a marca muda');
  // 2 verdicts, the map, the level, the strategy bar, and the 2 table rows
  assert.equal(approx.match(/~\+10,0/g).length, 6);
  assert.equal(approx.match(/~\+20,0/g).length, 1);
  const second = await stats(period({}, { rate_level: 'approx', div_per_hour_map: -1, div_per_hour_real: -2 }));
  assert.match(second, /A outra com amostra e Div\/h não passa de ~−2,0+ div\/h com Refúgio/);
});

test('M3: estatísticas marcam as medianas, os percentis e o custo médio com cotação faltando', async () => {
  const data = period({ rate_level: 'approx', avg_cost_level: 'approx' });
  data.overall.rate_level = 'approx';
  const { text, html } = await draw('StatsView', { period: data });
  assert.match(text, /Lucro típico por mapa ~\+2,00 div metade dos mapas entre ~\+1,00 e ~\+3,00/);
  assert.match(text, /~150% acima de B/, 'a comparação herda a marca do Div/h estimado');
  assert.match(text, /Lucro mediano ~\+2,00 \+2,00/);
  assert.match(text, /Intervalo 95% ~\+1,00 a ~\+3,00 \+1,00 a \+3,00/);
  assert.match(text, /Sem jackpot ~\+2,00 \+2,00/);
  assert.match(text, /Custo médio ~1,00 1,00/);
  assert.match(text, /Savana nível 79 A 12 ~\+2,00 ~\+1,00 ~\+3,00 ~\+2,00/);
  assert.match(text, /nível 79 12 ~\+10,0 ~\+2,00/);
  assert.match(html, /aria-label="A: lucro mediano ~\+2,00 div, intervalo de ~\+1,00 a ~\+3,00"/);
  assert.equal(text.match(/~\+10,0(?!\d)/g).length, 6, 'as taxas com Hideout mantêm a marca');
  assert.equal(text.match(/~\+20,0(?!\d)/g).length, 1, 'a taxa em mapa mantém a marca');
});

test('estatísticas: o glossário e as dicas explicam por que há um ~ no lucro e no custo', async () => {
  const data = period({ rate_level: 'approx', avg_cost_level: 'approx' });
  data.overall.rate_level = 'approx';
  const { html } = await draw('StatsView', { period: data });
  assert.match(glossary().find(([term]) => term === '~')?.[1] || '', /estimativa/);
  for (const value of ['~+2,00', '~+1,00 a ~+3,00']) {
    assert.ok(html.includes(`title="Lucro estimado (~): algum mapa da conta tem lucro estimado">${value}`));
  }
  assert.match(html, /title="Custo estimado \(~\): falta cotação de pelo menos um item do custo">~1,00/);
  assert.doesNotMatch((await draw('StatsView', { period: period() })).html, /title="(?:Lucro|Custo) estimado/);
});

test('estatísticas: quantos mapas "?" ficaram fora, e o tempo não diz que não há mapa', async () => {
  const some = await draw('StatsView', { period: period({ left_out: 2 }) });
  assert.match(some.text, /metade dos mapas entre \+1,00 e \+3,00 · 2 mapas com lucro incompleto \(\?\) fora da conta/);
  assert.match(some.text, /em 12 mapas\s+· 2 fora \(\?\)/);
  assert.equal(some.html.match(/title="2 mapas com lucro incompleto \(\?\) fora da conta"/g).length, 3, 'mapa, nível e estratégia');
  const none = { p25: null, p50: null, p75: null, base_p50: null, p50_low: null, p50_high: null, div_per_hour_map: null, div_per_hour_real: null, rate_level: null, jackpot_rate: null, avg_cost: null };
  const only = await stats({ ...period({ ...none, runs: 0, left_out: 1 }), overall: { runs: 0, left_out: 1, p25: null, p50: null, p75: null } });
  assert.match(only, /1 mapa com lucro incompleto \(\?\) fora da conta\. A divisão aparece/);
  assert.ok(!only.includes('Nenhum mapa'), only);
  assert.match(only, /Aparece com 5 mapas neste período · 1 mapa com lucro incompleto/);
  assert.equal(only.match(/Faltam 5 mapas \(0 de 5\) · 1 fora \(\?\)/g).length, 3);
  const empty = await stats({ by_map: [], strategies: [], by_level: [], overall: { runs: 0, left_out: 0 }, time: time({ runs: 0, runs_measured: 0, total: 0, seconds: {} }) });
  assert.match(empty, /Nenhum mapa fechado neste período/);
});

const real = 'div_per_hour_real';
test('estatísticas: a taxa de uma linha tem o tempo mínimo e a marca do card', () => {
  const at = (seconds, level = 'firm') => rowRate({ [real]: 12, real_seconds: seconds, rate_level: level }, real);
  assert.deepEqual([0, 299.9].map((n) => [at(n).text, at(n).title]), [['—', tooShort()], ['—', tooShort()]]);
  assert.deepEqual([at(300).text, at(599).text, at(600).text, at(900, 'approx').text], ['~+12,0', '~+12,0', '+12,0', '~+12,0']);
  assert.ok(at(300).title && at(900, 'approx').title && !at(900).title);
  assert.deepEqual([at(undefined).text, at(undefined, 'approx').text], ['+12,0', '~+12,0'], 'motor que não manda o tempo: como veio');
  const none = (seconds) => rowRate({ [real]: null, real_seconds: seconds }, real);
  assert.deepEqual([none(900), none(300), none(undefined)].map(({ text, title }) => [text, title]), [['—', ''], ['—', ''], ['—', '']], 'sem taxa por outro motivo não é falta de tempo');
  assert.equal(none(120).title, tooShort());
  const both = { [real]: 50, real_seconds: 200, div_per_hour_map: 90, map_seconds: 180 };
  assert.deepEqual(['5', true, NaN].map((value) => decision({ [real]: value, real_seconds: 900 })), [null, null, null], 'só número decide');
  assert.equal(decisionRate({ [real]: 900, real_seconds: 280, div_per_hour_map: null }).title, tooShort(), 'o motivo é o da taxa que existe');
  assert.deepEqual([decision(both), decision({ ...both, real_seconds: 900 }), decision({ ...both, map_seconds: 400 })], [null, 50, 90]);
});

const short = { map_seconds: 240, real_seconds: 280 };
const long = { map_seconds: 3000, real_seconds: 3600 };

test('estatísticas: a vantagem percentual é estimada se qualquer Div/h da comparação é provisório', async () => {
  assert.match(await stats(period({ real_seconds: 300 }, long)), /~150% acima de B/);
  assert.match(await stats(period(long, { real_seconds: 599 })), /~150% acima de B/);
  assert.match(await stats(period({ real_seconds: 600 }, { real_seconds: 600 })), /(?<!~)150% acima de B/);
});

test('estatísticas: ordem, vencedor e veredito não usam uma taxa que a tabela esconde', () => {
  const [a, b, c] = [row(long), row({ ...short, profile_id: 2, profile_name: 'B', [real]: 900 }), row({ ...long, profile_id: 3, profile_name: 'C', [real]: 5 })];
  assert.deepEqual(rankStrategies([b, c, a]).map((x) => x.profile_name), ['A', 'C', 'B']);
  const { best } = verdicts({ strategies: [b, a, c] });
  assert.deepEqual([best.name, best.value, best.note, best.uncertain], ['A', 10, '100% acima de C', false]);
  assert.equal(verdicts({ strategies: [a, b] }).best.note, 'A outra com amostra ainda não tem Div/h');
  assert.equal(verdicts({ strategies: [b] }).best, undefined);
  const maps = [row({ ...short, area: 'y', area_name: 'Y', [real]: 900 }), row({ ...long, area: 'x', area_name: 'X' })];
  assert.equal(verdicts({ by_map: maps }).map.name, 'X');
});

test('estatísticas: o teste do motor só vale se a dupla dele está na tela', () => {
  const [a, b, c] = [row(long), row({ ...short, profile_id: 2, [real]: 900 }), row({ ...long, profile_id: 3, profile_name: 'C', [real]: 5 })];
  const test2 = (first, second) => ({ status: 'real', first, second });
  const kept = (first, second, strategies = [a, b, c]) => strategyNoise({ strategies, noise: test2(first, second) }) !== null;
  assert.deepEqual([kept(2, 1), kept(1, 2), kept(1, 3), kept(null, 1)], [false, false, true, true]);
  for (const profile_id of [null, undefined]) assert.equal(kept(null, 1, [a, { ...b, profile_id }]), false, 'sem estratégia também é uma linha');
  assert.equal(kept(2, 1, [a, { ...b, [real]: null, div_per_hour_map: null }]), true, 'sem taxa nenhuma não é falta de tempo');
  const noisy = verdicts({ strategies: [a, c], noise: { ...test2(1, 3), status: 'noise' } }).best;
  assert.deepEqual([noisy.uncertain, noisy.noise.status], [true, 'noise'], 'com a dupla na tela, o ruído do motor vale');
  assert.equal(kept(2, 1, [a, { ...b, runs: 4 }]), true, 'linha sem amostra não entra no teste');
  assert.deepEqual([strategyNoise(null), strategyNoise({ strategies: [b] }), mapNoise({}), levelNoise({})], [null, null, null, null]);
  const dropped = verdicts({ strategies: [a, b, c], noise: test2(2, 1) }).best;
  assert.deepEqual([dropped.name, dropped.uncertain, dropped.noise, dropped.note], ['A', true, null, '100% acima de C']);
  const spot = (area, over, level = 79) => row({ ...over, area, area_name: area, area_level: level });
  const id = (area, level = 79, profile = 1) => ({ area, area_level: level, profile_id: profile });
  const maps = (first, second) => ({ by_map: [spot('x', long), spot('y', { ...short, [real]: 900 }), spot('z', { ...long, [real]: 5 })], map_noise: test2(first, second) });
  assert.equal(mapNoise(maps(id('y'), id('x'))), null);
  for (const other of [id('z'), id('y', 80), id('y', 79, 2)]) assert.equal(mapNoise(maps(id('x'), other)).status, 'real', JSON.stringify(other));
  const unsure = verdicts(maps(id('y'), id('x'))).map;
  assert.deepEqual([unsure.name, unsure.uncertain, unsure.noise], ['x', true, null]);
  const levels = (first, second) => levelNoise({ by_level: [row({ ...long, level: 79 }), row({ ...short, level: 80, [real]: 900 })], level_noise: test2(first, second) });
  assert.deepEqual([levels(80, 79), levels(79, 78).status], [null, 'real']);
});

test('estatísticas: nas três tabelas, a taxa de poucos minutos é "—" com o motivo, e ninguém é coroado por ela', async () => {
  const b = { ...short, profile_id: 2, profile_name: 'B', [real]: 900, div_per_hour_map: 990 };
  const value = {
    by_map: [row({ ...long, area: 'x', area_name: 'X' }), row({ ...b, area: 'y', area_name: 'Y' })],
    strategies: [row(long), row(b)],
    by_level: [row({ ...long, level: 79 }), row({ ...b, level: 80 }), row({ ...long, level: 81, [real]: 5 })],
    overall: { runs: 24, p25: 1, p50: 2, p75: 3 },
    time: time({}),
    noise: { status: 'real', first: 2, second: 1, first_name: 'B', second_name: 'A' },
    map_noise: { status: 'real', first: { area: 'y', profile_id: 2 }, second: { area: 'x', profile_id: 1 } },
    level_noise: { status: 'real', first: 80, second: 79 },
  };
  const { html, text } = await draw('StatsView', { period: value });
  assert.ok(!/900|990/.test(text), text);
  assert.equal(html.match(/title="Pouco tempo para a taxa"/g).length, 4, 'mapa, nível e as duas linhas da estratégia');
  assert.match(text, /Provável melhor estratégia A \+10,0 div\/h A outra com amostra ainda não tem Div\/h/);
  assert.match(text, /Provável melhor mapa X \+10,0 div\/h com A/);
  for (const crowned of ['(melhor nível)', 'Diferença real', 'ainda é ruído']) assert.ok(!text.includes(crowned), `${crowned}: ${text}`);
  assert.ok(!/ Melhor A| Melhor B/.test(text), text);
  // with both on screen, the engine test applies again
  const both = await stats({ ...value, strategies: [row(long), row({ ...b, ...long })], by_level: [row({ ...long, level: 79 }), row({ ...b, ...long, level: 80 })], by_map: value.by_map.map((x) => ({ ...x, ...long })) });
  for (const crowned of ['(melhor nível)', 'Diferença real', ' Melhor B', 'Melhor mapa Y']) assert.ok(both.includes(crowned), `${crowned}: ${both}`);
});

test('estatísticas: só linhas de poucos minutos, e a taxa provisória', async () => {
  const b = row({ ...short, [real]: 900, div_per_hour_map: 990 });
  const only = { strategies: [b], by_map: [{ ...b, area: 'y', area_name: 'Y' }], by_level: [], overall: { runs: 12, p25: 1, p50: 2, p75: 3 }, time: time({}) };
  const text = await stats(only);
  assert.match(text, /Melhor estratégia Pouco tempo para a taxa Melhor mapa Pouco tempo para a taxa Lucro típico/);
  assert.match(text, /Pouco tempo para a taxa: o gráfico aparece a partir de 5 min\./);
  const none = { ...b, ...long, [real]: null, div_per_hour_map: null };
  assert.ok(!(await stats({ ...only, strategies: [none], by_map: [{ ...none, area: 'y', area_name: 'Y' }] })).includes(tooShort()), 'sem taxa nenhuma não é falta de tempo');
  const few = await stats({ ...only, strategies: [{ ...b, runs: 1 }], by_map: [{ ...b, runs: 1, area: 'y', area_name: 'Y' }] });
  assert.match(few, /Melhor estratégia Exige 5 mapas na mesma estratégia e Div\/h calculável neste período\./);
  assert.match(few, /Melhor mapa Exige 5 mapas do mesmo tipo, nível e estratégia, com Div\/h calculável neste período\./);
  assert.ok(!/900|990/.test(few), `1 mapa de 2 min: ${few}`);
  const soon = { map_seconds: 400, real_seconds: 500 };
  const marked = await draw('StatsView', { period: { ...only, strategies: [row(soon)], by_map: [row({ ...soon, area: 'y', area_name: 'Y' })], by_level: [row({ ...soon, level: 79 })] } });
  assert.match(marked.text, /Melhor estratégia A ~\+10,0 div\/h .*Melhor mapa Y ~\+10,0 div\/h/);
  assert.equal(marked.html.match(/title="Taxa provisória: menos de 10 min de mapa"/g).length, 6, 'dois vereditos, mapa, nível e as duas linhas da estratégia');
});

test('estatísticas: o custo de cada parte do tempo e a aba da liga levam a marca e os mapas "?"', async () => {
  const gain = { hideout: 3.21, loading: 1 };
  const leak = (level, over = {}) => biggestLeak({ gain, total: 900, seconds: { hideout: 100 }, rate_level: level, ...over })?.text ?? null;
  assert.deepEqual(['firm', 'approx', undefined].map((level) => leak(level)), ['3,2 div/h', '~3,2 div/h', '3,2 div/h']);
  // The cost comes from two rates, the current one and the one without the portion (here, 100 s less): the shorter duration decides. 5 min, and ~ up to 10.
  assert.deepEqual([300, 399, 400, 699, 700].map((total) => leak('firm', { total })), [null, null, '~3,2 div/h', '~3,2 div/h', '3,2 div/h']);
  assert.equal(leak('firm', { total: 560, seconds: { hideout: 500 } }), null, 'sem o Hideout sobraria 1 min: taxa de tempo curto');
  const paused = (total) => leak('firm', { gain: { hideout: null, loading: 1 }, total });
  assert.deepEqual([399, 400, 700].map(paused), [null, '~1,0 div/h', '1,0 div/h'], 'com a pausa, o Hideout não conta no tempo');
  for (const none of [null, {}, { gain: {} }, { gain: { hideout: null } }, { gain: { hideout: -1 }, total: 900 }]) assert.equal(biggestLeak(none), null);
  assert.deepEqual([gainText({ gain: { loading: null }, total: 900 }, 'loading'), gainText(null, 'loading')], [null, null]);
  assert.equal(gainText({ gain, total: 900, rate_level: 'approx' }, 'loading'), '~1,0 div/h');
  assert.match(await stats({ ...period(), time: time({ gain, rate_level: 'approx', seconds: { map: 800, hideout: 100 }, total: 900 }) }), /custo de ~3,2 div\/h/);
  assert.ok(!(await stats({ ...period(), time: time({ gain, seconds: { map: 200, hideout: 50 }, total: 250 }) })).includes('Maior perda'));
  const buckets = [{ league: 'A', runs: 0, left_out: 2 }, { league: 'B', runs: 3, left_out: 0 }];
  const { html, text } = await draw('LeagueTabs', { buckets, shown: 'A', inUse: 'A' });
  assert.match(text, /A · em uso 0 mapas · 2 fora \(\?\) B 3 mapas Cada liga/);
  assert.equal(html.match(/title="[^"]*com lucro incompleto/g).length, 1);
});

test('o motivo do "—" é o "?" quando há mapas "?" fora da conta; com taxa na tela, nada muda', async () => {
  const out = (n) => `title="${n} ${n === 1 ? 'mapa' : 'mapas'} com lucro incompleto (?) fora da conta"`;
  const count = (html, text) => html.split(text).length - 1;
  const totals = { perHour: null, rateSeconds: 0, rateLevel: null, leftOut: 6, realPerHour: null, realRateSeconds: 0, realRateLevel: null, sessionSeconds: 9000 };
  const card2 = async (over) => (await draw('KpiCards', { totals: { ...totals, ...over }, inSession: true, confidence: null })).html;
  assert.deepEqual([count(await card2({}), out(6)), count(await card2({}), tooShort())], [2, 0]);
  assert.deepEqual([count(await card2({ leftOut: 0 }), out(6)), count(await card2({ leftOut: 0 }), tooShort())], [0, 2]);
  assert.equal(count(await card2({ perHour: 60, rateSeconds: 120, realPerHour: 50, realRateSeconds: 140, leftOut: 1 }), out(1)), 2);
  assert.equal(count(await card2({ perHour: 60, rateSeconds: 900, rateLevel: 'firm', realPerHour: 50, realRateSeconds: 900, realRateLevel: 'firm' }), out(6)), 0);
  const run = { number: 1, state: 'confirmed', profit_divine: 9, seconds: 900, loot: [], confidence: { level: 'firm', reasons: [] } };
  const session = { runs: 2, rate_divine: 0, rate_map_seconds: 0, rate_level: null, coverage: { counted: 0, left_out: 2 } };
  assert.equal(count((await draw('OverlayStats', { run, session, extended: true })).html, out(2)), 1);
  const base = { session: { id: 1, name: 'S' }, maps: 2, profit_divine: 0, loot_divine: 0, cost_divine: 0, map_seconds: 0, session_seconds: 0, deaths: 0, compare: {} };
  const closed = { ...base, rate_map: null, rate_map_seconds: 0, rate_real: null, rate_real_seconds: 0, rate_level: null };
  const slip = async (left_out) => (await draw('SessionReceipt', { receipt: { ...closed, coverage: { counted: 0, left_out } } })).html;
  assert.deepEqual([count(await slip(2), out(2)), count(await slip(2), tooShort()), count(await slip(0), tooShort())], [2, 0, 2]);
  const rate = rowRate({ [real]: 90, real_seconds: 100, left_out: 3 }, real);
  assert.deepEqual([rate.text, rate.title], ['—', '3 mapas com lucro incompleto (?) fora da conta']);
  assert.equal(rowRate({ [real]: 90, real_seconds: 900, left_out: 3, rate_level: 'firm' }, real).title, '');
});

test('estatísticas: a nota fala só das taxas na tela, e "Por nível" diz que falta tempo', async () => {
  const [a, b, c] = [10, -3, -5].map((rate, i) => row({ ...long, profile_id: i + 1, profile_name: 'ABC'[i], [real]: rate }));
  const hidden = row({ ...short, profile_id: 4, profile_name: 'D', [real]: 900 });
  const note = (...strategies) => verdicts({ strategies }).best.note;
  const one = 'A outra com amostra e Div/h não passa de \u22123,0 div/h com Refúgio';
  const many = 'As outras com amostra e Div/h não passam de \u22123,0 div/h com Refúgio';
  assert.equal(note(a, b), one);
  assert.equal(note(a, b, hidden), one, 'a escondida pode passar: não se fala dela');
  assert.equal(note(a, b, { ...hidden, runs: 2 }), one, 'sem amostra não conta');
  assert.equal(note(c, a, b), many);
  assert.equal(note(a, b, c, hidden), many);
  assert.equal(note(a, hidden), 'A outra com amostra ainda não tem Div/h', 'sem outra na tela, a frase some');
  assert.equal(note(a), 'Única estratégia com amostra');
  const levels = (over) => stats({ ...period(), by_level: [row({ level: 79, ...over })] });
  assert.match(await levels(short), /Pouco tempo para a taxa: o nível entra na comparação a partir de 5 min\./);
  assert.match(await levels({ runs: 2 }), /Cada nível entra na comparação a partir de 5 mapas\./);
});

test('cada taxa com o tempo dela: Hideout do card e sessão do overlay', async () => {
  const totals = { perHour: 60, rateSeconds: 900, rateLevel: 'firm', realPerHour: 50, realRateLevel: 'firm', sessionSeconds: 9000 };
  const hideout = async (realRateSeconds) => card((await draw('KpiCards', { totals: { ...totals, realRateSeconds }, inSession: true, confidence: null })).text);
  assert.deepEqual([await hideout(120), await hideout(400), await hideout(900)], [['+60,0', '—'], ['+60,0', '~+50,0'], ['+60,0', '+50,0']]);
  const run = { number: 1, state: 'confirmed', profit_divine: 5, seconds: 900, loot: [], confidence: { level: 'firm', reasons: [] } };
  const session = async (seconds) => pick((await draw('OverlayStats', { run, session: { runs: 2, rate_divine: seconds / 360, rate_map_seconds: seconds, rate_level: 'firm' }, extended: true })).text, /Sessão: (\S+) div\/h/);
  assert.deepEqual([await session(120), await session(400), await session(900)], ['—', '~+10,0', '+10,0']);
});

test('estatísticas: a porcentagem é sobre a segunda, e o selo exige duas na tela e diferença real', async () => {
  const [a, b, c] = [10, 8, 5].map((rate, i) => row({ ...long, profile_id: i + 1, profile_name: 'ABC'[i], [real]: rate }));
  assert.equal(verdicts({ strategies: [c, a, b] }).best.note, '25% acima de B');
  const test2 = (status, first = 1, second = 2) => ({ status, first, second, first_name: 'A', second_name: 'B', maps_needed: 4 });
  const badge = async (strategies, noise) => / Melhor A /.test(await stats({ ...period(), strategies, noise }));
  assert.deepEqual([await badge([a, b], test2('real')), await badge([a, b], test2('noise')), await badge([a, b], null)], [true, false, false]);
  assert.equal(await badge([a, { ...b, runs: 3 }], test2('real')), false, 'uma só com amostra');
  const [x, y, z] = [79, 80, 81].map((level, i) => row({ ...long, level, [real]: [10, 8, 5][i] }));
  const crown = async (by_level, level_noise) => pick((await stats({ ...period(), by_level, level_noise })) + ' fim', /(nível \d+ \(melhor nível\)|fim)/);
  assert.equal(await crown([x, y, z], { status: 'real', first: 79, second: 80 }), 'nível 79 (melhor nível)');
  assert.equal(await crown([x, y], { status: 'noise', first: 79, second: 80 }), 'fim');
  assert.equal(await crown([x, { ...y, runs: 3 }], { status: 'real', first: 79, second: 80 }), 'fim', 'um só com amostra');
  const unleveled = { ...period(), by_level: [{ ...x, level: null }, y], level_noise: { status: 'real', first: 80, second: 79 } };
  assert.ok(!(await stats(unleveled)).includes('(melhor nível)'), 'sem nível não concorre');
});
