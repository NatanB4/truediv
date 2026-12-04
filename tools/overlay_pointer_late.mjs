// Case imported by tools/capture_view_test.mjs: mousemove arrives late on the page after notification that the cursor
// left (Chromium aligns it to the frame). The real electron/overlay-pointer.cjs and useOverlayPointer.js, connected to each other.
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { test } from 'node:test';
import { useOverlayPointer } from '../overlay/src/useOverlayPointer.js';

const require = createRequire(import.meta.url);
const Module = require('node:module');
const BUTTON = { closest: () => null };
const FAR = [5000, 5000];

function link(state) {
  const world = { now: 0, cursor: FAR, jobs: new Map(), next: 0, hover: [], asked: [], control: null };
  const load = Module._load;
  Module._load = (name, ...rest) => (name === 'electron' ? { screen: { getCursorScreenPoint: () => ({ x: world.cursor[0], y: world.cursor[1] }) } } : load(name, ...rest));
  const file = require.resolve('../overlay/electron/overlay-pointer.cjs');
  delete require.cache[file];
  const { createOverlayPointer } = require(file);
  Module._load = load;
  const timers = (run) => {
    const real = [globalThis.setTimeout, globalThis.clearTimeout];
    globalThis.setTimeout = (fn, ms) => (world.jobs.set((world.next += 1), [fn, world.now + ms]), world.next);
    globalThis.clearTimeout = (id) => world.jobs.delete(id);
    run();
    [globalThis.setTimeout, globalThis.clearTimeout] = real;
  };
  let page = null;
  const send = (name, value) => {
    if (name !== 'overlay-hover') return;
    world.hover.push(value);
    if (!value) page.leave();
  };
  const win = { ignoring: false, isDestroyed: () => false, isVisible: () => true, getBounds: () => ({ x: 400, y: 400, width: 325, height: state.windowBottom }), webContents: { send } };
  win.setIgnoreMouseEvents = (value) => (win.ignoring = value);
  const pointer = createOverlayPointer(() => win);
  globalThis.document = { elementFromPoint: () => ({ closest: () => world.control }) };
  const api = {
    setPointer: (config) => timers(() => pointer.configure(config)),
    setInteractive: (value) => (world.asked.push(value), timers(() => pointer.setInteractive(value))),
  };
  page = useOverlayPointer(api, () => state);
  const put = (x, y) => (world.cursor = [400 + x, 400 + y]);
  const pass = (ms) => {
    for (let i = 0; i < ms; i += 1) {
      world.now += 1;
      for (const [id, [fn, at]] of world.jobs) if (world.now >= at && world.jobs.delete(id)) timers(fn);
    }
  };
  const see = (control) => ((world.control = control), page.onMouseMove({ clientX: 160, clientY: 100 }));
  return { world, page, ask: (value) => timers(() => pointer.setInteractive(value)), put, pass, see, who: () => (win.ignoring ? 'jogo' : 'app'), start: () => (timers(() => pointer.start()), page.send()) };
}

const base = { passthrough: false, settingsOpen: false, minimal: true, inMap: false, barBottom: 37.7, windowBottom: 134 };
const PLACES = [
  ['balão no Hideout', base],
  ['estendido atravessando, em mapa', { ...base, passthrough: true, minimal: false, inMap: true, barBottom: 28.9, windowBottom: 190 }],
];

test('mousemove atrasado depois do aviso de saída: na volta, o botão recebe o clique em toda visita', () => {
  for (const [name, state] of PLACES) {
    const w = link(state);
    w.start();
    for (let visit = 1; visit <= 4; visit += 1) {
      w.put(160, 100);
      w.pass(40);
      w.see(BUTTON);
      assert.equal(w.who(), 'app', `${name}, visita ${visit}`);
      w.put(...FAR);
      w.pass(40); // the exit notification already reached the page
      w.world.hover.length = 0;
      w.see(BUTTON); // and the earlier mousemove only arrives now
      assert.deepEqual(w.world.hover, [false], 'a página é avisada de novo, uma vez: sem laço');
      assert.equal(w.page.hovered.value, false, 'e os botões apagam');
      assert.equal(w.who(), 'jogo');
      w.pass(200);
      assert.deepEqual(w.world.hover, [false]);
    }
    assert.ok(w.world.asked.length <= 8, `${name}: ${w.world.asked.length} mensagens`);
    w.see(null); // outside the window and off a button: nothing to report
    assert.ok(w.world.asked.length <= 8 && w.world.hover.length === 1);
  }
});

test('mousemove antes da ronda ver o cursor entrar: o botão segura, e sair dele solta na hora', () => {
  for (const [name, state] of PLACES) {
    const w = link(state);
    w.start();
    w.put(160, -60);
    w.pass(60);
    w.put(160, 100); // polling has not read it yet
    w.world.hover.length = 0;
    w.see(BUTTON);
    assert.equal(w.who(), 'app', name);
    assert.deepEqual(w.world.hover, [true], `${name}: o pedido lê o cursor na hora, e não há aviso de saída`);
    w.see(null);
    assert.equal(w.who(), 'jogo', `${name}: ao sair do botão`);
  }
});

test('pedido da página antes de a ronda começar ou com o botão solto fora da janela: nada é avisado nem lido', () => {
  const w = link({ ...base });
  w.ask(false);
  assert.equal(w.world.jobs.size, 0, 'a ronda não começa pelo pedido');
  w.start();
  w.pass(40);
  w.world.hover.length = 0;
  w.ask(false);
  assert.deepEqual(w.world.hover, []);
});
