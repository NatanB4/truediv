// QA for session commands: click locks, the undo queue, dialog backdrops, and the Esc stack.
// Run: node --test tools/dashboard_interactions_test.mjs
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { h, nextTick, reactive, ref } from '../overlay/node_modules/vue/index.mjs';
import { useRunHistory } from '../overlay/src/dashboard/useRunHistory.js';
import { usePriceReliability } from '../overlay/src/dashboard/priceReliability.js';
import { mount } from './click_dom.mjs';
import { sessionImagesText } from '../overlay/src/dashboard/captureDialog.js';
import { setLanguage } from '../overlay/src/i18n/index.js';
import './rate_components.mjs'; // Div/h in the real components (runs here so the package.json test list stays unchanged)
import { createClickGuard, createPending } from '../overlay/src/dashboard/clickGuard.js';
import { dialogStack, handFocus, tabStops, trapTarget, useBackdrop } from '../overlay/src/dashboard/dialog.js';
import { popUndo, pushUndo, UNDO_KEEP } from '../overlay/src/dashboard/undoQueue.js';
import './dashboard_action_locks.mjs'; // locks until response and Undo (runs here so the package.json test list stays unchanged)
import './map_drops_sort_cases.mjs';
import { DB_PROBLEM_EXIT, engineStatusStep, restartLeft } from '../overlay/src/engineHealth.js';
import {
  SECTIONS,
  SETTING_INDEX,
  groupedSections,
  normalizeQuery,
  resolveSectionId,
  searchSettings,
  sectionById,
} from '../overlay/src/dashboard/settings/settingsIndex.js';

function clock() {
  const state = { t: 1000 };
  return { now: () => state.t, advance: (ms) => (state.t += ms) };
}

test('a timed-out price write stays locked until a correlated read after the write', (context) => {
  context.mock.timers.enable({ apis: ['setTimeout'] });
  const sent = [];
  const live = reactive({ price_confirmations: [] });
  let reliability;
  const Harness = {
    setup() {
      reliability = usePriceReliability({ command: (cmd, fields) => sent.push([cmd, fields]) }, live, () => {});
      return () => null;
    },
  };
  const screen = mount(() => h(Harness));
  context.after(() => screen.unmount());
  const row = { item_id: 'chaos', league: 'Test', source: 'community', unit: 2, started_at: '2026-01-01T00:00:00+00:00', seed: 7 };
  reliability.change(row);
  const id = sent[0][1].price_request_id;
  assert.equal(sent[0][0], 'price_confirm');
  assert.deepEqual(sent[0][1], { item_id: 'chaos', league: 'Test', source: 'community', unit: 2, price_request_id: id });
  context.mock.timers.tick(10_000);
  reliability.change(row);
  assert.deepEqual(sent.map(([command]) => command), ['price_confirm', 'price_confirmation_status']);
  assert.ok(reliability.write.pending);
  reliability.onMessage({ type: 'price_reliability', price_request_id: id });
  reliability.onMessage({ type: 'price_confirmation_status', price_request_id: 'another request', price_confirmations: [] });
  assert.ok(reliability.write.pending);
  reliability.onMessage({ type: 'price_confirmation_status', price_request_id: id, price_confirmations: [row], price_reliability_revision: 1 });
  assert.equal(reliability.write.pending, null);
  assert.deepEqual(live.price_confirmations, [row]);
});

test('uma revisão de prévias atualiza até o histórico de outra sessão e conserva a seleção', async () => {
  const live = reactive({ runs: [], reading_records_revision: 1 });
  const calls = [];
  const sessions = { scope: ref(12), isActive: ref(false) };
  const history = useRunHistory({ command: (cmd, fields) => calls.push([cmd, fields]) }, live, sessions, ref('all'), ref(false));
  history.selected.value = 'selected-map';
  live.reading_records_revision++;
  await nextTick();
  assert.deepEqual(calls, [['history', { range: 'all', session: 12 }]]);
  assert.equal(history.selected.value, 'selected-map');
});

test('a confirmação mostra a contagem de prévias mesmo com proteção de captura', () => {
  setLanguage('en');
  try {
    for (const protectedCapture of [true, false]) {
      assert.match(sessionImagesText({ previews: 2, captures: 0, crops: 0, protected: protectedCapture }), /2 reading previews/i);
    }
  } finally {
    setLanguage('pt-BR');
  }
});

