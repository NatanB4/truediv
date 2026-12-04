// Cases imported by tools/capture_view_test.mjs: overlay mouse behavior (useOverlayPointer.js and electron/overlay-pointer.cjs).
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { test } from 'node:test';
import { holdsClick, pointerConfig, useOverlayPointer } from '../overlay/src/useOverlayPointer.js';

const require = createRequire(import.meta.url);
const Module = require('node:module');

test('mouse do overlay: no mínimo só a barra recebe o clique; decide o que existe embaixo, não uma lista de avisos', () => {
  const base = { passthrough: false, settingsOpen: false, minimal: true, barBottom: 37.7, windowBottom: 40 };
  const on = { on: true, barHeight: 37.7, wholeBar: false };
  assert.deepEqual(pointerConfig(base), { ...on, on: false }, 'só a borda e o arredondamento: sem ignorar o mouse de longe');
  for (const windowBottom of [41, 60, 134]) {
    // excess from the minimum height, warning, Breu speech, or reveal
    assert.deepEqual(pointerConfig({ ...base, windowBottom }), on, String(windowBottom));
  }
  for (const windowBottom of [38, 40, 60, 134]) assert.deepEqual(pointerConfig({ ...base, passthrough: true, windowBottom }), on);
  assert.deepEqual(pointerConfig({ ...base, minimal: false, windowBottom: 190 }), { on: false, barHeight: 0, wholeBar: false }, 'estendido sem atravessar: a janela inteira');
  assert.deepEqual(pointerConfig({ ...base, minimal: false, passthrough: true, windowBottom: 190 }), on);
  assert.equal(pointerConfig({ ...base, windowBottom: 460, passthrough: true, settingsOpen: true }).on, false, 'painel de ajustes: a janela recebe tudo');
});

test('embaixo da barra mínima: fora do mapa o balão do Breu segura o clique; em mapa nada segura', () => {
  const minimal = { minimal: true, inMap: false, barBottom: 26.7 };
  assert.equal(holdsClick(minimal, 60, {}), true, 'Hideout: o balão inteiro (texto e botões) segura');
  assert.equal(holdsClick(minimal, 60, null), false, 'em volta do balão, avisos e revelação: o clique vai para o jogo');
  const map = { ...minimal, inMap: true };
  assert.equal(holdsClick(map, 60, {}), false, 'em combate nada engole');
  assert.equal(holdsClick(map, 20, {}), true);
  assert.equal(holdsClick(map, 28, {}, true), true, 'fonte 70%: os 3 botões são mais altos que a barra e valem inteiros');
  assert.equal(holdsClick(map, 28, null, true), false);
  assert.equal(holdsClick({ ...map, minimal: false }, 60, {}), true, 'estendido e compacto: como antes');
});

test('mouse do overlay: manda ao processo principal, sem repetir, e entrar em mapa solta o botão sob o cursor', () => {
  const sent = [];
  const state = { passthrough: false, settingsOpen: false, minimal: true, inMap: false, barBottom: 38, windowBottom: 80 };
  let control = {};
  globalThis.document = { elementFromPoint: () => ({ closest: () => control }) };
  control = { closest: () => null };
  const pointer = useOverlayPointer({ setPointer: (c) => sent.push(['pointer', c.on]), setInteractive: (v) => sent.push(['interactive', v]) }, () => state);
  const move = (clientY) => pointer.onMouseMove({ clientX: 5, clientY });
  move(60);
  assert.deepEqual(sent, [], 'sem configuração mandada, a página não mexe no mouse');
  assert.equal(pointer.hovered.value, true);
  pointer.send();
  pointer.send();
  move(60);
  move(61);
  assert.deepEqual(sent, [['pointer', true], ['interactive', true]]);
  state.inMap = true;
  pointer.send();
  move(60);
  assert.deepEqual(sent.slice(2), [['pointer', true]], 'em mapa manda de novo (zera o botão) e não segura mais');
  control = { closest: (selector) => (selector === '[data-bar]' ? {} : null) };
  move(60);
  assert.deepEqual(sent.slice(3), [['interactive', true]], 'botão ao lado da barra, mais alto que ela: vale inteiro');
  control = { closest: () => null };
  state.inMap = false;
  state.settingsOpen = true;
  pointer.send();
  move(60);
  assert.deepEqual(sent.slice(4), [['pointer', false]], 'ajustes abertos: a página não mexe no mouse');
});

