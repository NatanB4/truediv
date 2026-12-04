// What "Review profit" says about the map (overlay/src/dashboard/runCheck.js). Imported by tools/coverage_test.mjs. Proof that the engine
// produces the confirmed map while waiting for return, with a manual baseline or a labeled cell: tests/test_waiting_check.py.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { rateWaiting, inSeal } from '../overlay/src/coverage.js';
import { checkLevel, checkNote, checkTitle } from '../overlay/src/dashboard/runCheck.js';

const run = (state, level, manual_base = false) => ({ state, confidence: { level, manual_base, reasons: [] } });
const said = (x) => [checkTitle(x), checkNote(x)];

test('conferir o lucro: o mapa que espera a volta nunca é firme, nem com a base à mão', () => {
  assert.deepEqual(said(run('waiting', 'firm', true)), [rateWaiting(), 'Base escolhida à mão.']);
  assert.deepEqual(said(run('waiting', 'firm')), [rateWaiting(), '']);
  for (const x of [{ state: 'waiting' }, { state: 'waiting', confidence: null }, { state: 'waiting', confidence: {} }]) {
    assert.deepEqual(said(x), [rateWaiting(), ''], 'sem o nível, vale o mesmo');
  }
});

test('conferir o lucro: com a volta lida, e na dúvida de quem espera, nada muda', () => {
  assert.deepEqual(said(run('confirmed', 'firm', true)), ['Lucro firme', 'Lucro firme com a base escolhida à mão.']);
  assert.deepEqual(said(run('confirmed', 'firm')), ['Lucro firme', '']);
  for (const state of ['confirmed', 'partial', 'waiting']) {
    assert.equal(checkTitle(run(state, 'approx')), 'Estimado (~)');
    assert.equal(checkTitle(run(state, 'unknown')), 'Incompleto (?)');
  }
  assert.equal(checkLevel({ state: 'confirmed' }), 'firm');
});

test('conferir o lucro: "firme" só no mapa que conta no selo (a mesma regra, inSeal)', () => {
  for (const state of ['confirmed', 'partial', 'waiting']) {
    for (const level of ['firm', 'approx', 'unknown']) {
      for (const manual of [false, true]) {
        const x = run(state, level, manual);
        assert.equal(/firme/i.test(said(x).join(' ')), level === 'firm' && inSeal(x), `${state} ${level} ${manual}`);
      }
    }
  }
});