test('C1: depois de excluir, os cliques do mesmo triplo clique são ignorados e voltam a valer depois', () => {
  const time = clock();
  const guard = createClickGuard({ now: time.now, ms: 450 });
  assert.equal(guard.blocked(), false);
  guard.hold(); // "Delete session"
  time.advance(40);
  assert.equal(guard.blocked(), true, '2º clique (40 ms) cai no "Continuar" de baixo: ignorado');
  time.advance(80);
  assert.equal(guard.blocked(), true, '3º clique (120 ms): ignorado');
  guard.hold(); // the new list arrived and moved up under the cursor: wait another moment
  time.advance(449);
  assert.equal(guard.blocked(), true);
  time.advance(2);
  assert.equal(guard.blocked(), false);
});

test('M8/M6: um pedido por vez até a resposta; sem resposta, o prazo libera e avisa', () => {
  const timers = { pending: null, setTimeout: (fn) => (timers.pending = fn), clearTimeout: () => (timers.pending = null) };
  let timedOut = 0;
  const lock = createPending({ timeoutMs: 8000, onTimeout: () => timedOut++, timers });
  assert.equal(lock.start(), true, '1º clique manda');
  assert.equal(lock.start(), false, '2º clique (duplo clique) não manda de novo');
  lock.done(); // the engine responded
  assert.equal(lock.busy(), false);
  assert.equal(lock.start(), true);
  timers.pending(); // engine stopped: the deadline expires
  assert.equal(timedOut, 1);
  assert.equal(lock.start(), true, 'depois do prazo dá para tentar de novo');
});

test('A1: duas exclusões seguidas mantêm o desfazer da primeira; desfeita a última, a anterior volta', () => {
  const chaos = { text: 'Chaos Orb saiu do loot deste mapa.', undo: { cmd: 'loot_restore', item_id: 'chaos' } };
  const exalted = { text: 'Exalted Orb saiu do loot deste mapa.', undo: { cmd: 'loot_restore', item_id: 'exalted' } };
  let state = pushUndo({ current: null, backlog: [] }, chaos);
  state = pushUndo(state, exalted);
  assert.equal(state.current, exalted);
  assert.deepEqual(state.backlog, [chaos]);
  state = popUndo(state); // Undo for Exalted
  assert.equal(state.current, chaos, 'o Chaos volta para o aviso');
  state = popUndo(state);
  assert.deepEqual(state, { current: null, backlog: [] });
  // The startup notice has an undo action ("Começar nova", resumedNotice.js) and stays out of the queue: it would return
  // under the cursor and start a new session.
  const opening = { text: 'Continuando a sessão "x", que teve mapa há pouco.', undo: { cmd: 'session_new' }, action: 'Começar nova', opening: true };
  assert.deepEqual(pushUndo({ current: opening, backlog: [] }, chaos).backlog, []);
  // Absolute undo (tablet) stays out too: only "não foi drop" returns to the notice.
  const tablet = { text: 'Contagem zerada.', undo: { cmd: 'tablet_restore', id: 1, key: 'k', spent: 3 } };
  assert.deepEqual(pushUndo({ current: tablet, backlog: [] }, chaos).backlog, []);
  // The queue only keeps the most recent entries.
  let many = { current: null, backlog: [] };
  for (let i = 0; i < UNDO_KEEP + 3; i++) many = pushUndo(many, { text: `${i}`, undo: { cmd: 'loot_restore', item_id: `${i}` } });
  assert.equal(many.backlog.length, UNDO_KEEP);
});

test('M1: o fundo só fecha com mousedown e click nele, e não logo depois de abrir', () => {
  const time = clock();
  let closed = 0;
  const backdrop = useBackdrop(() => closed++, { now: time.now, grace: 400 });
  const self = {};
  const on = (target) => ({ target, currentTarget: self });
  backdrop.mousedown(on(self));
  backdrop.click(on(self));
  assert.equal(closed, 0, '2º clique do duplo clique que abriu: não fecha');
  time.advance(500);
  backdrop.mousedown(on({ inside: true })); // dragged from inside the panel and released on the backdrop
  backdrop.click(on(self));
  assert.equal(closed, 0);
  backdrop.mousedown(on(self));
  backdrop.click(on(self));
  assert.equal(closed, 1);
});

test('B1: só o diálogo de cima ouve o Esc', () => {
  const settings = Symbol('settings');
  const receipt = Symbol('receipt');
  dialogStack.open(settings);
  dialogStack.open(receipt);
  assert.equal(dialogStack.isTop(receipt), true);
  assert.equal(dialogStack.isTop(settings), false);
  dialogStack.close(receipt);
  assert.equal(dialogStack.isTop(settings), true);
  dialogStack.close(settings);
  assert.equal(dialogStack.isTop(settings), false);
});

