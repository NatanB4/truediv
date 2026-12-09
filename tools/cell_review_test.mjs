import assert from 'node:assert/strict';
import { test } from 'node:test';
import { CELL_REPLY, createCellReview, waystoneLevels } from '../overlay/src/dashboard/cellReview.js';
import { language, setLanguage } from '../overlay/src/i18n/index.js';
import { component, focus, mount, settle, text, vue } from './click_dom.mjs';

test('os níveis vêm do catálogo, em ordem numérica, um por nível mesmo que haja artes alternativas', () => {
  const rows = waystoneLevels([
    {
      id: 't10',
      name: 'Waystone (Tier 10)',
      stackable: false,
      value_divine: null,
    },
    { id: 'other', name: 'Orb (Tier 4)', stackable: false, value_divine: 12 },
    {
      id: 't2-old',
      name: 'Waystone (Tier 2)',
      stackable: false,
      value_divine: null,
    },
    { id: 't2', name: 'Waystone (Tier 2)', stackable: false, value_divine: 0 },
    {
      id: 'fake',
      name: 'Waystone (Tier 9)',
      stackable: true,
      value_divine: 12,
    },
  ]);
  assert.deepEqual(
    rows.map(({ level, id, value_divine }) => [level, id, value_divine]),
    [
      [2, 't2', 0],
      [10, 't10', null],
    ],
  );
});

test('o pedido trava até a resposta correspondente ou o prazo, e uma resposta antiga não libera o próximo', () => {
  let tick;
  let id = 0;
  let timeouts = 0;
  const sent = [];
  const review = createCellReview({
    send: (...args) => sent.push(args),
    onTimeout: () => timeouts++,
    makeId: () => String(++id),
    timers: {
      setTimeout(callback) {
        tick = callback;
        return 1;
      },
      clearTimeout() {
        tick = null;
      },
    },
  });
  assert.equal(review.submit('cell_label', { id: 8, item_id: 't2', quantity: 1 }), true);
  assert.equal(review.submit('cell_dismiss', { id: 8, confirm: true }), false);
  assert.deepEqual(sent, [['cell_label', { id: 8, item_id: 't2', quantity: 1, cell_request_id: '1' }]]);
  tick();
  assert.equal(timeouts, 1);
  assert.equal(review.submit('cell_dismiss', { id: 8, confirm: true }), true);
  assert.equal(review.answer({ cell_request_id: '1', type: 'notice' }), false);
  assert.equal(review.submit('cell_dismiss', { id: 8, confirm: true }), false);
  assert.equal(review.answer({ cell_request_id: '2', type: 'error' }), true);
  assert.equal(tick, null);
  assert.equal(review.submit('cell_restore', { id: 8 }), true);
  review.close();
  assert.equal(review.answer({ cell_request_id: '3', type: 'notice' }), false);
});

const catalog = [
  { id: 'orb', name: 'Orb QA', stackable: true },
  { id: 'unique', name: 'Unique QA', stackable: false },
];

async function openReview(t, { maxQuantity = 12, initialQuantity = 2, suggested = {} } = {}) {
  globalThis.Document = class {};
  globalThis.ShadowRoot = class {};
  t.after(() => {
    delete globalThis.Document;
    delete globalThis.ShadowRoot;
  });
  const UnknownCells = await component('dashboard/UnknownCells.vue');
  const reply = vue.ref(null);
  const sent = [];
  const view = mount(() =>
    vue.h({
      setup() {
        vue.provide(CELL_REPLY, reply);
        return () =>
          vue.h(UnknownCells, {
            cells: [
              {
                id: 8,
                entry: 1,
                status: 'pending',
                quantity: initialQuantity,
                ...suggested,
              },
            ],
            catalog,
            maxQuantity,
            onCommand: (command, payload) => sent.push({ command, payload }),
          });
      },
    }),
  );
  t.after(view.unmount);
  const tile = view.find(({ tag, props }) => tag === 'button' && 'aria-expanded' in props);
  await view.click(tile);
  const picker = () => view.find(({ props }) => props.role === 'combobox');
  const quantity = () => view.find(({ props }) => props.type === 'number');
  return {
    view,
    tile,
    picker,
    quantity,
    reply,
    sent,
    async choose(name) {
      picker().props['onUpdate:modelValue'](name);
      picker().props.onInput();
      await settle();
      view.find((node) => node.props.role === 'option' && text(node).includes(name)).props.onMousedown({ preventDefault() {} });
      await settle();
    },
    async typeQuantity(value) {
      quantity().props['onUpdate:modelValue'](value);
      await settle();
    },
  };
}