// The real electron/overlay-pointer.cjs with a fake clock, cursor, and window.
function realPointer(height = 40, grain = 1) {
  const world = { now: 0, cursor: { x: 9000, y: 9000 }, jobs: new Set(), ticks: 0 };
  const load = Module._load;
  Module._load = (name, ...rest) => (name === 'electron' ? { screen: { getCursorScreenPoint: () => ({ ...world.cursor }) } } : load(name, ...rest));
  const file = require.resolve('../overlay/electron/overlay-pointer.cjs');
  delete require.cache[file];
  const { createOverlayPointer } = require(file);
  Module._load = load;
  const win = { ignoring: false, forward: false, hooked: 0, isDestroyed: () => false, isVisible: () => true, getBounds: () => ({ x: 400, y: 400, width: 325, height }), webContents: { send() {} } };
  win.setIgnoreMouseEvents = (value, options) => Object.assign(win, { ignoring: value, forward: Boolean(options?.forward) });
  const inner = createOverlayPointer(() => win);
  const real = [globalThis.setTimeout, globalThis.clearTimeout];
  const tick = (run) => {
    globalThis.setTimeout = (fn, ms) => ((job) => world.jobs.add(job) && job)({ fn, at: Math.ceil((world.now + ms) / grain) * grain });
    globalThis.clearTimeout = (job) => world.jobs.delete(job);
    try {
      run();
    } finally {
      [globalThis.setTimeout, globalThis.clearTimeout] = real;
    }
  };
  tick(() => inner.start());
  // configuring and hiding read the cursor immediately and reschedule polling
  const pointer = Object.fromEntries(['configure', 'setHidden', 'setInteractive'].map((name) => [name, (value) => tick(() => inner[name](value))]));
  // moves the cursor (relative to the window) without letting anything read it; `pass` advances the clock in 1 ms steps.
  const put = (x, y) => (world.cursor = { x: 400 + x, y: 400 + y });
  const pass = (ms, each = () => {}) => {
    for (let i = 0; i < ms; i += 1) {
      world.now += 1;
      each(i + 1);
      for (const job of world.jobs) {
        if (world.now < job.at) continue;
        world.jobs.delete(job);
        world.ticks += 1;
        tick(job.fn);
        win.hooked += win.forward;
      }
    }
  };
  const who = () => (win.ignoring ? 'jogo' : 'app');
  const at = (x, y) => {
    put(x, y);
    pass(130);
    return who();
  };
  const perSecond = (x, y) => {
    put(x, y);
    pass(300);
    const before = world.ticks;
    pass(1000);
    return world.ticks - before;
  };
  // Moves from `from` to `to` at constant speed (px/s) and returns who receives the click on arrival.
  const travel = (from, to, speed) => {
    put(...from);
    pass(400);
    const length = Math.hypot(to[0] - from[0], to[1] - from[1]);
    const ms = Math.round((length / speed) * 1000);
    pass(ms, (i) => put(from[0] + ((to[0] - from[0]) * i) / ms, from[1] + ((to[1] - from[1]) * i) / ms));
    return who();
  };
  return { pointer, win, put, pass, who, at, perSecond, travel };
}
const FAR = [5000, 5000];
const minimalConfig = (windowBottom, passthrough = false) => pointerConfig({ passthrough, settingsOpen: false, minimal: true, barBottom: 37.7, windowBottom });

