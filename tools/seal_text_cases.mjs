// What the group badge and coverage notice say (ConfidenceBadge.vue, coverageNote): every message must hold true in every state.
// Imported by tools/coverage_test.mjs. Confidence values are from combineConfidence (the same calculation as the engine's confidence.combine).
import assert from 'node:assert/strict';
import { before, test } from 'node:test';
import { combineConfidence, confidenceTitle, firmPercent, LEVEL_TEXT } from '../overlay/src/confidence.js';
import { coverageNote, rateTotals } from '../overlay/src/coverage.js';
import { renderer } from './render_kit.mjs';

let draw;
before(async () => {
  draw = await renderer({
    ConfidenceBadge: 'dashboard/ConfidenceBadge.vue',
    RunCheck: 'dashboard/RunCheck.vue',
    SessionReceipt: 'dashboard/SessionReceipt.vue',
    Uncertain: 'components/Uncertain.vue',
  });
});

const map = (level, firm, total, code) => ({
  confidence: { level, firm_divine: firm, loot_divine: total, reasons: code ? [{ code, count: 1 }] : [] },
});
const FIRM = map('firm', 9, 9);
const GUESS = map('approx', 4, 5, 'wide_range');
const STALE = map('approx', 5, 5, 'stale_base'); // "~" with all prices firm
const LOST = map('unknown', 2, 2, 'no_base');
const start = (code) => ({ level: 'unknown', loot_divine: 0, firm_divine: 0, reasons: [{ code, count: 1 }], maps: { firm: 0, approx: 0, unknown: 0 } });
const attribute = (html, name) => html.split(` ${name}="`)[1]?.split('"')[0];
async function badge(confidence) {
  const { html, text } = await draw('ConfidenceBadge', { confidence });
  const title = attribute(html, 'title');
  assert.equal(title, attribute(html, 'aria-label'), 'quem ouve recebe a mesma frase');
  return { text, title };
}

test('selo do conjunto "?": nunca diz que uma parte é firme, e nunca fica sem texto', async () => {
  const cases = [
    ['um mapa, só "?"', combineConfidence([LOST]), '1 mapa a conferir'],
    ['dois "?"', combineConfidence([LOST, LOST]), '2 mapas a conferir'],
    ['firme, "~" e "?"', combineConfidence([FIRM, GUESS, LOST]), '2 mapas a conferir'],
    ['"?" sem loot', combineConfidence([map('unknown', 0, 0, 'no_base')]), '1 mapa a conferir'],
    ['mapa que não se lê, e os outros firmes', combineConfidence([FIRM], start('unreadable')), 'Lucro incompleto'],
    ['só o mapa que não se lê', combineConfidence([], start('unreadable')), 'Lucro incompleto'],
    ['célula a conferir de mapa que não se lê', combineConfidence([FIRM, GUESS], start('unknown_cells')), '1 mapa a conferir'],
  ];
  for (const [name, confidence, text] of cases) {
    assert.equal(confidence.level, 'unknown', name);
    const found = await badge(confidence);
    assert.equal(found.text, text, name);
    assert.doesNotMatch(found.title, /firme/i, `${name}: ${found.title}`);
    assert.ok(found.title.startsWith(LEVEL_TEXT.unknown), name);
    assert.equal(/Abra um mapa marcado/.test(found.title), /a conferir/.test(text), `${name}: só pede para abrir se há o que abrir`);
  }
});

test('selo do conjunto "~": mostra a parte firme, menos quando é tudo', async () => {
  const cases = [
    [[GUESS], '80% firme · 1 mapa a conferir', /Preço firme em 80% do valor do loot cotado/],
    [[FIRM, GUESS, STALE], '94% firme · 2 mapas a conferir', /Preço firme em 94% do valor do loot cotado/],
    // "100% firm" beside "~" is contradictory.
    [[STALE], '1 mapa a conferir', /^Base antiga\. O loot pode incluir itens que já estavam no inventário\.$/m],
    [[FIRM, STALE, STALE], '2 mapas a conferir', /^2 entradas com base antiga$/m],
  ];
  for (const [runs, text, title] of cases) {
    const confidence = combineConfidence(runs);
    const found = await badge(confidence);
    assert.equal(found.text, text);
    assert.match(found.title, title);
    assert.ok(found.title.startsWith(LEVEL_TEXT.approx));
    if (firmPercent(confidence) === 100) assert.doesNotMatch(found.title, /firme/i);
  }
});

test('selo do conjunto firme: só o nome, e sem mapa nenhum não há selo', async () => {
  for (const runs of [[FIRM], [FIRM, FIRM]]) {
    assert.deepEqual(await badge(combineConfidence(runs)), { text: 'Lucro firme', title: LEVEL_TEXT.firm });
  }
  assert.equal((await draw('ConfidenceBadge', { confidence: combineConfidence([]) })).text, '');
});

