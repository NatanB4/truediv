import assert from 'node:assert/strict';
import { test } from 'node:test';
import { setLanguage } from '../overlay/src/i18n/index.js';
import { component, mount, settle, text, vue } from './click_dom.mjs';

const loot = ['Exalted Orb', 'Regal Orb', 'Vaal Orb', 'Chaos Orb', 'Orb of Alchemy', 'Orb of Chance', 'Divine Orb'].map((name, id) => ({
  id: String(id),
  name,
  quantity: id + 2,
  low: id + 0.25,
  high: id + 1.75,
  unit: id + 1,
  total: (id + 2) * (id + 1),
  reason: id < 6 ? 'wide_range' : null,
}));
const run = {
  started_at: '2026-12-05T20:00:00-03:00',
  seed: 1,
  state: 'confirmed',
  loot,
};
const reason = (code, items, count = items.length) => ({ code, count, items });
const details = {
  ...run,
  confidence: {
    level: 'approx',
    reasons: [reason('wide_range', loot.slice(0, 6))],
  },
};

async function review(context, map, check) {
  const storage = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
  const previousWindow = globalThis.window;
  globalThis.window = { addEventListener() {}, removeEventListener() {} };
  Object.defineProperty(globalThis, 'localStorage', {
    configurable: true,
    value: { getItem: () => null },
  });
  context.after(() => {
    if (storage) Object.defineProperty(globalThis, 'localStorage', storage);
    else delete globalThis.localStorage;
  });
  const RunCheck = await component('dashboard/RunCheck.vue');
  const screen = mount(() => vue.h(RunCheck, { run: map, check: check?.value }));
  context.after(() => {
    screen.unmount();
    globalThis.window = previousWindow;
    setLanguage('pt-BR');
  });
  return screen;
}

test('map review names the first five uncertain loot items with quantities and saved price ranges, and expands', async (context) => {
  const screen = await review(context, details);
  for (const [language, more, unit] of [
    ['pt-BR', 'Mostrar mais 1 itens', 'Div/un'],
    ['en', 'Show 1 more items', 'Div/unit'],
    ['ja', '残り1件を表示', 'Div/個'],
  ]) {
    setLanguage(language);
    await settle();
    const expand = screen.button(more)[0];
    assert.equal(expand?.props['aria-expanded'], 'false');
    const list = screen.find((node) => node.tag === 'ul' && node.props.id === expand.props['aria-controls']);
    const amount = (value) => value.toFixed(2).replace('.', language === 'pt-BR' ? ',' : '.');
    const assertRows = (count) => {
      const rows = list.kids.filter((node) => node.tag === 'li');
      assert.equal(rows.length, count);
      for (const [index, row] of rows.entries()) {
        const { name, quantity, low, high } = loot[index];
        assert.deepEqual(row.kids.filter((node) => node.tag === 'span').map(text), [name, `×${quantity}${amount(low)}–${amount(high)} ${unit}`]);
      }
    };
    assertRows(5);
    await screen.click(expand);
    assert.equal(expand.props['aria-expanded'], 'true');
    assertRows(6);
    await screen.click(expand);
    assertRows(5);
  }
});

test('map review shows other named reasons and keeps a legacy warning count-only', async (context) => {
  setLanguage('en');
  const screen = await review(context, {
    ...run,
    confidence: {
      level: 'unknown',
      reasons: [
        reason('unpriced', [{ id: 'a', name: 'Lesser Iron Rune', quantity: 2 }]),
        reason(
          'unnamed_unique',
          [
            {
              id: 'unique_unidentified',
              name: 'Único a confirmar',
              quantity: 2,
            },
          ],
          2,
        ),
        reason('cost_unpriced', [{ id: 'b', name: 'Trial key', quantity: 1 }]),
        { code: 'wide_range', count: 5 },
      ],
    },
  });
  const section = text(screen.find((node) => node.tag === 'section'));
  for (const name of ['Lesser Iron Rune', 'Unconfirmed unique', 'Trial key']) assert.ok(section.includes(name), name);
  assert.match(section, /5 items with uncertain prices/);
  assert.doesNotMatch(section, /Exalted Orb|Único a confirmar/);
});

test('the selected map loot shows localized price warnings from its saved rows even when warning details are count-only', async (context) => {
  const LootPanel = await component('dashboard/LootPanel.vue');
  const selected = vue.shallowRef(true);
  const items = loot.map((item, index) => (index === 5 ? { ...item, name: item.id } : item));
  const screen = mount(() =>
    vue.h(LootPanel, {
      items,
      selected: selected.value,
    }),
  );
  context.after(() => {
    screen.unmount();
    setLanguage('pt-BR');
  });
  for (const [language, warning] of [
    ['pt-BR', 'Preço incerto'],
    ['en', 'Uncertain price'],
    ['ja', '価格が不確か'],
  ]) {
    setLanguage(language);
    await settle();
    for (const id of [0, 1, 2, 3, 4]) {
      const card = screen.button(loot[id].name)[0];
      assert.ok(text(card).includes(warning), loot[id].name);
    }
    assert.ok(!text(screen.button(loot[6].name)[0]).includes(warning));
  }
  selected.value = false;
  await settle();
  assert.ok(!text(screen.button(loot[0].name)[0]).includes('価格が不確か'));
});

test('cell warnings use the review response for the selected map only', async (context) => {
  const warningItems = { dismissed: [{ id: 'chaos', name: 'Chaos Orb' }] };
  const check = vue.shallowRef({
    started_at: run.started_at,
    seed: 2,
    warning_items: warningItems,
  });
  const map = {
    ...run,
    confidence: { level: 'approx', reasons: [{ code: 'dismissed', count: 1 }] },
  };
  const screen = await review(context, map, check);
  const section = () => text(screen.find((node) => node.tag === 'section'));
  assert.doesNotMatch(section(), /Chaos Orb/);
  check.value = { ...check.value, seed: run.seed };
  await settle();
  assert.match(section(), /Chaos Orb/);
});