test('o tipo da célula dá o nome localizado à Pedra-guia pendente, inclusive em respostas antigas', async (t) => {
  const previous = language.value;
  t.after(() => setLanguage(previous));
  const { view } = await openReview(t, { initialQuantity: 1, suggested: { waystone: true, name: 'Waystone, nível a confirmar' } });
  for (const [locale, label] of [
    ['pt-BR', 'Pedra-guia, entrada 1'],
    ['ja', 'ウェイストーン、入場 1'],
    ['en', 'Waystone, entry 1'],
  ]) {
    setLanguage(locale);
    await settle();
    const tile = view.find(({ props }) => props['data-focus'] === 'unread-cell');
    assert.ok(tile.props['aria-label'].startsWith(label), tile.props['aria-label']);
  }
});

test('a confirmed count exposes the saved label instead of the pending prompt', async (t) => {
  const { tile } = await openReview(t, {
    initialQuantity: null,
    suggested: { status: 'labeled', label: { name: 'Orb QA', quantity: 7 } },
  });
  assert.match(tile.props['aria-label'], /Orb QA ×7/);
  assert.doesNotMatch(tile.props['aria-label'], /Quantidade a confirmar/);
});

test('a quantidade inválida mostra o limite de 9999 informado pelo motor', async (t) => {
  const editor = await openReview(t, { maxQuantity: 9999 });
  await editor.choose('Orb QA');
  await editor.typeQuantity(10000);
  assert.equal(editor.quantity().props.max, 9999);
  assert.match(text(editor.view.find(({ props }) => props.role === 'status')), /entre 1 e 9999/);
  assert.equal(editor.view.button('Entrar no loot')[0].disabled, true);
});

test('uma linha antiga mantém a quantidade da base como contexto e pede o quanto entra no loot', async (t) => {
  const editor = await openReview(t, {
    initialQuantity: null,
    suggested: { item_id: 'orb', name: 'Orb QA', before_quantity: 8 },
  });
  const status = () => text(editor.view.find(({ props }) => props.role === 'status'));
  assert.equal(editor.picker().value, 'Orb QA');
  assert.match(status(), /Orb QA\. Na base havia 8 deste item\. Informe quantas unidades devem entrar no loot/);
  await editor.typeQuantity(2);
  await editor.view.click(editor.view.button('Entrar no loot')[0]);
  assert.equal(editor.sent[0].payload.quantity, 2);
});

test('uma célula extra antiga só confirma a quantidade e não promete entrar no loot', async (t) => {
  const editor = await openReview(t, {
    initialQuantity: null,
    suggested: { item_id: 'orb', name: 'Orb QA', confidence_only: true },
  });
  const status = () => text(editor.view.find(({ props }) => props.role === 'status'));
  assert.match(status(), /Informe quantas unidades há nesta célula/);
  assert.doesNotMatch(status(), /entrar no loot/);
  assert.equal(editor.view.button('Entrar no loot').length, 0);
  await editor.typeQuantity(2);
  await editor.view.click(editor.view.button('Confirmar quantidade')[0]);
  assert.equal(editor.sent[0].payload.quantity, 2);
});

for (const [side, moment] of [
  ['base', /Antes de entrar no mapa/],
  ['return', /Na volta do mapa/],
]) {
  test(`a revisão de pilha envia a contagem da célula ${side}`, async (t) => {
    const editor = await openReview(t, {
      initialQuantity: null,
      suggested: { item_id: 'orb', name: 'Orb QA', stack_side: side },
    });
    const status = () => text(editor.view.find(({ props }) => props.role === 'status'));
    assert.match(editor.tile.props['aria-label'], moment);
    assert.match(status(), /Informe quantas unidades há nesta célula/);
    assert.equal(editor.picker(), undefined);
    await editor.typeQuantity(2);
    await editor.view.click(editor.view.button('Confirmar quantidade')[0]);
    assert.equal(editor.sent[0].payload.quantity, 2);
  });
}

