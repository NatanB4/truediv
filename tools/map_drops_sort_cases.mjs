import assert from 'node:assert/strict';
import { before, test } from 'node:test';
import { useMapDrops } from '../overlay/src/dashboard/mapDrops.js';
import { setLanguage } from '../overlay/src/i18n/index.js';
import { component, mount, settle, text, vue } from './click_dom.mjs';

let MapDrops;
before(async () => {
  MapDrops = await component('dashboard/MapDrops.vue');
});

const item = (id, stats) => ({
  id,
  name: id,
  appearances: 3,
  frequency: 0.3,
  avg_quantity: 1,
  quantity: 3,
  unpriced: 0,
  ...stats,
});
const map = (area, items, loot = 9) => ({
  area,
  area_name: area,
  runs: 10,
  loot_per_map: loot,
  items,
  others: { value_per_map: 4, share: 0.4, quantity: 1, unpriced: 0 },
});

async function drops(t, maps) {
  const data = useMapDrops({ command() {} });
  const page = mount(() => vue.h(MapDrops, { maps: data.maps.value }));
  t.after(() => page.unmount());
  const request = (range) => data.request('all', range);
  async function reply(range, maps) {
    data.onMessage({ type: 'map_drops', session: 'all', range, maps });
    await settle();
  }
  request('all');
  await reply('all', maps);

  const table = () => page.find((el) => el.props.role === 'table');
  const rows = () =>
    table()
      .kids.filter((el) => el.props.role === 'row')
      .slice(1);
  return {
    ...page,
    table,
    request,
    reply,
    rowNames: () => rows().map((row) => text(row.kids[0])),
    valueOf: (name) =>
      text(
        rows()
          .find((row) => text(row.kids[0]) === name)
          .kids.filter((cell) => cell.props.role === 'cell')[3],
      ),
    activeColumn() {
      const heading = page.find((el) => el.props['aria-sort'] === 'descending');
      return heading ? text(heading).trim() : '';
    },
    choose: (label) => page.click(page.button(label)[0]),
  };
}

const other = 'Outros itens (menos de 3 aparições)';
const total = 'Loot por mapa';

test('Drops marks estimated quantities and values, with a localized explanation', async (t) => {
  t.after(() => setLanguage('pt-BR'));
  const estimated = map('Map A', [
    item('Estimated', { avg_quantity: 2, value_per_map: 2, estimated_runs: 1 }),
    item('Firm', { avg_quantity: 3, value_per_map: 3, estimated_runs: 0 }),
  ]);
  estimated.estimated_runs = 2;
  estimated.others.estimated_runs = 1;
  const firm = { ...map('Map B', [item('Firm', { value_per_map: 3, estimated_runs: 0 })]), estimated_runs: 0 };
  const page = await drops(t, [estimated, firm]);
  const summary = (area) => page.find((el) => el.props['data-area'] === area);
  const quantity = (name) =>
    page.find((el) => el.props.role === 'row' && el.kids[0] && text(el.kids[0]) === name).kids.filter((el) => el.props.role === 'cell')[2];

  assert.match(text(summary('Map A')), /~9/);
  assert.doesNotMatch(text(summary('Map B')), /~/);
  assert.match(text(quantity('Estimated')), /^~×2/);
  assert.match(text(quantity('Firm')), /^×3/);
  assert.match(page.valueOf('Estimated'), /^~/);
  assert.doesNotMatch(page.valueOf('Firm'), /~/);
  assert.match(text(page.table()), new RegExp(other.replace(/[()]/g, '\\$&') + '~4'));
  for (const [locale, hint] of [
    ['pt-BR', /pilhas estimadas/],
    ['en', /estimated stack counts/],
    ['ja', /スタック数/],
  ]) {
    setLanguage(locale);
    await settle();
    assert.match(quantity('Estimated').props.title, hint);
    assert.equal(quantity('Firm').props.title, undefined);
  }
});

test('Drops marks an uncertain value and exposes every price reason', async (t) => {
  const reasons = ['outside_range', 'low_volume', 'range_unknown', 'wide_range'];
  const page = await drops(t, [map('Map A', [item('Mixed', { value_per_map: 2, price_reasons: reasons })])]);
  assert.match(page.valueOf('Mixed'), /^~/);
  const warning = page.find((el) => el.props.role === 'cell' && el.props.title?.includes('Pouca atividade no mercado'));
  assert.ok(warning);
  for (const label of ['Preço fora da faixa da cotação', 'Faixa de preço indisponível', 'Faixa de preço ampla']) {
    assert.ok(warning.props.title.includes(label));
  }
});

