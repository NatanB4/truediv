// Testes do guia da primeira sessão (overlay/src/mascot-guide.js).
// Rodar: node --test tools/mascot_guide_test.mjs
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { GUIDE_LENGTH, guideCanRun, guideLine, guideNext, guideNextLabel, guideTarget } from '../overlay/src/mascot-guide.js';
import { GUIDE_STEPS } from '../overlay/src/mascot-texts.js';
import { setLanguage } from '../overlay/src/i18n/index.js';
import ptBR from '../overlay/src/i18n/pt-BR/mascot.js';
import en from '../overlay/src/i18n/en/mascot.js';
import ja from '../overlay/src/i18n/ja/mascot.js';
import './mascot_lifecycle_cases.mjs';

test('6 passos, até 2 balões de até 60 caracteres, com e sem o Breu nos três idiomas', (context) => {
  context.after(() => setLanguage('pt-BR'));
  assert.equal(GUIDE_LENGTH, 6);
  const plainKeys = [
    'mascot.guide.text.hello.1', 'mascot.guide.text.hello.2', 'mascot.guide.text.loot.1', 'mascot.guide.loot.2',
    'mascot.guide.session.1', 'mascot.guide.session.2', 'mascot.guide.overlay.1', 'mascot.guide.overlay.2',
    'mascot.guide.text.trust.1', 'mascot.guide.trust.2', 'mascot.guide.text.hide.1', 'mascot.guide.text.hide.2',
  ];
  for (const [locale, catalog] of [['pt-BR', ptBR], ['en', en], ['ja', ja]]) {
    setLanguage(locale);
    let index = 0;
    for (const [step, { lineKeys, targets }] of GUIDE_STEPS.entries()) {
      assert.ok(lineKeys.length >= 1 && lineKeys.length <= 2);
      assert.equal(targets.length, lineKeys.length);
      for (const [line, key] of lineKeys.entries()) {
        for (const [mascotMode, expectedKey] of [['on', key], ['off', plainKeys[index]]]) {
          const actual = guideLine({ mascotMode, guide: 'running' }, 1, step, line);
          assert.ok(catalog[expectedKey], expectedKey);
          assert.equal(actual, catalog[expectedKey]);
          assert.ok([...actual].length <= 60, expectedKey);
        }
        index += 1;
      }
    }
  }
});

test('quando abre', () => {
  assert.equal(guideCanRun({ guide: 'new', location: 'hideout', sessionId: 1 }), true);
  assert.equal(guideCanRun({ guide: 'paused', location: 'unknown', sessionId: 1 }), true);
  assert.equal(guideCanRun({ guide: 'new', location: 'map', sessionId: 1 }), false, 'nunca no mapa');
  assert.equal(guideCanRun({ guide: 'done', location: 'hideout', sessionId: 1 }), false);
  assert.equal(guideCanRun({ guide: 'new', location: 'hideout', sessionId: null }), false, 'espera uma sessão confirmada');
});

test('avança balão a balão e termina no último', () => {
  let at = [0, 0];
  let count = 1;
  while (guideNext(...at)) {
    at = guideNext(...at);
    count += 1;
  }
  assert.equal(
    count,
    GUIDE_STEPS.reduce((sum, step) => sum + step.lineKeys.length, 0),
  );
  assert.deepEqual(at, [5, 1]);
  assert.equal(guideNextLabel(5, 1), 'Concluir');
  assert.equal(guideNextLabel(0, 0), 'Próximo');
});

test('alvos: o controle do overlay no passo 4 e o substituto sem mapas', () => {
  assert.equal(guideTarget(0, 0), null, 'apresentação no centro');
  assert.equal(guideTarget(2, 0), 'session');
  assert.equal(guideTarget(2, 1), 'strategies');
  assert.equal(guideTarget(3, 0), 'overlay');
  assert.equal(
    guideTarget(4, 0, (name) => name !== 'cost'),
    'cost-header',
    'sem selo: cabeçalho da coluna',
  );
  assert.equal(
    guideTarget(1, 0, () => false),
    null,
    'alvo sumido: sem destaque',
  );
});

test('a tabela do guia documenta as duas falas em cada passo', () => {
  const docs = readFileSync(new URL('../docs/mascote-guia.md', import.meta.url), 'utf8');
  const rows = [...docs.matchAll(/^\| \d+ \| [^|]+\| ([^|]+)\|/gm)];
  assert.deepEqual(
    rows.map(([, balloons]) => [...balloons.matchAll(/"([^"]+)"/g)].map(([, line]) => line)),
    GUIDE_STEPS.map(({ lineKeys }) => lineKeys.map((key) => ptBR[key])),
  );
});