test('a revisão de pilha em japonês usa o mesmo termo para célula em todo o painel', async (t) => {
  const previous = language.value;
  t.after(() => setLanguage(previous));
  setLanguage('ja');
  const { view } = await openReview(t, {
    initialQuantity: null,
    suggested: { item_id: 'orb', name: 'Orb QA', stack_side: 'return' },
  });
  assert.match(text(view.find(({ props }) => props.role === 'status')), /このセルにあるアイテムの個数を入力してください/);
});

test('o editor usa o teto informado e preserva o rótulo até a confirmação do motor', async (t) => {
  const editor = await openReview(t);
  const { view, reply, sent } = editor;
  const button = () => view.button('Entrar no loot')[0];

  await editor.choose('Orb QA');
  for (const invalid of [13, true, Infinity, NaN, 1.5, 0]) {
    await editor.typeQuantity(invalid);
    assert.equal(button().disabled, true, `quantidade inválida: ${invalid}`);
  }
  assert.match(text(view.find(({ props }) => props.role === 'status')), /entre 1 e 12/);
  assert.deepEqual(sent, []);

  await editor.typeQuantity(12);
  await view.click(button());
  assert.equal(sent[0].payload.quantity, 12);
  assert.ok(editor.quantity());
  reply.value = {
    type: 'error',
    message: 'Erro sintético do motor',
    cell_request_id: sent[0].payload.cell_request_id,
  };
  await settle();
  assert.equal(editor.picker().value, 'Orb QA');
  assert.equal(Number(editor.quantity().value), 12);
  assert.equal(text(view.find(({ props }) => props.role === 'alert')), 'Erro sintético do motor');

  await view.click(button());
  reply.value = {
    type: 'notice',
    cell_request_id: sent[1].payload.cell_request_id,
  };
  await settle();
  assert.equal(editor.quantity(), undefined);
});

test('voltar para um item empilhável recupera a quantidade digitada', async (t) => {
  const editor = await openReview(t);
  await editor.choose('Orb QA');
  await editor.typeQuantity(7);
  await editor.choose('Unique QA');
  assert.equal(editor.quantity().disabled, true);
  assert.equal(Number(editor.quantity().value), 1);
  assert.match(text(editor.view.find(({ props }) => props.role === 'status')), /O recorte mostra pilha 2/);
  await editor.choose('Orb QA');
  assert.equal(Number(editor.quantity().value), 7);
});

test('quantidade a confirmar mantém o valor digitado e o teto ao voltar para um item empilhável', async (t) => {
  const editor = await openReview(t, { maxQuantity: 8, initialQuantity: null });
  const { view, sent } = editor;
  const button = () => view.button('Entrar no loot')[0];
  const status = () => text(view.find(({ props }) => props.role === 'status'));

  assert.equal(editor.quantity().value, '');
  assert.equal(editor.quantity().props.max, 8);
  await editor.choose('Orb QA');
  assert.match(status(), /Quantidade a confirmar/);
  assert.equal(button().disabled, true);

  await editor.typeQuantity(9);
  await editor.choose('Unique QA');
  assert.equal(editor.quantity().disabled, true);
  assert.equal(Number(editor.quantity().value), 1);
  await editor.choose('Orb QA');
  assert.equal(Number(editor.quantity().value), 9);
  assert.match(status(), /entre 1 e 8/);
  assert.equal(button().disabled, true);
  await view.click(button());
  assert.deepEqual(sent, []);

  await editor.typeQuantity(8);
  await view.click(button());
  assert.equal(sent[0].payload.quantity, 8);
});

test('Esc fecha a busca primeiro e depois fecha o editor e devolve o foco ao recorte', async (t) => {
  const { view, tile, picker } = await openReview(t);
  function escape() {
    let stopped = false;
    const event = {
      key: 'Escape',
      preventDefault() {},
      stopPropagation() {
        stopped = true;
      },
    };
    for (let node = picker(); node && !stopped; node = node.parent) {
      const handlers = [node.props.onKeydown].flat().filter(Boolean);
      for (const handler of handlers) handler(event);
    }
  }

  picker().focus();
  picker().props.onFocus();
  await settle();
  assert.ok(view.find(({ props }) => props.role === 'listbox'));
  escape();
  await settle();
  assert.equal(
    view.find(({ props }) => props.role === 'listbox'),
    undefined,
  );
  assert.ok(picker());
  escape();
  await settle();
  assert.ok(!picker(), 'o segundo Esc deve fechar o editor');
  assert.ok(focus() === tile, 'o foco deve voltar ao recorte');
});