test('processo principal: "atravessa" desligado e nada embaixo, clique na barra nunca se perde e não há gancho do mouse', () => {
  const { pointer, win, at, put, pass, who, travel } = realPointer();
  pointer.configure(minimalConfig(40));
  for (let i = 0; i < 8; i += 1) {
    assert.equal(at(160, 39), 'jogo', 'a sobra embaixo da barra vai para o jogo');
    at(...FAR);
    assert.equal(win.ignoring, false, 'fora da janela não fica ignorando');
    put(160, 15); // jump before any cursor reading
    assert.equal(who(), 'app');
    pass(40);
  }
  for (const speed of [500, 2000, 6000]) for (const from of [[160, -900], [-900, 15], [1400, -600], [160, 900]]) assert.equal(travel(from, [160, 15], speed), 'app', `${speed} ${from}`);
  assert.equal(win.hooked, 0, 'nenhuma leitura com o repasse ligado');
});

test('processo principal: com conteúdo embaixo, longe a janela ignora sem gancho, e a caminho da barra já recebe', () => {
  for (const passthrough of [false, true]) {
    const { pointer, win, at, put, pass, who, travel } = realPointer(134);
    pointer.configure(minimalConfig(134, passthrough));
    for (let i = 0; i < 4; i += 1) {
      at(...FAR);
      assert.equal(win.forward, false, 'longe, sem gancho');
      put(160, 60 + i); // jump below the bar before any reading
      assert.equal(who(), 'jogo');
      pass(40);
      assert.equal(who(), 'jogo');
      assert.equal(win.forward, true, 'dentro, a página precisa ver o mouse');
      assert.equal(at(160, 15), 'app', 'na barra');
      assert.equal(at(160, -10), 'jogo', 'parado perto, fora: o repouso é ignorar');
      assert.equal(win.forward, false);
    }
    for (const speed of [500, 2000]) for (const from of [[160, -900], [-900, 15], [1400, -600]]) assert.equal(travel(from, [160, 20], speed), 'app', `barra ${speed} ${from}`);
    for (const speed of [500, 2000]) for (const from of [[160, -900], [-900, 100], [160, 900], [1400, 700]]) assert.equal(travel(from, [160, 100], speed), 'jogo', `embaixo ${speed} ${from}`);
    for (const from of [[-900, 100], [160, 900], [1400, 700]]) assert.equal(travel(from, [160, 100], 6000), 'jogo', `embaixo 6000 ${from}`);
    // Target at the edge: the last reading is still outside the window, and the cursor's heading decides (at any clock phase).
    for (let phase = 0; phase < 34; phase += 1) {
      for (const speed of [500, 2000, 6000]) {
        pass(phase);
        assert.equal(travel([-900, 15], [4, 15], speed), 'app', `beirada da barra ${speed} ${phase}`);
        pass(phase);
        assert.equal(travel([-900, 100], [4, 100], speed), 'jogo', `beirada de baixo ${speed} ${phase}`);
      }
    }
    at(160, 100);
    pointer.setInteractive(true);
    assert.equal(who(), 'app', 'botão do balão');
  }
});

test('processo principal: ronda pela distância, e a de sempre quando não há nada a decidir', () => {
  const free = realPointer();
  free.pointer.configure(minimalConfig(40));
  assert.ok(free.perSecond(...FAR) <= 9, 'nada embaixo, parado longe: como a main');
  assert.ok(free.perSecond(160, -100) >= 110, 'perto: a sobra de 2 px também é decidida antes do clique');
  const busy = realPointer(134);
  busy.pointer.configure(minimalConfig(134));
  const far = busy.perSecond(...FAR);
  assert.ok(far >= 28 && far <= 31, `com aviso, longe: ${far}`);
  assert.ok(busy.perSecond(160, -160) <= 31, 'a 160 px ainda é longe');
  assert.ok(busy.perSecond(160, -140) >= 110, 'a 140 px já é perto');
  assert.ok(busy.perSecond(160, 60) >= 110, 'dentro');
  for (const x of [-500, 900]) assert.ok(busy.perSecond(x, 15) <= 31, `longe para o lado: ${x}`);
  busy.pointer.setHidden(true);
  assert.ok(busy.perSecond(160, 60) <= 9, 'escondido não há o que decidir');
});