test('Drops ranks known values first, including zero, and keeps unpriced items in their original order', async (t) => {
  const page = await drops(t, [
    map('Map A', [
      item('Missing', { unpriced: 3 }),
      item('Low', { value_per_map: 1 }),
      item('Null', { value_per_map: null }),
      item('Unquoted zero', { value_per_map: 0, unpriced: 3 }),
      item('High', { value_per_map: 3, unpriced: 1 }),
      item('Quoted zero', { value_per_map: 0 }),
    ]),
  ]);
  assert.deepEqual(page.rowNames(), ['High', 'Low', 'Quoted zero', 'Missing', 'Null', 'Unquoted zero', other, total]);
  assert.equal(page.activeColumn(), 'Valor por mapa');
  assert.equal(page.valueOf('Null'), '?');
});

const byRatio = map('Map A', [
  item('A', { value_per_map: 4, frequency: null }),
  item('B', { value_per_map: 1, share: 0.2, frequency: 0.3 }),
  item('C', { value_per_map: 0, share: 0, frequency: 0.8, unpriced: 3 }),
  item('D', { value_per_map: 2, share: 0.3, frequency: 0.4 }),
  item('E', { value_per_map: 6, share: null, frequency: undefined }),
]);

for (const [metric, label, orderedItems] of [
  ['shares', 'Fatia do loot', ['D', 'B', 'A', 'C', 'E']],
  ['frequencies', 'Aparece em', ['C', 'D', 'B', 'A', 'E']],
]) {
  test(`Drops ranks known ${metric} first and leaves Other items below every item`, async (t) => {
    const page = await drops(t, [byRatio]);
    await page.choose(label);
    assert.deepEqual(page.rowNames(), [...orderedItems, other, total]);
    assert.equal(page.activeColumn(), label);
  });
}

test('Drops does not show NaN percentages or lose known share bars when a ratio is missing', async (t) => {
  const page = await drops(t, [byRatio]);
  assert.doesNotMatch(text(page.table()), /NaN%/);
  assert.ok(
    page.find((el) => el.props.style?.width === '100.0%'),
    'the largest known share has a full bar',
  );
});

test('Drops falls back to Value per map when the selected map hides Share of loot', async (t) => {
  const items = [item('B', { value_per_map: 1, share: 0.2 }), item('A', { value_per_map: 4, share: 0.4 }), item('C', { unpriced: 3 })];
  const zeroValueItems = [item('Unpriced', { value_per_map: 0, share: 0, unpriced: 3 }), item('Quoted zero', { value_per_map: 0, share: 0 })];
  const noShares = {
    ...map('Map B', zeroValueItems, 0),
    others: { value_per_map: 0, quantity: 0, unpriced: 0 },
  };
  const page = await drops(t, [map('Map A', items), noShares]);
  await page.choose('Fatia do loot');
  await page.choose('Map B');
  assert.equal(page.button('Fatia do loot').length, 0);
  assert.equal(page.activeColumn(), 'Valor por mapa');
  assert.deepEqual(page.rowNames(), ['Quoted zero', 'Unpriced', total]);
  await page.choose('Map A');
  assert.equal(page.activeColumn(), 'Valor por mapa');
  await page.choose('Fatia do loot');
  page.request('week');
  await settle();
  await page.reply('week', [noShares]);
  assert.equal(page.activeColumn(), 'Valor por mapa');
});

test('Drops preserves a visible sort through map and period changes and translates its active heading', async (t) => {
  t.after(() => setLanguage('pt-BR'));
  const items = [item('A', { value_per_map: 4, share: 0.4 }), item('B', { value_per_map: 1, share: 0.1 }), item('C', { unpriced: 3 })];
  const maps = [map('Map A', items), map('Map B', items)];
  const page = await drops(t, maps);
  await page.choose('Fatia do loot');
  await page.choose('Map B');
  assert.equal(page.activeColumn(), 'Fatia do loot');
  page.request('week');
  await settle();
  assert.equal(page.table(), undefined);
  await page.reply('week', maps);
  for (const [locale, heading] of [
    ['pt-BR', 'Fatia do loot'],
    ['en', 'Share of loot'],
    ['ja', '戦利品の割合'],
  ]) {
    setLanguage(locale);
    await settle();
    assert.equal(page.activeColumn(), heading);
  }
});
