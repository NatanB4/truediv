// Window opened before, during, and after a crash (A1 of the window review). The real main.cjs runs with a fake Electron and
// engine: no windows open.
// Run: node --test tools/engine_window_test.mjs
import assert from 'node:assert/strict';
import { mkdirSync, readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { test } from 'node:test';
import './electron_exit_checks.mjs'; // app exit and the remaining windows are tested together
import './electron_wiring_checks.mjs'; // main.cjs wiring and silent engine calculations run alongside these tests
import './save_action_checks.mjs';
import './engine_watchdog_checks.mjs';
import { restartLeft } from '../overlay/src/engineHealth.js';
import { bootMain } from './electron_main_kit.mjs';
import { DB_MESSAGE, tick, screen, DB_PROBLEM_EXIT, MESSAGES, createEngineRelay, require, mount, reactive } from './engine_exit_kit.mjs';
import { useEngineHealth } from '../overlay/src/useEngineHealth.js';

// ---------- Window opened after the crash ----------

const fakeWindow = () => {
  const received = [];
  return { received, isDestroyed: () => false, webContents: { send: (_channel, message) => received.push(message) } };
};

test('relay: guarda só o último engine_status e devolve o que falta da contagem, não o total', () => {
  const clock = { now: 0 };
  const open = fakeWindow();
  const relay = createEngineRelay({ windows: () => [open, null, { isDestroyed: () => true }], now: () => clock.now });
  const late = fakeWindow();
  relay.replay(late.webContents);
  assert.deepEqual(late.received, [], 'motor ainda não subiu: nada a dizer');
  relay.send({ type: 'engine_status', seq: 1, status: 'stopped', code: 1, restart_in: 24, message: MESSAGES.restarting });
  relay.send({ type: 'log', message: 'x' });
  clock.now += 10_000;
  relay.replay(late.webContents);
  assert.equal(late.received.length, 1);
  assert.equal(restartLeft(screen(late.received, clock.now).engine.restartAt, clock.now), 14);
  clock.now += 60_000;
  relay.replay(late.webContents);
  assert.equal(late.received.at(-1).restart_in, 0, 'prazo vencido continua "reiniciando", nunca "desistiu"');
  assert.equal(screen(late.received, clock.now).engine.gaveUp, false);
  relay.send({ type: 'engine_status', seq: 2, status: 'running' });
  relay.replay(late.webContents);
  assert.equal(late.received.at(-1).status, 'running');
  assert.equal(open.received.length, 3);
  relay.replay({ isDestroyed: () => true, send: () => assert.fail('página destruída: o Electron lançaria') });
});

// Real main.cjs (electron_main_kit.mjs). Each test loads a fresh app.

async function databaseFails(engine) {
  engine.emit('spawn');
  await engine.say({ type: 'db_problem', message: DB_MESSAGE });
  engine.die(DB_PROBLEM_EXIT);
}

test('Electron uses TrueDiv as the name for native dialogs', async () => {
  const main = await bootMain();
  assert.equal(main.app.name, 'TrueDiv');
});

test('main: dashboard aberta depois da queda mostra a mensagem do banco, não "Conectando…" (A1 da revisão de janelas)', async () => {
  const main = await bootMain();
  main.overlay.load();
  await databaseFails(main.engine);
  const dashboard = main.openDashboard().load();
  assert.equal(screen(dashboard.received).kind, 'stopped');
  assert.equal(screen(dashboard.received).text, DB_MESSAGE);
  assert.equal(dashboard.received.length, 1, 'uma vez só');
  assert.equal(screen(main.overlay.received).text, DB_MESSAGE, 'o overlay, aberto antes, já tinha recebido');
  // Second dashboard after closing the first.
  dashboard.close();
  assert.equal(screen(main.openDashboard().load().received).text, DB_MESSAGE);
});

test('main: janelas abertas antes da queda, e uma que ainda carregava na hora dela, ficam iguais', async () => {
  const main = await bootMain();
  main.overlay.load();
  const dashboard = main.openDashboard(); // loading: misses the messages
  await databaseFails(main.engine);
  assert.deepEqual(dashboard.received, []);
  dashboard.load();
  for (const target of [main.overlay, dashboard]) assert.equal(screen(target.received).text, DB_MESSAGE);
});

test('main: o pedido de uma janela não repete a queda na outra', async () => {
  const main = await bootMain();
  main.overlay.load();
  await databaseFails(main.engine);
  const before = main.overlay.received.length;
  main.openDashboard().load();
  assert.equal(main.overlay.received.length, before);
});

test('main: state atrasado depois da saída não muda nenhuma das duas janelas nem abre a dashboard', async () => {
  const main = await bootMain();
  main.overlay.load();
  await databaseFails(main.engine);
  await main.engine.say({ type: 'state', session_prompt: { id: 1 } });
  assert.equal(main.windows.length, 2, 'a pergunta de um motor morto não abre outra dashboard');
  assert.equal(main.called(main.windows[1], 'focus').length, 0);
  const dashboard = main.openDashboard().load();
  await main.engine.say({ type: 'state' });
  for (const target of [main.overlay, dashboard]) {
    assert.equal(screen(target.received).kind, 'stopped');
    assert.ok(!target.received.some((m) => m.type === 'state'));
  }
});

test('main: motor que cai e volta: a janela nova recebe "rodando", nunca a queda antiga, e o pedido chega ao motor', async (t) => {
  const main = await bootMain();
  main.overlay.load();
  main.engine.emit('spawn');
  t.after(() => main.app.emit('before-quit')); // no leftover restart timer
  main.engine.die(1);
  const during = main.openDashboard().load();
  assert.equal(screen(during.received).text, MESSAGES.restarting);
  assert.ok(restartLeft(screen(during.received).engine.restartAt, Date.now()) > 0);
  for (let i = 0; i < 60 && main.procs.length < 2; i += 1) await new Promise((resolve) => setTimeout(resolve, 100));
  assert.equal(main.procs.length, 2, 'o supervisor subiu outro');
  const back = main.procs[1];
  back.emit('spawn');
  during.close();
  const later = main.openDashboard().load();
  assert.equal(later.received.length, 1);
  assert.equal(later.received[0].status, 'running');
  assert.deepEqual(back.written.at(-1), { cmd: 'state' });
  await back.say({ type: 'state' });
  for (const target of [main.overlay, later]) assert.equal(screen(target.received).kind, 'running');
});

// ---------- Who sends what, and what the engine does not receive ----------

const { MESSAGES: MAILBOX } = require('../overlay/electron/engine-mailbox.cjs');
const { SILENT_MS, STARTING_MS } = require('../overlay/electron/engine-watchdog.cjs');
const errors = (target) => target.received.filter((m) => m.type === 'error');

test('main: comando que apaga sai da dashboard e não sai do overlay, de um iframe nem de outra página (F18)', async () => {
  const main = await bootMain();
  const overlay = main.overlay.load();
  const dashboard = main.openDashboard().load();
  main.engine.emit('spawn');
  main.engine.written.length = 0;
  const erase = { id: 1, confirm: true, protected: true, mark: 'marca' };
  overlay.ask('engine-command', 'session_delete', erase);
  dashboard.frame = { parent: {} };
  dashboard.ask('engine-command', 'session_delete', erase);
  dashboard.frame = { url: 'https://example.com/' };
  dashboard.ask('engine-command', 'captures_clear', { confirm: true });
  dashboard.frame = null;
  for (const cmd of ['reset', 'quit', 'support_bundle', 'constructor']) dashboard.ask('engine-command', cmd, { path: 'C:/x' });
  assert.deepEqual(main.engine.written, []);
  dashboard.ask('engine-command', 'session_delete', { ...erase, extra: 1 });
  assert.deepEqual(main.engine.written, [{ cmd: 'session_delete', ...erase }]);
});

test('main: comando grande demais não chega ao motor e quem mandou fica sabendo; os dois seguintes chegam', async () => {
  const main = await bootMain();
  const dashboard = main.openDashboard().load();
  main.engine.emit('spawn');
  main.engine.written.length = 0;
  dashboard.ask('engine-command', 'session_new', { name: 'x'.repeat(300 * 1024) });
  assert.deepEqual(main.engine.written, []);
  assert.deepEqual(
    errors(dashboard).map((m) => m.undelivered),
    ['session_new'],
  );
  dashboard.ask('engine-command', 'session_new', { name: 'a' });
  dashboard.ask('engine-command', 'session_rename', { id: 2, name: 'b' });
  assert.deepEqual(main.engine.written, [
    { cmd: 'session_new', name: 'a' },
    { cmd: 'session_rename', id: 2, name: 'b' },
  ]);
});

test('main: o overlay não minimiza, não maximiza e não lê o que é da dashboard; e não encerra o app', async () => {
  const main = await bootMain();
  const overlay = main.overlay.load();
  overlay.ask('minimize');
  overlay.ask('toggle-maximize');
  assert.equal(overlay.minimized || overlay.maximized, false, 'sem ícone na barra, o overlay não teria como voltar');
  for (const channel of ['save-csv', 'save-support-bundle', 'client-log-status', 'find-client-log', 'choose-client-log', 'display-check']) {
    assert.equal(await overlay.ask(channel), null, channel);
  }
  const dashboard = main.openDashboard().load();
  dashboard.ask('minimize');
  dashboard.ask('toggle-maximize');
  assert.equal(dashboard.minimized && dashboard.maximized, true);
  overlay.ask('close');
  overlay.ask('dashboard-close-choice', 'quit');
  assert.equal(main.app.quits, 0);
  assert.equal(dashboard.destroyed, false);
});

test('main: escolha da sessão engolida pela troca do motor: só quem escolheu é avisado', async (t) => {
  const main = await bootMain();
  t.after(() => main.app.emit('before-quit'));
  const overlay = main.overlay.load();
  main.engine.emit('spawn');
  const dashboard = main.openDashboard().load();
  await main.engine.say({ type: 'state', session_prompt: { id: 1 } });
  dashboard.ask('engine-command', 'session_open_choice', { choice: 'new', remember: false });
  main.engine.die(75);
  assert.deepEqual(
    errors(dashboard).map((m) => m.message),
    [MAILBOX.choice],
  );
  assert.deepEqual(errors(overlay), []);
});

test('main: motor parado: o comando avisa, o catálogo espera e vai ao motor seguinte; o relatório diz que não saiu', async (t) => {
  const main = await bootMain();
  t.after(() => main.app.emit('before-quit'));
  main.engine.emit('spawn');
  const dashboard = main.openDashboard().load();
  main.engine.die(1);
  dashboard.ask('engine-command', 'catalog', { scope: 'label' });
  dashboard.ask('engine-command', 'loot_exclude', { item_id: 'divine' });
  assert.deepEqual(
    errors(dashboard).map((m) => m.undelivered),
    ['loot_exclude'],
  );
  main.dialogs.save = { canceled: false, filePath: 'C:/relatorio.zip' };
  assert.deepEqual(await dashboard.ask('save-support-bundle'), { ok: false, message: MAILBOX.stopped });
  dashboard.ask('engine-restart');
  main.procs[1].emit('spawn');
  assert.deepEqual(
    main.procs[1].written.filter((m) => m.cmd !== 'state'),
    [{ cmd: 'catalog', scope: 'label' }],
  );
});

test('main: salvar o relatório manda ao motor o caminho escolhido no sistema, nunca o da página', async () => {
  const main = await bootMain();
  main.engine.emit('spawn');
  const dashboard = main.openDashboard().load();
  main.dialogs.save = { canceled: false, filePath: 'C:/relatorio' };
  assert.deepEqual(await dashboard.ask('save-support-bundle', 'C:/da-pagina.zip'), { ok: true });
  assert.deepEqual(main.engine.written.at(-1), { cmd: 'support_bundle', path: 'C:/relatorio.zip' });
});

// ---------- Live but silent engine (clock calculations are in engine_watchdog_checks.mjs) ----------

test('main e telas: o banco em uso aparece nas duas janelas e some quando o motor abre', async (t) => {
  const main = await bootMain();
  t.after(() => main.app.emit('before-quit'));
  main.overlay.load();
  main.engine.emit('spawn');
  const message = 'O banco do TrueDiv está em uso por outro programa. Feche esse programa. O TrueDiv continua sozinho quando o banco for liberado.';
  await main.engine.say({ type: 'db_wait', kind: 'busy', message });
  await main.engine.say({ type: 'log', message });

  const dashboard = main.openDashboard().load();
  const screens = [main.overlay, dashboard].map((window) => {
    const view = mount(() => useEngineHealth(reactive({ alive: false, health: null })));
    t.after(() => view.unmount());
    window.received.forEach(view.onMessage);
    return view;
  });
  for (const view of screens) {
    assert.equal(view.problem.value?.title, 'Banco em uso');
    assert.equal(view.problem.value.detail, message);
  }

  await main.engine.say({ type: 'state' });
  [main.overlay, dashboard].forEach((window, index) => {
    screens[index].onMessage(window.received.at(-1));
    assert.equal(screens[index].problem.value, null);
  });
  dashboard.close();
  assert.ok(!main.openDashboard().load().received.some((entry) => entry.type === 'db_wait'));
});

test('main: o motor que espera o banco não vira motor mudo', async (t) => {
  t.mock.timers.enable({ apis: ['setInterval', 'Date'], now: 1_000_000 });
  const main = await bootMain();
  t.after(() => main.app.emit('before-quit'));
  const dashboard = main.openDashboard().load();
  main.engine.emit('spawn');
  await main.engine.say({ type: 'db_wait', kind: 'busy', message: 'x' });
  for (let i = 0; i < (2 * STARTING_MS) / 1000; i += 1) t.mock.timers.tick(1000);
  assert.ok(!dashboard.received.some((m) => m.type === 'engine_silent'));
});

test('main: "Tentar de novo" troca o motor mudo, e com o motor respondendo não faz nada', async (t) => {
  t.mock.timers.enable({ apis: ['setInterval', 'Date'], now: 1_000_000 });
  const main = await bootMain();
  t.after(() => main.app.emit('before-quit'));
  const dashboard = main.openDashboard().load();
  const killed = [];
  main.engine.kill = () => killed.push(1);
  main.engine.emit('spawn');
  await main.engine.say({ type: 'state' });
  dashboard.ask('engine-restart');
  assert.deepEqual(killed, [], 'motor vivo e respondendo');
  for (let i = 0; i < SILENT_MS / 1000; i += 1) t.mock.timers.tick(1000);
  assert.ok(dashboard.received.some((m) => m.type === 'engine_silent' && m.silent));
  dashboard.ask('engine-restart');
  assert.deepEqual(killed, [1]);
});

test('main: motor mudo que o Windows não deixa encerrar: diz para fechar e abrir', async (t) => {
  t.mock.timers.enable({ apis: ['setInterval', 'Date'], now: 1_000_000 });
  const main = await bootMain();
  t.after(() => main.app.emit('before-quit'));
  const dashboard = main.openDashboard().load();
  main.engine.kill = () => main.engine.emit('error', Object.assign(new Error('kill EPERM'), { code: 'EPERM' }));
  main.engine.emit('spawn');
  await main.engine.say({ type: 'state' });
  for (let i = 0; i < SILENT_MS / 1000; i += 1) t.mock.timers.tick(1000);
  assert.equal(errors(dashboard).length, 1, 'o aviso de que está mudo');
  dashboard.ask('engine-restart');
  assert.equal(errors(dashboard).length, 2);
  assert.match(errors(dashboard).at(-1).message, /Feche e abra o TrueDiv/);
  main.engine.written.length = 0;
  dashboard.ask('engine-command', 'session_new', {});
  assert.deepEqual(main.engine.written, [{ cmd: 'session_new' }], 'o motor antigo continua e recebe');
});

// ---------- Files the dashboard saves ----------

test('main: o CSV vai para onde o jogador escolheu, sem temporário sobrando; pasta que não existe vira mensagem', async () => {
  const main = await bootMain();
  const dashboard = main.openDashboard().load();
  const target = join(main.folder, 'mapas.csv');
  writeFileSync(target, 'antigo');
  main.dialogs.save = { canceled: false, filePath: target };
  assert.equal((await dashboard.ask('save-csv', '../../fora do lugar.exe', 'a;b')).ok, true);
  assert.match(main.dialogs.options.defaultPath, /fora-do-lugar\.exe\.csv$/, 'o nome da página não escolhe pasta nem extensão');
  assert.equal(readFileSync(target, 'utf8'), 'a;b');
  assert.ok(!readdirSync(main.folder).some((name) => name.includes('tmp')));
  for (const gone of [join(target, 'dentro de um arquivo.csv'), join(main.folder, 'pasta que sumiu', 'x.csv')]) {
    main.dialogs.save = { canceled: false, filePath: gone };
    assert.equal((await dashboard.ask('save-csv', 'x.csv', 'c')).ok, false);
  }
  assert.ok(!readdirSync(main.folder).includes('pasta que sumiu'), 'o CSV não cria pasta');
  assert.equal(readFileSync(target, 'utf8'), 'a;b');
});

test('main: o CSV é gravado de forma atômica e tem teto; o que não serve nem abre o "Salvar como"', async () => {
  const written = [];
  const main = await bootMain({ modules: { './atomic-file.cjs': { writeFileAtomic: (...args) => written.push(args) } } });
  const dashboard = main.openDashboard().load();
  const target = join(main.folder, 'mapas.csv');
  main.dialogs.save = { canceled: false, filePath: target };
  for (const text of ['y'.repeat(5_000_001), { toString: () => 'z' }, null, undefined, 5, ['a']]) {
    assert.equal((await dashboard.ask('save-csv', 'x.csv', text)).ok, false);
  }
  assert.equal(main.dialogs.options, undefined);
  const biggest = 'y'.repeat(5_000_000);
  assert.equal((await dashboard.ask('save-csv', 'x.csv', biggest)).ok, true);
  assert.equal(written.length, 1);
  assert.equal(written[0][0], target);
  assert.ok(written[0][1] === biggest);
  assert.ok(!readdirSync(main.folder).includes('mapas.csv'), 'nada grava por fora da escrita atômica');
});

test('main: disco cheio ao guardar a posição do overlay não derruba o app', async () => {
  const main = await bootMain();
  const overlay = main.overlay.load();
  mkdirSync(join(main.folder, 'window.json.truediv-tmp')); // the temporary file cannot be created
  overlay.ask('overlay-corner', 'bottom-right');
  overlay.ask('set-mode', 'compact');
  assert.equal(overlay.ask('get-mode'), 'compact', 'vale até fechar');
});

test('main: as duas janelas isoladas, sem Node, sem corretor que baixa dicionário, e o bloqueio ligado antes da primeira', async () => {
  const main = await bootMain();
  const dashboard = main.openDashboard();
  for (const target of [main.overlay, dashboard]) {
    const { contextIsolation, nodeIntegration, sandbox, spellcheck, webSecurity = true, webviewTag = false } = target.options.webPreferences;
    assert.deepEqual({ contextIsolation, nodeIntegration, sandbox, spellcheck, webSecurity, webviewTag }, PREFERENCES);
    assert.deepEqual(target.openHandler({ url: 'https://example.com' }), { action: 'deny' });
    let prevented = false;
    target.webContents.emit('will-navigate', { preventDefault: () => (prevented = true) });
    assert.ok(prevented);
  }
  assert.ok(main.handlers.setPermissionRequestHandler && main.handlers.setPermissionCheckHandler && main.handlers.onBeforeRequest);
});
const PREFERENCES = { contextIsolation: true, nodeIntegration: false, sandbox: true, spellcheck: false, webSecurity: true, webviewTag: false };

// ---------- Dashboard zoom ----------

test('zoom da dashboard: Ctrl + − e 0, limitado pela largura, salvo, e só com Ctrl', async () => {
  const main = await bootMain();
  const dashboard = main.openDashboard().load();
  dashboard.contentSize = [1920, 1000];
  const key = (input) => {
    let prevented = false;
    dashboard.webContents.emit('before-input-event', { preventDefault: () => (prevented = true) }, { type: 'keyDown', control: true, ...input });
    return prevented;
  };
  assert.equal(key({ key: '+' }), true);
  assert.equal(dashboard.zoom, 1.1);
  key({ key: '=' });
  key({ code: 'NumpadAdd' });
  assert.equal(dashboard.zoom, 1.3);
  assert.equal(key({ key: '-' }), true);
  assert.equal(dashboard.zoom, 1.2);
  for (const input of [{ key: '+', control: false }, { key: '+', alt: true }, { key: '+', type: 'keyUp' }, { key: 'a' }]) {
    assert.equal(key(input), false, JSON.stringify(input));
    assert.equal(dashboard.zoom, 1.2);
  }
  dashboard.webContents.emit('zoom-changed', {}, 'in');
  assert.equal(dashboard.zoom, 1.3);
  dashboard.contentSize = [960, 600];
  dashboard.emit('resize');
  assert.equal(dashboard.zoom, 1, 'estreita: o zoom cede');
  dashboard.contentSize = [1920, 1000];
  dashboard.emit('resize');
  assert.equal(dashboard.zoom, 1.3, 'larga de novo: volta ao escolhido');
  const again = await bootMain({ folder: main.folder });
  const reopened = again.openDashboard().load();
  reopened.contentSize = [1920, 1000];
  reopened.webContents.emit('did-finish-load');
  assert.equal(reopened.zoom, 1.3, 'salvo');
  key({ key: '0' });
  assert.equal(dashboard.zoom, 1);
});