test('processo principal: estendido sem atravessar recebe tudo; escondido ignora sem gancho', () => {
  const { pointer, win, at, perSecond } = realPointer(190);
  pointer.configure(pointerConfig({ passthrough: false, settingsOpen: false, minimal: false, barBottom: 28.9, windowBottom: 190 }));
  for (const y of [5, 60, 180, -10]) assert.equal(at(160, y), 'app', String(y));
  assert.ok(perSecond(160, 60) <= 9, 'nada atravessa: sem leitura apertada');
  pointer.configure(pointerConfig({ passthrough: true, settingsOpen: false, minimal: false, barBottom: 28.9, windowBottom: 190 }));
  assert.deepEqual([at(160, 10), at(160, 60), win.forward], ['app', 'jogo', true]);
  pointer.setHidden(true);
  assert.deepEqual([win.ignoring, win.forward], [true, false]);
});

test('processo principal: chegada a 6000 px/s decidida em até 9 ms no relógio ideal e 23 no do Windows', () => {
  // 15.625 ms is the Windows clock step: deadlines of 8, 33, and 120 ms become up to 16, 47, and 125.
  for (const [grain, near, far, idle] of [[1, 8, 33, 120], [15.625, 16, 47, 125]]) {
    // the near range (150 px) gives 25 ms at 6000 px/s; the remainder of the slower poll interval is the delay: 9 ms ideally, 23 on Windows
    const limit = Math.max(near, far - 25) + 1;
    const { pointer, put, pass, who, travel } = realPointer(134, grain);
    pointer.configure(minimalConfig(134));
    for (let phase = 0; phase < 34; phase += 1) {
      pass(phase);
      travel([160, -900], [160, 4], 6000);
      pass(limit);
      assert.equal(who(), 'app', `barra em até ${limit} ms, ${phase}`);
      put(5000, 5000);
      pass(400 + phase);
      put(160, 15); // jump from far away
      pass(far + 1);
      assert.equal(who(), 'app', `salto para a barra em até ${far + 1} ms, ${phase}`);
      put(5000, 5000);
      pass(400);
    }
    const free = realPointer(40, grain);
    free.pointer.configure(minimalConfig(40));
    for (let phase = 0; phase < 34; phase += 1) {
      free.put(5000, 5000);
      free.pass(400 + phase);
      free.put(160, 39);
      free.pass(idle + 1);
      assert.equal(free.who(), 'jogo', `sobra em até ${idle + 1} ms, ${phase}`);
    }
  }
});

test('processo principal: configurar e mostrar/esconder decidem na hora, com o cursor de agora', () => {
  const { pointer, win, put, pass, who, perSecond } = realPointer(134);
  pointer.configure(minimalConfig(40)); // nothing below: poll every 120 ms from far away
  put(5000, 5000);
  pass(400);
  put(160, 100);
  pointer.configure(minimalConfig(134));
  assert.deepEqual([who(), win.forward], ['jogo', true], 'o aviso entrou com o cursor já dentro');
  pass(400);
  put(5000, 5000);
  pass(400);
  pointer.configure(minimalConfig(40));
  put(160, 39);
  pointer.setHidden(true);
  assert.deepEqual([who(), win.forward], ['jogo', false]);
  put(160, 15);
  pointer.setHidden(false);
  assert.equal(who(), 'app');
  pass(9);
  put(160, 60);
  pass(9);
  assert.equal(who(), 'jogo', 'a ronda também recomeça no passo novo');
  assert.ok(perSecond(160, 60) <= 125, 'e continua uma só');
});