test('M2: motor que desistiu oferece Tentar de novo; banco que não abre (76) não; contagem regressiva real', () => {
  const crash = engineStatusStep(null, { type: 'engine_status', status: 'stopped', code: 1, restart_in: null, message: 'x' }, 0);
  assert.equal(crash.next.gaveUp, true);
  const db = engineStatusStep(null, { type: 'engine_status', status: 'stopped', code: DB_PROBLEM_EXIT, restart_in: null, message: 'banco' }, 0);
  assert.equal(db.next.gaveUp, false, 'código 76: Tentar de novo não resolve');
  const waiting = engineStatusStep(crash.next, { type: 'engine_status', status: 'stopped', code: 1, restart_in: 6 }, 10_000);
  assert.equal(waiting.next.gaveUp, false);
  assert.equal(restartLeft(waiting.next.restartAt, 10_000), 6);
  assert.equal(restartLeft(waiting.next.restartAt, 12_400), 4, 'conta para baixo com o relógio');
  assert.equal(restartLeft(waiting.next.restartAt, 30_000), 0);
  assert.equal(restartLeft(null, 0), null);
  const back = engineStatusStep(waiting.next, { type: 'engine_status', status: 'running' }, 20_000);
  assert.equal(back.recovered, true, 'parado → rodando: as telas pedem de novo (onRecovered)');
  assert.equal(engineStatusStep(back.next, { type: 'engine_status', status: 'running' }, 21_000).recovered, false);
  assert.equal(engineStatusStep(null, { type: 'engine_status', status: 'running' }, 0).recovered, false);
});

test('settingsIndex: grupos, resolução de seção e busca sem acento ou maiúscula', () => {
  assert.deepEqual(groupedSections().map(({ group }) => group), ['Aparência', 'Operação', 'Sistema']);
  const groups = groupedSections();
  assert.equal(groups.length, 3);
  assert.equal(
    groups.reduce((sum, g) => sum + g.items.length, 0),
    SECTIONS.length,
  );

  const sectionIds = new Set(SECTIONS.map((s) => s.id));
  for (const entry of SETTING_INDEX) {
    assert.ok(sectionIds.has(entry.sectionId), `seção inexistente: ${entry.sectionId}`);
  }

  assert.equal(resolveSectionId('prices'), 'prices');
  assert.equal(resolveSectionId('desconhecida'), 'visual');
  assert.equal(resolveSectionId(null), 'visual');
  assert.equal(sectionById('mascot').id, 'mascot');

  assert.equal(normalizeQuery('  Cópias DE Segurança '), 'copias de seguranca');
  assert.deepEqual(searchSettings('   '), []);
  assert.deepEqual(searchSettings('termo-inexistente-xyz'), []);

  const backupsHit = searchSettings('COPIAS');
  assert.ok(backupsHit.some((r) => r.id === 'backups-list' && r.sectionId === 'backups'));

  const opacityHit = searchSettings('opacidade');
  assert.ok(opacityHit.some((r) => r.id === 'visual-opacity'));

  const multiWord = searchSettings('tecla inventário');
  assert.ok(multiWord.some((r) => r.id === 'capture-key' && r.section.id === 'capture'));
});

test('fundo: arrastar de dentro para fora ou de fora para dentro não fecha', () => {
  const time = clock();
  let closed = 0;
  const backdrop = useBackdrop(() => closed++, { now: time.now, grace: 400 });
  const self = {};
  const on = (target) => ({ target, currentTarget: self });
  time.advance(500);
  const gesture = (from, to) => {
    backdrop.mousedown(on(from));
    backdrop.mouseup(on(to));
    backdrop.click(on(from === to ? from : self)); // the browser dispatches the click on the common ancestor
  };
  gesture(self, { inside: true });
  gesture({ inside: true }, self);
  assert.equal(closed, 0);
  gesture(self, self);
  assert.equal(closed, 1);
});

// Fake element with what `tabStops` reads.
const element = (name, { tabIndex = 0, disabled = false, inert = false, hidden = false, ...rest } = {}) => ({
  name,
  tabIndex,
  matches: () => disabled,
  closest: () => (inert ? {} : null),
  getClientRects: () => (hidden ? [] : [{}]),
  ...rest,
});

