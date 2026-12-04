import assert from 'node:assert/strict';
import { before, test } from 'node:test';
import { renderer } from './render_kit.mjs';

let draw;
before(async () => {
  draw = await renderer({ MapsView: 'dashboard/MapsView.vue' });
});

const viewProps = {
  range: 'all',
  sessionActive: true,
  history: {
    totals: { value: {} },
    cumulative: { value: [] },
    confidence: { value: null },
    waiting: { value: false },
    selectedRun: { value: null },
    runs: { value: [] },
    historyTotal: { value: 0 },
    selected: { value: null },
    loading: { value: false },
  },
};

for (const [scenario, live, expected] of [
  ['grade parcialmente cotada', { inventory_value: 2, inventory_unpriced: true }, '2,00 ? div'],
  ['grade sem item cotado', { inventory_value: null, inventory_unpriced: true }, '— ?'],
  ['grade vazia', { inventory_value: 0, inventory_unpriced: false }, '0,00 div'],
  ['grade toda cotada', { inventory_value: 2, inventory_unpriced: false }, '2,00 div'],
  ['grade ainda não lida', { inventory_value: null }, '— div'],
]) {
  test(`o cartão Inventário mostra o valor da ${scenario}`, async () => {
    const { text } = await draw('MapsView', { ...viewProps, live });
    assert.equal(text.match(/Inventário (.*?) Última grade lida no Refúgio/)?.[1], expected);
  });
}
