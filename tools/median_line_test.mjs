import assert from 'node:assert/strict';
import { before, test } from 'node:test';
import { renderer } from './render_kit.mjs';

let draw;
before(async () => {
  draw = await renderer({ MedianLine: 'components/MedianLine.vue' });
});

const sample = { kind: 'multiple', ratio: 2, median: 4, runs: 5, level: 79, area_name: 'Mapa de teste', confidence: 'firm' };

for (const compact of [false, true]) {
  test(`a revelação ${compact ? 'compacta' : 'completa'} marca a comparação com mediana estimada`, async () => {
    const { text } = await draw('MedianLine', { median: { ...sample, median_confidence: 'approx' }, compact });
    assert.match(text, /~2\.0× a sua mediana neste mapa/);
    assert.match(text, /aproximadamente 2\.0×.*Sua mediana: aproximadamente \+4\.00 div em 5 mapas\./);
    assert.equal(text.includes('mediana ~+4.00'), !compact);
  });
}

test('a revelação mantém o multiplicador e a referência da amostra firme sem marca', async () => {
  const { text } = await draw('MedianLine', { median: { ...sample, median_confidence: 'firm', confidence: 'approx' } });
  assert.match(text, /▲ 2\.0× a sua mediana neste mapa mediana \+4\.00$/);
  assert.doesNotMatch(text, /~|aproximadamente/);
});

test('a referência estimada recebe a marca mesmo sem multiplicador', async () => {
  const { text } = await draw('MedianLine', { median: { ...sample, kind: 'even', median_confidence: 'approx' } });
  assert.match(text, /● na sua mediana neste mapa mediana ~\+4\.00$/);
});

for (const [kind, delta, difference] of [
  ['above', 1.5, '+1.50 acima'],
  ['below', -1.5, '−1.50 abaixo'],
]) {
  test(`a revelação marca a diferença ${difference} para uma mediana estimada`, async () => {
    const comparison = { ...sample, kind, delta };
    const estimated = await draw('MedianLine', { median: { ...comparison, median_confidence: 'approx' } });
    const firm = await draw('MedianLine', { median: { ...comparison, median_confidence: 'firm' } });
    assert.ok(estimated.text.includes(`~${difference} da sua mediana`));
    assert.ok(estimated.text.includes(`aproximadamente ${difference} da sua mediana`));
    assert.ok(firm.text.includes(`${difference} da sua mediana`));
    assert.doesNotMatch(firm.text, /~|aproximadamente/);
  });
}