test('foco preso: summary, select e textarea contam; escondido, inerte, desligado e rádio não marcado não', () => {
  let asked = '';
  const all = [
    element('a'),
    element('summary'),
    element('off', { disabled: true }),
    element('gone', { hidden: true }),
    element('inert', { inert: true }),
    element('invisible', { checkVisibility: () => false }),
    element('minus', { tabIndex: -1 }),
    element('r1', { type: 'radio', name: 'g', checked: false }),
    element('r2', { type: 'radio', name: 'g', checked: true }),
  ];
  all[7].name = all[8].name = 'g';
  const stops = tabStops({ querySelectorAll: (selector) => ((asked = selector), all) });
  assert.deepEqual(stops, [all[0], all[1], all[8]]);
  for (const tag of ['summary', 'select', 'textarea', 'button', 'input']) assert.match(asked, new RegExp(`(^|, )${tag}(,|$)`), tag);
  assert.deepEqual(tabStops(null), []);
});

test('foco preso: volta nas pontas, entra de fora e acha a posição de quem não é parada do Tab', () => {
  const order = ['a', 'section', 'b', 'c', 'tail'].map((name) => ({ name }));
  order.forEach((el, i) => (el.compareDocumentPosition = (other) => (order.indexOf(other) < i ? 2 : 4)));
  const [a, section, b, c, tail] = order;
  const stops = [a, b, c];
  assert.equal(trapTarget(stops, c), a, 'Tab no último volta ao primeiro');
  assert.equal(trapTarget(stops, a, { shift: true }), c);
  assert.equal(trapTarget(stops, a), null, 'no meio o navegador segue');
  assert.equal(trapTarget(stops, section), null, 'seção focada pela busca: ainda há parada depois dela');
  assert.equal(trapTarget(stops, tail), a, 'seção no fim, sem parada depois: não sai do diálogo');
  assert.equal(trapTarget(stops, {}, { inside: false }), a, 'foco atrás do diálogo: entra pela primeira parada');
  assert.equal(trapTarget(stops, {}, { inside: false, shift: true }), c);
  assert.equal(trapTarget([], {}, { inside: false }), null);
});

test('busca das Configurações acha os sons da interface', () => {
  assert.ok(searchSettings('sons').some((r) => r.id === 'ui-sound'));
  assert.ok(searchSettings('silenciar').some((r) => r.id === 'ui-sound' && r.sectionId === 'visual'));
});

test('foco: fechado por baixo não rouba o foco e passa a origem adiante; por cima, devolve', () => {
  const focused = [];
  const el = (name, isConnected = true) => ({ name, isConnected, focus: () => focused.push(name) });
  const gear = el('engrenagem');
  const receiptButton = el('Recibo');
  const settings = { origin: gear, holds: (target) => target === receiptButton };
  const receipt = { origin: receiptButton, holds: () => false };
  handFocus(settings, new Set([receipt]), false); // Settings close with the receipt on top
  assert.deepEqual(focused, [], 'o foco fica no recibo');
  assert.equal(receipt.origin, gear, 'o recibo passa a devolver para a engrenagem');
  handFocus(receipt, new Set(), true);
  assert.deepEqual(focused, ['engrenagem']);
  handFocus({ origin: el('sumiu', false), holds: () => false }, new Set(), true);
  handFocus({ origin: null, holds: () => false }, new Set(), true);
  assert.deepEqual(focused, ['engrenagem'], 'origem que saiu da tela não recebe foco');
});

test('fundo: o click precisa ser no próprio fundo, e um gesto fecha uma vez só', () => {
  const time = clock();
  let closed = 0;
  const backdrop = useBackdrop(() => closed++, { now: time.now, grace: 400 });
  const self = {};
  const on = (target) => ({ target, currentTarget: self });
  time.advance(500);
  backdrop.mousedown(on(self));
  backdrop.mouseup(on(self));
  backdrop.click(on({ inside: true }));
  assert.equal(closed, 0);
  backdrop.click(on(self)); // without a new mousedown
  assert.equal(closed, 0, 'o gesto anterior acabou');
  backdrop.mousedown(on(self));
  backdrop.click(on(self));
  backdrop.click(on(self));
  assert.equal(closed, 1);
});

test('foco preso: com duas paradas, a seção entre elas segue para a segunda', () => {
  const order = ['a', 'section', 'b'].map((name) => ({ name }));
  order.forEach((el, i) => (el.compareDocumentPosition = (other) => (order.indexOf(other) < i ? 2 : 4)));
  const [a, section, b] = order;
  assert.equal(trapTarget([a, b], section), null);
  assert.equal(trapTarget([a, b], section, { shift: true }), null);
});
