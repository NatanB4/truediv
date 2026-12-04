// main.cjs wiring: what opens, with which protections, who notifies whom, and how the app exits. The real main.cjs with a fake
// Electron (electron_main_kit.mjs). Imported by engine_window_test.mjs (does not run on its own).
import assert from 'node:assert/strict';
import { writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { join } from 'node:path';
import { test } from 'node:test';
import { pathToFileURL } from 'node:url';
import { ELECTRON_DIR, PAGE_URL, bootMain, newFolder } from './electron_main_kit.mjs';
import { MESSAGES, tick } from './engine_exit_kit.mjs';

const require = createRequire(import.meta.url);
const { SILENT_MS } = require('../overlay/electron/engine-watchdog.cjs');
const errors = (target) => target.received.filter((m) => m.type === 'error');
const sent = (target, channel) => target.sent.filter(([name]) => name === channel).map(([, value]) => value);
const settle = async () => {
  for (let i = 0; i < 20; i += 1) await tick();
};

// ---------- Windows ----------

test('o overlay nasce protegido: fora das capturas, no topo, sem foco, sem barra de tarefas, transparente e escondido', async () => {
  const main = await bootMain();
  const { width, height, minWidth, minHeight, frame, transparent, maximizable, skipTaskbar, focusable, show, backgroundColor } = main.overlay.options;
  assert.deepEqual(main.called(main.overlay, 'setContentProtection'), [[true]], 'nunca aparece no PNG do inventário');
  assert.deepEqual(main.called(main.overlay, 'setAlwaysOnTop'), [[true, 'screen-saver']]);
  assert.deepEqual(
    { width, height, minWidth, minHeight, frame, transparent, maximizable, skipTaskbar, focusable, show, backgroundColor },
    {
      ...{ width: 325, height: 185, minWidth: 160, minHeight: 24, frame: false, transparent: true, maximizable: false },
      ...{ skipTaskbar: true, focusable: false, show: false, backgroundColor: '#00000000' },
    },
  );
  assert.equal(main.overlay.options.webPreferences.backgroundThrottling, false, 'com o jogo por cima, o overlay continua vivo');
  assert.match(main.overlay.options.webPreferences.preload, /preload\.cjs$/);
  assert.deepEqual(main.called(main.overlay, 'loadURL'), [[PAGE_URL]]);
});

test('só a variável de captura de tela desliga a proteção do overlay', async () => {
  const main = await bootMain({ env: { TRUEDIV_ALLOW_CAPTURE: '1' } });
  assert.deepEqual(main.called(main.overlay, 'setContentProtection'), []);
});

test('a dashboard abre a mesma página no #dashboard, sem moldura e sem repetir: pedida de novo, vem para a frente', async () => {
  const main = await bootMain();
  const dashboard = main.openDashboard();
  assert.deepEqual(main.called(dashboard, 'loadURL'), [[`${PAGE_URL}#dashboard`]]);
  assert.equal(dashboard.options.frame, false);
  assert.equal(main.called(dashboard, 'setContentProtection').length, 0);
  assert.equal(main.openDashboard(), dashboard);
  assert.equal(main.windows.length, 2);
  assert.deepEqual([main.called(dashboard, 'show').length, main.called(dashboard, 'focus').length], [2, 2]);
  dashboard.close();
  assert.notEqual(main.openDashboard(), dashboard, 'fechada, abre outra');
});

test('o overlay aparece quando a página fica pronta, sem roubar o foco, na frente e dentro da tela', async () => {
  const main = await bootMain();
  Object.assign(main.overlay.bounds, { x: -5000, y: 9000 });
  main.overlay.emit('ready-to-show');
  assert.equal(main.overlay.visible, true);
  assert.equal(main.called(main.overlay, 'show').length, 0, 'show() roubaria o foco do jogo');
  assert.equal(main.called(main.overlay, 'moveTop').length, 1);
  assert.ok(main.overlay.bounds.x >= 0 && main.overlay.bounds.y <= 1040);
  main.overlay.emit('ready-to-show');
  assert.equal(main.called(main.overlay, 'moveTop').length, 1, 'uma vez só');
});

test('alto contraste do Windows chega ao overlay ao carregar e quando muda', async () => {
  const main = await bootMain();
  const overlay = main.overlay.load();
  overlay.webContents.emit('did-finish-load');
  assert.deepEqual(sent(overlay, 'high-contrast'), [true]);
  main.electron.nativeTheme.shouldUseHighContrastColors = false;
  main.electron.nativeTheme.emit('updated');
  assert.deepEqual(sent(overlay, 'high-contrast'), [true, false]);
  overlay.destroyed = true;
  main.electron.nativeTheme.emit('updated');
});

test('mostrar e esconder: só a dashboard mostra, os dois escondem, e todo mundo fica sabendo', async () => {
  const main = await bootMain();
  const overlay = main.overlay.load();
  const dashboard = main.openDashboard().load();
  overlay.emit('ready-to-show');
  await settle();
  await settle();
  assert.equal(dashboard.ask('get-overlay-visible'), true);
  assert.equal(dashboard.ask('display-check').overlay_visible, true);
  const hide = async (who) => {
    who.ask('overlay-visible', false);
    await settle();
    await settle();
  };
  await hide(overlay);
  assert.equal(overlay.ask('get-overlay-visible'), false);
  assert.equal(dashboard.ask('display-check').overlay_visible, false);
  assert.deepEqual(main.called('pointer', 'setHidden').at(-1), [true], 'escondido, o mouse atravessa');
  assert.deepEqual(main.called(overlay, 'setOpacity').at(-1), [0]);
  overlay.ask('overlay-visible', true);
  await settle();
  assert.equal(overlay.ask('get-overlay-visible'), false, 'o overlay não se mostra sozinho');
  dashboard.ask('overlay-visible', true);
  await settle();
  await settle();
  assert.equal(overlay.ask('get-overlay-visible'), true);
  assert.deepEqual(main.called(overlay, 'setOpacity').at(-1), [1]);
  assert.deepEqual(main.called('pointer', 'setHidden').at(-1), [false]);
  await hide(dashboard);
  assert.equal(overlay.ask('get-overlay-visible'), false);
  dashboard.ask('show-overlay');
  await settle();
  await settle();
  assert.equal(overlay.ask('get-overlay-visible'), true, 'oculto, volta pelo "Mostrar o overlay"');
  for (const target of [overlay, dashboard]) assert.ok(sent(target, 'overlay-visibility').includes(false) && sent(target, 'overlay-visibility').includes(true));
});

test('minimizado pelo Windows conta como escondido, e restaurado volta', async () => {
  const main = await bootMain();
  const overlay = main.overlay.load();
  overlay.emit('ready-to-show');
  await settle();
  assert.equal(overlay.ask('get-overlay-visible'), true);
  overlay.minimized = true;
  overlay.emit('minimize');
  assert.equal(overlay.ask('get-overlay-visible'), false);
  overlay.minimized = false;
  overlay.emit('restore');
  await settle();
  assert.equal(overlay.ask('get-overlay-visible'), true);
});

test('fechar a dashboard com o overlay escondido não deixa o app sem janela; ao sair do app, ele não volta', async () => {
  for (const quitting of [false, true]) {
    const main = await bootMain();
    const overlay = main.overlay.load();
    overlay.emit('ready-to-show');
    await settle();
    const dashboard = main.openDashboard().load();
    dashboard.ask('overlay-visible', false);
    await settle();
    await settle();
    if (quitting) main.app.emit('before-quit');
    dashboard.close();
    await settle();
    assert.equal(overlay.ask('get-overlay-visible'), !quitting);
  }
});

test('o mouse do overlay: a configuração e o botão do corpo chegam inteiros, e o laço começa na abertura', async () => {
  const main = await bootMain();
  const overlay = main.overlay.load();
  assert.equal(main.called('pointer', 'start').length, 1);
  const config = { on: true, barHeight: 38, wholeBar: true };
  overlay.ask('overlay-pointer', config);
  overlay.ask('overlay-interactive', true);
  assert.deepEqual(main.called('pointer', 'configure'), [[config]]);
  assert.deepEqual(main.called('pointer', 'setInteractive'), [[true]]);
});

test('modo trocado na dashboard avisa o overlay; trocado no overlay, não volta para ele', async () => {
  const main = await bootMain();
  const overlay = main.overlay.load();
  overlay.ask('set-mode', 'compact');
  assert.deepEqual(sent(overlay, 'overlay-mode'), []);
  main.openDashboard().load().ask('set-mode', 'minimal');
  assert.deepEqual(sent(overlay, 'overlay-mode'), ['minimal']);
});

test('verificação ao abrir com o overlay já destruído: nem visível nem na tela', async () => {
  const main = await bootMain();
  const dashboard = main.openDashboard().load();
  main.overlay.load().emit('ready-to-show');
  await settle();
  main.overlay.destroyed = true;
  const { overlay_visible: visible, overlay_on_screen: inside } = dashboard.ask('display-check');
  assert.deepEqual({ visible, inside }, { visible: false, inside: false });
});

// ---------- Engine and messages ----------

test('a pergunta da sessão e a liga a confirmar restauram a dashboard minimizada', async (t) => {
  for (const prompt of [{ session_prompt: { id: 1 } }, { league: { confirmed: false } }]) {
    const main = await bootMain();
    t.after(() => main.app.emit('before-quit'));
    const dashboard = main.openDashboard().load();
    main.engine.emit('spawn');
    dashboard.ask('minimize');
    await main.engine.say({ type: 'state', ...prompt });
    assert.equal(dashboard.minimized, false);
    assert.deepEqual(main.called(dashboard, 'restore'), [[]]);
    dashboard.ask('minimize');
    await main.engine.say({ type: 'state', ...prompt });
    assert.equal(dashboard.minimized, true, 'uma vez por partida do motor');
  }
});

test('a pergunta da sessão e a liga não confirmada abrem a dashboard, uma vez por partida do motor', async (t) => {
  for (const message of [{ type: 'state', session_prompt: { id: 1 } }, { type: 'state', league: { confirmed: false } }]) {
    const main = await bootMain();
    t.after(() => main.app.emit('before-quit'));
    main.overlay.load();
    main.engine.emit('spawn');
    await main.engine.say({ type: 'state', league: { confirmed: true } });
    assert.equal(main.windows.length, 2);
    main.windows[1].close();
    await main.engine.say(message);
    assert.equal(main.windows.length, 3);
    main.windows[2].close();
    await main.engine.say(message);
    assert.equal(main.windows.length, 3, 'fechada por fora, não volta a cada segundo');
    main.engine.die(75);
    await new Promise((resolve) => setTimeout(resolve, 350));
    main.procs[1].emit('spawn');
    await main.procs[1].say(message);
    assert.equal(main.windows.length, 4, 'motor novo: pergunta de novo');
  }
});

test('o que o motor responde tira o catálogo e a escolha da espera', async (t) => {
  const main = await bootMain();
  t.after(() => main.app.emit('before-quit'));
  main.engine.emit('spawn');
  const dashboard = main.openDashboard().load();
  dashboard.ask('engine-command', 'catalog');
  dashboard.ask('engine-command', 'session_open_choice', { choice: 'new' });
  await main.engine.say({ type: 'catalog', items: [] });
  await main.engine.say({ type: 'state' });
  main.engine.die(75);
  await new Promise((resolve) => setTimeout(resolve, 350));
  main.procs[1].emit('spawn');
  assert.ok(!main.procs[1].written.some((m) => m.cmd === 'catalog'), 'já respondido: não pede de novo');
  assert.deepEqual(errors(dashboard), []);
});

test('motor mudo que sai: o aviso some das telas, e a janela aberta no meio recebe o que perdeu', async (t) => {
  t.mock.timers.enable({ apis: ['setInterval', 'Date'], now: 1_000_000 });
  const main = await bootMain();
  t.after(() => main.app.emit('before-quit'));
  const overlay = main.overlay.load();
  main.engine.emit('spawn');
  await main.engine.say({ type: 'state' });
  for (let i = 0; i < SILENT_MS / 1000; i += 1) t.mock.timers.tick(1000);
  const silent = (target) => target.received.filter((m) => m.type === 'engine_silent').map((m) => m.silent);
  const dashboard = main.openDashboard().load();
  assert.deepEqual(silent(dashboard), [true], 'aberta depois: recebe ao pedir o estado');
  main.engine.die(1);
  assert.deepEqual(silent(overlay), [true, false]);
  assert.deepEqual(silent(dashboard), [true, false]);
  for (let i = 0; i < 300; i += 1) t.mock.timers.tick(1000);
  assert.deepEqual(silent(overlay), [true, false], 'sem motor, o relógio parou');
});

test('relatório com o motor parado: as janelas são avisadas, e nada diz que salvou', async (t) => {
  const main = await bootMain();
  t.after(() => main.app.emit('before-quit'));
  main.engine.emit('spawn');
  const dashboard = main.openDashboard().load();
  main.engine.die(1);
  main.dialogs.save = { canceled: false, filePath: join(main.folder, 'r.zip') };
  assert.equal((await dashboard.ask('save-support-bundle')).ok, false);
  assert.deepEqual(
    errors(dashboard).map((m) => m.undelivered),
    ['support_bundle'],
  );
});

test('o motor sobe com o caminho salvo, em UTF-8 e sem janela; a troca do arquivo reinicia, e o caminho lido fica registrado', async (t) => {
  const folder = newFolder();
  writeFileSync(join(folder, 'window.json'), JSON.stringify({ clientLog: join(folder, 'sumiu', 'logs', 'Client.txt') }));
  const main = await bootMain({ clientLog: null, folder });
  t.after(() => main.app.emit('before-quit'));
  const [{ command, args, options }] = main.spawned;
  assert.match(command, /python\.exe$/);
  assert.deepEqual(args.slice(0, 3), ['-u', '-m', 'truediv.engine']);
  assert.equal(options.env.PYTHONIOENCODING, 'utf-8');
  assert.equal(options.windowsHide, true);
  assert.equal(main.windows.length, 2, 'sem Client.txt, a dashboard abre no primeiro uso');
  const dashboard = main.windows[1].load();
  main.engine.emit('spawn');
  const chosen = join(main.folder, 'logs', 'Client.txt');
  main.dialogs.open = { canceled: false, filePaths: [chosen] };
  let killed = 0;
  main.engine.kill = () => (killed += 1);
  assert.equal((await dashboard.ask('choose-client-log')).ok, true);
  assert.equal(killed, 1, 'o motor antigo é encerrado, mesmo vivo e respondendo');
  main.engine.die(null);
  await new Promise((resolve) => setTimeout(resolve, 350));
  assert.equal(main.spawned[1].args[3], chosen);
  assert.equal((await dashboard.ask('client-log-status')).stale, false);
  main.procs[1].emit('spawn');
  main.procs[1].kill = () => main.procs[1].emit('error', Object.assign(new Error('kill EPERM'), { code: 'EPERM' }));
  main.dialogs.open = { canceled: false, filePaths: [join(main.folder, 'outra', 'logs', 'Client.txt')] };
  assert.equal((await dashboard.ask('choose-client-log')).ok, false);
  assert.equal((await dashboard.ask('client-log-status')).stale, true);
  main.procs[1].kill = () => {};
  main.procs[1].die(1); // crashed on its own: the next engine reads the saved path
  dashboard.ask('engine-restart');
  assert.equal((await dashboard.ask('client-log-status')).stale, false);
  assert.match(main.spawned[2].args[3], /outra/);
});

// ---------- Startup and exit ----------

test('app instalado: dados em %APPDATA%/TrueDiv, motor do pacote e depurador do Chromium ignorado', async () => {
  const main = await bootMain({ packaged: true, switches: { 'remote-debugging-port': '9222' } });
  assert.equal(main.app.paths.userData, join(main.folder, 'TrueDiv'));
  assert.match(main.spawned[0].command, /engine[\\/]truediv-engine\.exe$/);
  assert.equal(main.spawned[0].options.cwd, join(main.folder, 'TrueDiv'));
  assert.ok(main.called(main.app, 'removeSwitch').flat().includes('remote-debugging-port'));
  const qa = await bootMain({ packaged: true, switches: { 'user-data-dir': join(main.folder, 'qa'), 'remote-debugging-port': '9222' } });
  assert.deepEqual(qa.called(qa.app, 'removeSwitch'), [], 'a QA do pacote continua possível');
  assert.equal(qa.app.paths.userData, undefined);
});

test('segunda abertura: só encerra, sem janela nem motor', async () => {
  const main = await bootMain({ primary: false });
  await settle();
  assert.deepEqual([main.app.quits, main.windows.length, main.procs.length], [1, 0, 0]);
});

test('ícones do jogador: a página lê a pasta de dados do app e mais nada na rede', async () => {
  const main = await bootMain({ packaged: true, switches: {} });
  const request = (url) => {
    let answer;
    main.handlers.onBeforeRequest({ url, resourceType: 'image' }, (value) => (answer = value));
    return !answer.cancel;
  };
  assert.equal(request(pathToFileURL(join(main.folder, 'TrueDiv', 'data', 'cache', 'x.png')).href), true);
  assert.equal(request(pathToFileURL(join(ELECTRON_DIR, '..', 'dist', 'a.js')).href), true);
  assert.equal(request('file://servidor/pasta/x.png'), false);
  assert.equal(request('https://example.com/x.png'), false);
});

test('a última janela fechada encerra o app', async () => {
  const main = await bootMain();
  main.app.emit('window-all-closed');
  assert.equal(main.app.quits, 1);
});

test('motor que caiu e tenta de novo: as duas janelas recebem, e o "rodando" chega quando ele volta', async (t) => {
  const main = await bootMain();
  t.after(() => main.app.emit('before-quit'));
  const overlay = main.overlay.load();
  main.engine.emit('spawn');
  main.engine.die(1);
  assert.equal(overlay.received.filter((m) => m.type === 'engine_status').at(-1).message, MESSAGES.restarting);
});

test('as pastas de dados liberadas são as do app: a do jogador no instalado, a do repositório no desenvolvimento', async () => {
  for (const packaged of [true, false]) {
    let given;
    const main = await bootMain({ packaged, switches: {}, modules: { './page-lockdown.cjs': { lockDown: (options) => (given = options) } } });
    const expected = packaged ? join(main.folder, 'TrueDiv', 'data') : join(ELECTRON_DIR, '..', '..', 'data');
    assert.ok(given.folders.includes(expected), given.folders.join());
    assert.ok(given.folders.every((folder) => /data$/.test(folder)), 'só a pasta de dados, nunca a de cima');
    assert.equal(given.page, join(ELECTRON_DIR, '..', 'dist', 'index.html'));
  }
});
