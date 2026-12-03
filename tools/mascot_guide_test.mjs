// Testes do guia da primeira sessão (overlay/src/mascot-guide.js).
// Rodar: node --test tools/mascot_guide_test.mjs
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { GUIDE_LENGTH, guideCanRun, guideNext, guideNextLabel, guideTarget } from '../overlay/src/mascot-guide.js';
import { GUIDE_STEPS } from '../overlay/src/mascot-texts.js';

test('6 passos, até 2 balões de até 60 caracteres', () => {
  assert.equal(GUIDE_LENGTH, 6);
  for (const step of GUIDE_STEPS) {
    assert.ok(step.lines.length >= 1 && step.lines.length <= 2);
    for (const line of step.lines) assert.ok(line.length <= 60, `${line.length}: ${line}`);
    assert.equal(step.targets.length, step.lines.length);
  }
});

test('quando abre', () => {
  assert.equal(guideCanRun({ guide: 'new', showMascot: true, location: 'hideout' }), true);
  assert.equal(guideCanRun({ guide: 'paused', showMascot: true, location: 'unknown' }), true);
  assert.equal(guideCanRun({ guide: 'new', showMascot: true, location: 'map' }), false, 'nunca no mapa');
  assert.equal(guideCanRun({ guide: 'new', showMascot: false, location: 'hideout' }), false, 'mascote escondido');
  assert.equal(guideCanRun({ guide: 'done', showMascot: true, location: 'hideout' }), false);
});

test('avança balão a balão e termina no último', () => {
  let at = [0, 0];
  let count = 1;
  while (guideNext(...at)) {
    at = guideNext(...at);
    count += 1;
  }
  assert.equal(count, GUIDE_STEPS.reduce((sum, step) => sum + step.lines.length, 0));
  assert.deepEqual(at, [5, 1]);
  assert.equal(guideNextLabel(5, 1), 'Concluir');
  assert.equal(guideNextLabel(0, 0), 'Próximo');
});

test('alvos: o controle do overlay no passo 4 e o substituto sem mapas', () => {
  assert.equal(guideTarget(0, 0), null, 'apresentação no centro');
  assert.equal(guideTarget(2, 0), 'session');
  assert.equal(guideTarget(2, 1), 'strategies');
  assert.equal(guideTarget(3, 0), 'overlay');
  assert.equal(guideTarget(4, 0, (name) => name !== 'cost'), 'cost-header', 'sem selo: cabeçalho da coluna');
  assert.equal(guideTarget(1, 0, () => false), null, 'alvo sumido: sem destaque');
});