test('processo principal e página: o botão de antes não prende o clique depois que o cursor saiu da janela', () => {
  const { pointer, win, put, pass, who } = realPointer(60);
  let control = null;
  globalThis.document = { elementFromPoint: () => ({ closest: () => control }) };
  const state = { passthrough: false, settingsOpen: false, minimal: true, inMap: true, barBottom: 37.7, windowBottom: 60 };
  const page = useOverlayPointer({ setPointer: pointer.configure, setInteractive: pointer.setInteractive }, () => state);
  win.webContents.send = (name, value) => name === 'overlay-hover' && !value && page.leave();
  page.send();
  const button = { closest: () => ({}) }; // button next to the bar
  for (let i = 0; i < 3; i += 1) {
    put(280, 20);
    pass(9);
    control = button;
    page.onMouseMove({ clientX: 280, clientY: 20 });
    put(280, -60); // leaves through the top
    pass(40);
    control = null;
    put(160, 50); // returns below the bar and stops: on a map, with no further mouse movement
    pass(40);
    assert.deepEqual([who(), win.forward], ['jogo', true], `volta ${i}`);
    control = { closest: () => null };
    state.inMap = false; // in the Hideout the bubble captures clicks, and the page must send the state again after the cursor leaves
    page.send();
    put(160, 50);
    pass(9);
    page.onMouseMove({ clientX: 160, clientY: 50 });
    assert.equal(who(), 'app', 'botão do balão');
    put(5000, 5000);
    pass(60);
    put(160, 50);
    pass(40);
    page.onMouseMove({ clientX: 160, clientY: 50 });
    assert.equal(who(), 'app', 'botão do balão depois de sair e voltar');
    state.inMap = true;
    control = null;
    page.send();
    put(5000, 5000);
    pass(60);
  }
});

test('processo principal: configuração nova zera o botão sob o cursor, mesmo com o cursor parado dentro', () => {
  const { pointer, win, at } = realPointer(134);
  pointer.configure(minimalConfig(134));
  at(160, 100);
  pointer.setInteractive(true);
  assert.equal(win.ignoring, false);
  pointer.configure(minimalConfig(134));
  assert.equal(win.ignoring, true);
});

test('processo principal: escondido conta como fora, e o botão de antes não prende o clique ao mostrar de novo', () => {
  const { pointer, win, put, pass, at, who } = realPointer(134);
  const hover = [];
  win.webContents.send = (name, value) => name === 'overlay-hover' && hover.push(value);
  pointer.configure(minimalConfig(134));
  for (const [hide, show] of [
    [() => pointer.setHidden(true), () => pointer.setHidden(false)],
    [() => (win.isVisible = () => false), () => (win.isVisible = () => true)],
  ]) {
    at(280, 60);
    pointer.setInteractive(true);
    assert.equal(who(), 'app');
    hide();
    pass(130);
    put(160, 100); // moved without leaving the window
    pass(10);
    show();
    pass(130);
    assert.deepEqual([who(), win.forward], ['jogo', true]);
    assert.deepEqual(hover.splice(0), [true, false, true], 'a página também é avisada');
    put(5000, 5000);
    pass(400);
    hover.length = 0;
  }
});

test('processo principal: vindo da ronda folgada, o rumo é calculado no prazo da próxima leitura', () => {
  const { pointer, put, pass, who } = realPointer(134);
  pointer.configure(minimalConfig(134));
  put(160, -4000);
  pass(400);
  put(160, -228);
  pass(33);
  put(160, -30); // 198 px in 33 ms: the next reading is in 8 ms, 48 px ahead, inside the bar
  for (let i = 0; i < 33 && who() === 'jogo'; i += 1) pass(1);
  assert.equal(who(), 'app');
});

test('processo principal: avisa a página do hover uma vez por vez e limita a altura da barra', () => {
  const { pointer, win, at } = realPointer(300);
  const sent = [];
  win.webContents.send = (...args) => sent.push(args);
  pointer.configure(minimalConfig(300));
  at(160, 100);
  at(160, 120);
  at(...FAR);
  assert.deepEqual(sent.filter(([name]) => name === 'overlay-hover'), [['overlay-hover', true], ['overlay-hover', false]]);
  pointer.configure({ on: true, barHeight: 9999 });
  assert.deepEqual([at(160, 150), at(160, 250)], ['app', 'jogo'], 'no máximo 200 px de barra');
});

test('processo principal: a janela que se afasta do cursor não faz o rumo passar do ritmo da leitura anterior', () => {
  const { pointer, win, put, pass, who } = realPointer(134);
  pointer.configure(minimalConfig(134));
  put(160, -100);
  pass(50);
  const b = win.getBounds();
  win.getBounds = () => ({ ...b, y: b.y + 110 });
  put(160, -55); // 45 px in 8 ms, now 165 px from the bar: only the next reading is known from there
  pass(9);
  assert.equal(who(), 'jogo');
});
