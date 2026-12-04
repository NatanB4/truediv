// Tests for the single rule governing numbers in the UI (overlay/src/coverage.js). Run: node --test tools/coverage_test.mjs
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { costOnly, coverageNote, rateBlocked, rateTotals, ratePartial, rateWaiting } from '../overlay/src/coverage.js';
import { setLanguage } from '../overlay/src/i18n/index.js';

const run = (state, profit, seconds, loot = []) => ({ state, profit_divine: profit, seconds, loot, active: state === 'waiting' });

test('mapa aberto depois de uma volta lida sem drops é zero confirmado, não "em andamento"', () => {
  // The UI used to check `active && !loot.length`: the map still open while in the Hideout looked pending when the diff was empty.
  const emptyDiff = { ...run('confirmed', -0.3, 600), active: true };
  assert.equal(costOnly(emptyDiff), false);
  assert.equal(costOnly(run('waiting', -0.3, 120)), true);
});

test('Div/h explica uma leitura parcial nos três idiomas', (context) => {
  context.after(() => setLanguage('pt-BR'));
  for (const [language, label] of [
    ['pt-BR', 'Lucro parcial: faltou uma leitura completa, então o mapa fica fora do Div/h'],
    ['en', 'Partial profit: a complete inventory capture was missing, so the map is excluded from Div/h'],
    ['ja', '部分的な利益：完全な読み取りがなかったため、このマップは Div/h の対象外です'],
  ]) {
    setLanguage(language);
    assert.equal(rateBlocked(run('partial', 3, 600)), label);
  }
});

import './period_totals_checks.mjs'; // the numbers in the Maps view in the same run
import './rate_contract.mjs'; // Div/h and the badge: the rules and the contract with the engine
import './run_check_cases.mjs'; // what "Review profit" says about the map
import './seal_text_cases.mjs'; // what the group badge and the coverage notice say

test('reentrada com loot da entrada anterior mostra o lucro lido até aqui', () => {
  assert.equal(costOnly(run('waiting', 2.1, 900, [{ id: 'divine' }])), false);
});

test('Div/h deixa de fora o mapa sem leitura e o que espera a volta: lucro e tempo dos mesmos mapas', () => {
  const none = { profit: 0, seconds: 0, confirmed: 0, partial: 0, waiting: 0, counted: 0, left_out: 0, level: null };
  const totals = rateTotals([run('confirmed', 6, 600), run('partial', 9, 600), run('waiting', -1, 300), run('confirmed', 6, 600)]);
  assert.deepEqual(totals, { profit: 12, seconds: 1200, confirmed: 2, partial: 1, waiting: 1, counted: 2, left_out: 1, level: 'firm' });
  assert.deepEqual(rateTotals([]), none);
});

test('aviso de cobertura só aparece quando algum mapa fica fora das taxas', () => {
  assert.equal(coverageNote({ confirmed: 4, partial: 0, waiting: 0, counted: 4, left_out: 0 }), null);
  assert.equal(coverageNote(null), null);
  const waiting = coverageNote({ confirmed: 4, partial: 0, waiting: 1, counted: 4, left_out: 0 });
  assert.match(waiting.title, /Fora dele: 1 aguardando a leitura da volta\./, 'só o que espera a volta também avisa');
  const note = coverageNote({ confirmed: 12, partial: 1, waiting: 1, counted: 10, left_out: 3 });
  assert.equal(note.short, '10 na conta');
  assert.match(note.title, /só os 10 mapas da conta/);
  assert.match(note.title, /3 com lucro incompleto \(\?\) e 1 aguardando a leitura da volta/);
  assert.equal(coverageNote({ confirmed: 3, partial: 0, waiting: 0, counted: 1, left_out: 2 }).short, '1 na conta');
  assert.equal(coverageNote({ confirmed: 1, partial: 2, waiting: 0 }).short, '1 na conta', 'motor antigo, sem as contagens novas');
});

test('mapa fora do Div/h diz o motivo', () => {
  assert.equal(rateBlocked(run('confirmed', 1, 600)), '');
  assert.equal(rateBlocked(run('waiting', -1, 60)), rateWaiting());
  assert.equal(rateBlocked(run('partial', 3, 600)), ratePartial());
});