// The firm portion of a map, identical in the badge, title, and "Review profit": only for "~", and only below 100%.
const SHARES = [
  ['approx', 0.8, 80],
  ['approx', 0.943, 94],
  ['approx', 0.9999, 99],
  ['approx', 0, 0],
  ['approx', 1, null],
  ['approx', null, null],
  ['unknown', 0.8, null],
  ['unknown', 0.35, null],
  ['unknown', 1, null],
  ['firm', 1, null],
  ['firm', 0.8, null],
];
const CODE = { approx: 'unpriced', unknown: 'no_base' };
const one = (level, firm_share) => ({
  ...{ level, firm_share, loot_divine: 5, firm_divine: 5 * (firm_share ?? 0), reasons: CODE[level] ? [{ code: CODE[level], count: 1 }] : [] },
  maps: { firm: 0, approx: 0, unknown: 0, [level]: 1 },
});
const firmIn = (text) => [...text.matchAll(/(\d+)%/g)].map((found) => Number(found[1]));
const only = (percent) => (percent == null ? [] : [percent]);

test('a parte firme, no selo do conjunto: só no "~" e abaixo de 100%', async () => {
  for (const [level, share, percent] of SHARES) {
    const found = await badge(one(level, share));
    assert.deepEqual([firmIn(found.text), firmIn(found.title)], [only(percent), only(percent)], `${level} ${share}`);
    if (percent != null) assert.equal(found.text, `${percent}% firme · 1 mapa a conferir`);
  }
});

test('a parte firme, no título: só no "~" e abaixo de 100%, e o do número é o do selo', async () => {
  for (const [level, share, percent] of SHARES) {
    const title = confidenceTitle(one(level, share));
    assert.deepEqual(firmIn(title), only(percent), `${level} ${share}: ${title}`);
    assert.equal(title.includes(`Preço firme em ${percent}% do valor do loot cotado`), percent != null);
    assert.ok(title.startsWith(LEVEL_TEXT[level]));
    const { html } = await draw('Uncertain', { confidence: one(level, share) });
    assert.equal(attribute(html, 'title') ?? '', level === 'firm' ? '' : title, `${level} ${share}: título do número`);
  }
});

test('a parte firme, no "Conferir o lucro": só no "~" e abaixo de 100%', async () => {
  for (const [level, share, percent] of SHARES) {
    const confidence = { ...one(level, share), manual_base: true }; // a manual baseline shows the box for firm maps too
    for (const state of ['confirmed', 'waiting']) {
      const { text } = await draw('RunCheck', { run: { state, started_at: 'a', seed: 1, confidence } });
      assert.match(text, /Conferir o lucro/);
      assert.deepEqual(firmIn(text), only(percent), `${level} ${share} ${state}: ${text}`);
      if (percent != null) assert.match(text, new RegExp(`Estimado \\(~\\) · ${percent}% firme`));
    }
  }
});

const run = (state, level = 'firm') => ({ state, profit_divine: 1, seconds: 600, confidence: { level } });
const OUT_OLD = { short: '2 na conta', title: 'O Div/h usa só os 2 mapas da conta. Fora dele: 1 com lucro incompleto (?).' };

test('aviso de cobertura: fala dos mapas da conta e nunca os chama de confirmados', () => {
  const ok = run('confirmed');
  const lost = run('confirmed', 'unknown'); // read but excluded: there are more confirmed maps than included maps
  const cases = [
    [[ok, run('confirmed', 'approx'), lost], '2 na conta', 'O Div/h usa só os 2 mapas da conta. Fora dele: 1 com lucro incompleto (?).'],
    [[ok, run('partial')], '1 na conta', 'O Div/h usa só o mapa da conta. Fora dele: 1 com lucro incompleto (?).'],
    [[ok, ok, ok, run('waiting')], '3 na conta', 'O Div/h usa só os 3 mapas da conta. Fora dele: 1 aguardando a leitura da volta.'],
    [[run('waiting')], '0 na conta', 'O Div/h não tem mapa na conta. Fora dele: 1 aguardando a leitura da volta.'],
    [[lost, lost], '0 na conta', 'O Div/h não tem mapa na conta. Fora dele: 2 com lucro incompleto (?).'],
  ];
  for (const [runs, short, title] of cases) assert.deepEqual(coverageNote(rateTotals(runs)), { short, title });
  for (const runs of [[], [ok], [ok, ok]]) assert.equal(coverageNote(rateTotals(runs)), null);
  // Old engine without `counted`: use the number of maps read, which can include "?".
  assert.deepEqual(coverageNote({ confirmed: 2, partial: 1, waiting: 0 }), OUT_OLD);
});

test('recibo: a linha dos mapas diz quantos estão na conta', async () => {
  const receipt = {
    session: { id: 1, name: 'S', started_at: null, ended_at: null },
    ...{ maps: 3, profit_divine: 9, loot_divine: 9, cost_divine: 0, map_seconds: 1800, session_seconds: 2000, deaths: 0, compare: {} },
    ...{ rate_map: 18, rate_map_seconds: 1800, rate_real: 16, rate_real_seconds: 2000, rate_level: 'firm' },
    confidence: combineConfidence([FIRM, FIRM, LOST]),
  };
  for (const [counted, left_out] of [[2, 1], [1, 2]]) {
    const { text } = await draw('SessionReceipt', { receipt: { ...receipt, coverage: { confirmed: 3, partial: 0, waiting: 0, counted, left_out } } });
    assert.ok(text.includes(`· ${counted} na conta`), text);
    assert.doesNotMatch(text, /\d confirmados?\b|% firme/);
    assert.match(text, /1 mapa a conferir/);
  }
});
