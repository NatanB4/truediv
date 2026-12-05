// Tests for cost per use of tablets and waystones (overlay/src/costs.js). Run: node --test tools/costs_test.mjs
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { cacheCatalog, componentPrice, componentUnpriced, costUnpricedText, sourceText, tabletKey, useText, usesLeft } from '../overlay/src/costs.js';
import { COST_LIMITS, componentNeedsFix, lineTotal } from '../overlay/src/costs.js';

const TABLET = { kind: 'tablet', label: 'Breach Tablet', price: 2, unit: 'div', uses: 10, quantity: 1, item_id: 'tablet:Breach' };

test('a linha do mapa diz de onde veio o preço e qual uso do tablet', () => {
  assert.equal(sourceText({ source: 'cache' }), 'cotação do cache');
  assert.equal(sourceText({ source: 'manual' }), 'preço informado');
  assert.equal(sourceText({}), null); // cost saved before the source
  assert.equal(useText({ use: 3, uses: 10 }), 'uso 3 de 10');
  assert.equal(useText({ use: null, uses: 10 }), null);
});

test('cotação do cache vale no lugar do preço digitado; sem cotação, vale o digitado', () => {
  const quotes = new Map([['tablet:Breach', { value_divine: 0.5 }]]);
  assert.deepEqual(componentPrice(TABLET, quotes, 500), { perUse: 0.05, fromCache: true });
  assert.deepEqual(componentPrice(TABLET, new Map(), 500), { perUse: 0.2, fromCache: false });
  const zero = new Map([['tablet:Breach', { value_divine: 0 }]]);
  assert.equal(componentPrice(TABLET, zero, 500).fromCache, false);
  const waystone = { kind: 'manual', label: 'Waystone', price: 100, unit: 'ex', quantity: 1 };
  assert.equal(componentPrice(waystone, quotes, 500).perUse, 0.2);
});

test('sem cotação ou sem a taxa Ex/Div o componente fica fora do custo: não custa 0 nem vale 1 ex = 1 div', () => {
  const catalog = new Map([
    ['chaos', { value_divine: 0.1 }],
    ['rune', { value_divine: 0 }],
  ]);
  const quotes = new Map([['tablet:Breach', { value_divine: 0.5 }]]);
  const waystone = { kind: 'manual', label: 'Waystone', price: 60, unit: 'ex', quantity: 1 };
  assert.equal(componentPrice(waystone, new Map(), 0).perUse, 0); // before: 60 ex became 60 div
  assert.equal(componentUnpriced(waystone, catalog, new Map(), 0), true);
  assert.equal(componentUnpriced(waystone, catalog, new Map(), 400), false);
  assert.equal(componentUnpriced({ ...waystone, unit: 'div' }, catalog, new Map(), 0), false);
  assert.equal(componentUnpriced({ ...TABLET, unit: 'ex' }, catalog, quotes, 0), false); // the cached price is already in div
  assert.equal(componentUnpriced({ kind: 'catalog', item_id: 'chaos', quantity: 4 }, catalog, quotes, 400), false);
  assert.equal(componentUnpriced({ kind: 'catalog', item_id: 'rune', quantity: 1 }, catalog, quotes, 400), true);
  assert.equal(componentUnpriced({ kind: 'catalog', item_id: '', quantity: 1 }, catalog, quotes, 400), false); // no item selected yet
  assert.equal(costUnpricedText(0), '');
  assert.equal(costUnpricedText(1), '1 item sem cotação agora: fora do custo (não custa 0)');
  assert.equal(costUnpricedText(2), '2 itens sem cotação agora: fora do custo (não custam 0)');
});

test('usos decimais gravados: a tela conta e cobra pela parte inteira, como o motor (F16)', () => {
  // 10 div and 2.5 uses: the engine counts 2-map cycles; the UI showed 4.0 per map (8 out of 10 in the cycle).
  const decimal = { ...TABLET, item_id: undefined, price: 10, uses: 2.5 };
  assert.equal(componentPrice(decimal, new Map(), 500).perUse, 5);
  assert.equal(componentPrice({ ...decimal, uses: 1.9 }, new Map(), 500).perUse, 10);
  assert.equal(componentPrice({ ...decimal, uses: 0.5 }, new Map(), 500).perUse, 10);
  const quotes = new Map([['tablet:Breach', { value_divine: 3 }]]);
  assert.equal(componentPrice({ ...decimal, item_id: 'tablet:Breach' }, quotes, 500).perUse, 1.5);
  assert.equal(usesLeft({ uses: 2.5, uses_spent: 0 }), 2);
  assert.equal(usesLeft({ uses: 2.5, uses_spent: 2 }), 0);
  assert.equal(componentNeedsFix(decimal), false); // does not disappear or become "unpriced": the engine keeps charging
});

test('zero without a linked quote is free and zero with a missing linked quote is unpriced', () => {
  for (const unit of ['div', 'ex']) {
    const linked = { ...TABLET, price: 0, unit };
    const free = { ...linked, item_id: undefined };
    assert.equal(componentPrice(free, new Map(), 0).perUse, 0);
    assert.equal(componentUnpriced(free, new Map(), new Map(), 0), false);
    assert.equal(componentUnpriced(linked, new Map(), new Map(), 500), true);
  }
});

test('usos do tablet atual e chave igual à do motor', () => {
  assert.equal(usesLeft({ uses: 10, uses_spent: 3 }), 7);
  assert.equal(usesLeft({ uses: 10, uses_spent: 12 }), 0);
  assert.equal(usesLeft({ uses: 10 }), 10);
  assert.equal(tabletKey(4, TABLET), '4:tablet:Breach');
  assert.equal(tabletKey(4, { label: 'Tablet' }), '4:Tablet');
});

test('só tablets e waystones do catálogo ampliado servem de cotação', () => {
  const items = [
    { id: 'tablet:Breach', category: 'Tábuas' },
    { id: 'waystone:T15', category: 'Waystones' },
    { id: 'unique:Mageblood', category: 'Únicos' },
    { id: 'divine', category: 'Currency' },
  ];
  assert.deepEqual(
    cacheCatalog(items).map((i) => i.id),
    ['tablet:Breach', 'waystone:T15'],
  );
});

test("C2: componente fora do teto ou com valor que não é número pede correção e fica sem cotação", () => {
  const manual = { kind: "manual", label: "W", unit: "ex", price: 10, quantity: 1 };
  assert.equal(componentNeedsFix(manual), false);
  assert.equal(componentNeedsFix({ ...manual, price: 1e308 }), true); // saved before the cap (the engine kept the value)
  assert.equal(componentNeedsFix({ ...manual, price: null, invalid: true }), true); // the non-finite value arrives as null
  assert.equal(componentNeedsFix({ ...manual, quantity: COST_LIMITS.quantity + 1 }), true);
  assert.equal(componentNeedsFix({ ...manual, unit: "div", price: COST_LIMITS.price.div + 1 }), true);
  assert.equal(componentNeedsFix({ kind: "tablet", label: "T", unit: "div", price: 1, quantity: 1, uses: 0 }), true);
  assert.equal(componentNeedsFix({ kind: "catalog", item_id: "chaos", quantity: 3 }), false);
  assert.equal(componentUnpriced({ ...manual, price: 1e308 }, new Map(), new Map(), 500), true);
});

test("C2: o custo do rascunho nunca mostra Infinity", () => {
  assert.equal(lineTotal(2, 3), 6);
  assert.equal(lineTotal(1e308, 1e10), null);
  assert.equal(lineTotal(Number.NaN, 1), null);
  assert.equal(lineTotal(-1, 1), null);
});
