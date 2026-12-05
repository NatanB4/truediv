import assert from 'node:assert/strict';
import { before, test } from 'node:test';
import { renderer } from './render_kit.mjs';

let draw;
before(async () => {
  draw = await renderer({ MapsView: 'dashboard/MapsView.vue', MapLog: 'dashboard/MapLog.vue' });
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
    assert.equal(text.match(/Inventário (.*?) Última grade completa lida no Refúgio/)?.[1], expected);
  });
}

test('o valor da base continua visível com legenda correta durante a volta parcial', async () => {
  const live = { inventory_value: 0.5, capture: { phase: 'pending', reason: 'tooltip_partial', return_pending: true } };
  const { text } = await draw('MapsView', { ...viewProps, live });
  assert.match(text, /Inventário 0,50 div Última grade completa lida no Refúgio/);
});

test('o histórico mostra o mapa antigo marcado, sem inventar números', async () => {
  const { html, text } = await draw('MapLog', {
    range: 'all',
    incompleteRuns: [{ key: 4, started_at: '2026-11-25T09:00:00-03:00', name: null, entries: null, deaths: null, loot_divine: null, seconds: null }],
  });
  assert.match(text, /Mapas 1/);
  assert.match(text, /Área desconhecida.*Registro incompleto.*25\/11/);
  assert.doesNotMatch(text, /Nenhum mapa gravado ainda/);
  assert.match(html, /data-incomplete-map[^]*?<\/div>/);
  assert.doesNotMatch(html.match(/<div[^>]*data-incomplete-map[^]*?<\/div>/)?.[0] ?? '', /0,00|\b1 div\b/);
});
