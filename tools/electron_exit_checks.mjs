// A saída do app (o motor grava o mapa em andamento antes de o processo acabar) e o que acontece com a janela que sobra: main.cjs de
// verdade. Importado por engine_window_test.mjs (não roda sozinho).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { bootMain } from './electron_main_kit.mjs';

const QUIT_MS = 8000;

// Pede para sair como o Electron: 'before-quit', as janelas fecham, 'will-quit'. Devolve se o app saiu.
function leave(main) {
  main.app.emit('before-quit');
  for (const window of main.windows) if (!window.destroyed) window.close();
  return finish(main);
}
function finish(main) {
  let held = false;
  main.app.emit('will-quit', { preventDefault: () => (held = true) });
  return !held;
}
async function running(t) {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const main = await bootMain();
  main.engine.emit('spawn');
  await main.engine.say({ type: 'state' });
  main.engine.kills = 0;
  main.engine.kill = () => (main.engine.kills += 1);
  return main;
}

test('ao sair: o motor recebe quit, e o app espera ele gravar; só então sai, e nenhum outro sobe', async (t) => {
  const main = await running(t);
  assert.equal(leave(main), false, 'o motor ainda está gravando');
  assert.deepEqual(main.engine.written.filter(({ cmd }) => cmd === 'quit').length, 1);
  assert.ok(main.windows.every((window) => window.destroyed), 'as janelas não esperam');
  t.mock.timers.tick(QUIT_MS - 1);
  assert.deepEqual([main.engine.kills, main.app.quits], [0, 0]);
  main.engine.die(0);
  assert.equal(main.app.quits, 1);
  assert.equal(finish(main), true);
  t.mock.timers.tick(120_000);
  assert.deepEqual([main.engine.kills, main.app.quits, main.procs.length], [0, 1, 1]);
});

test('ao sair: motor preso não segura o app além do prazo, nem se o Windows negar o encerramento', async (t) => {
  for (const denied of [false, true]) {
    const main = await running(t);
    if (!denied) {
      main.engine.kill = () => {
        main.engine.kills += 1;
        main.engine.die(1);
      };
    } else {
      main.engine.kill = () => {
        main.engine.kills += 1;
        main.engine.emit('error', Object.assign(new Error('negado'), { code: 'EPERM' }));
      };
    }
    assert.equal(leave(main), false);
    t.mock.timers.tick(QUIT_MS - 1);
    assert.equal(main.engine.kills, 0);
    t.mock.timers.tick(1);
    assert.equal(main.engine.kills, 1);
    assert.equal(main.app.quits, 1, 'sai uma vez');
    assert.equal(finish(main), true);
    t.mock.timers.tick(120_000);
    assert.deepEqual([main.app.quits, main.procs.length], [1, 1]);
    t.mock.timers.reset();
  }
});

test('ao sair: pedir de novo no meio da espera não encerra o motor nem recomeça o prazo', async (t) => {
  const main = await running(t);
  leave(main);
  t.mock.timers.tick(3000);
  assert.equal(finish(main), false);
  t.mock.timers.tick(QUIT_MS - 3000);
  assert.deepEqual([main.engine.kills, main.app.quits], [1, 1]);
  t.mock.timers.tick(120_000);
  assert.deepEqual([main.engine.kills, main.app.quits], [1, 1], 'um prazo só');
});

test('ao sair: sem motor (nem subiu, ou já saiu), o app não espera nada', async (t) => {
  const gone = await running(t);
  gone.app.emit('before-quit');
  gone.engine.die(0);
  assert.equal(finish(gone), true);
  t.mock.timers.reset();
  const failed = await bootMain();
  failed.engine.emit('error', new Error('ENOENT'));
  assert.equal(leave(failed), true);
});

test('ao sair: o motor que ainda não mandou o primeiro state não tem mapa a gravar, e não é esperado', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const starting = await bootMain();
  assert.equal(leave(starting), true, 'nem subiu');
  const quiet = await bootMain();
  quiet.engine.emit('spawn');
  for (const type of ['log', 'db_wait', 'catalog']) await quiet.engine.say({ type });
  assert.equal(leave(quiet), true, 'só avisos da partida');
  assert.deepEqual(quiet.engine.written.at(-1), { cmd: 'quit' }, 'mas é avisado');
  const replaced = await bootMain();
  replaced.engine.emit('spawn');
  await replaced.engine.say({ type: 'state' });
  replaced.engine.die(75);
  t.mock.timers.tick(300);
  replaced.procs[1].emit('spawn');
  assert.equal(leave(replaced), true, 'o state era do motor anterior');
  const rising = await bootMain();
  rising.engine.emit('spawn');
  await rising.engine.say({ type: 'state' });
  rising.engine.die(75);
  t.mock.timers.tick(300);
  assert.equal(rising.procs.length, 2);
  assert.equal(leave(rising), true, 'o novo ainda nem subiu');
});

test('ao sair: erro de um motor ainda vivo mantém a espera até a saída', async (t) => {
  const main = await running(t);
  assert.equal(leave(main), false);
  main.engine.emit('error', new Error('EPERM'));
  assert.equal(main.app.quits, 0);
  assert.equal(finish(main), false);
  main.engine.die(0);
  assert.equal(main.app.quits, 1);
  assert.equal(finish(main), true);
});

// ---------- Aberto de novo enquanto espera ----------

function confirmQuit(main) {
  const dashboard = main.openDashboard().load();
  dashboard.ask('close');
  dashboard.ask('dashboard-close-choice', 'quit');
}

test('aberto de novo enquanto o motor grava: outro app abre quando este sair, um só, por mais vezes que o jogador clique', async (t) => {
  const main = await running(t);
  confirmQuit(main);
  assert.equal(main.app.quits, 1);
  assert.equal(leave(main), false);
  assert.equal(main.app.relaunches, 0, 'sair sozinho não reabre');
  for (let i = 0; i < 3; i += 1) main.app.emit('second-instance');
  assert.equal(main.app.relaunches, 1);
  assert.equal(main.windows.length, 2, 'nenhuma janela nova neste app');
  main.engine.die(0);
  assert.equal(finish(main), true);
  main.app.emit('second-instance');
  assert.equal(main.app.relaunches, 1);
});

test('aberto de novo com as janelas ainda fechando: não mostra nada deste app', async (t) => {
  const main = await running(t);
  confirmQuit(main);
  main.app.emit('before-quit');
  const raised = main.called(main.overlay, 'moveTop').length;
  main.app.emit('second-instance');
  assert.deepEqual([main.called(main.overlay, 'moveTop').length, main.app.relaunches], [raised, 1]);
  leave(main);
  main.engine.die(0);
});

test('aberto de novo com o app no ar: mostra as duas janelas', async (t) => {
  const main = await bootMain();
  t.after(() => main.app.emit('before-quit'));
  const dashboard = main.openDashboard().load();
  dashboard.ask('minimize');
  main.app.emit('second-instance');
  assert.deepEqual([main.app.relaunches, main.called(main.overlay, 'showInactive').length], [0, 1]);
  assert.equal(dashboard.minimized, false);
});

test('Fechar pelo menu do Windows pede confirmação e reabre durante a espera só após confirmar', async (t) => {
  const main = await running(t);
  const dashboard = main.openDashboard().load();
  dashboard.systemCommand(0xf063); // os 4 bits de baixo não contam
  dashboard.close();
  assert.equal(dashboard.destroyed, false);
  assert.equal(dashboard.sent.at(-1)[0], 'dashboard-close-requested');
  dashboard.ask('dashboard-close-choice', 'cancel');
  assert.equal(main.app.quits, 0);
  dashboard.systemCommand(0xf060);
  dashboard.close();
  dashboard.ask('dashboard-close-choice', 'quit');
  assert.equal(main.app.quits, 1);
  assert.equal(leave(main), false);
  main.app.emit('second-instance');
  assert.equal(main.app.relaunches, 1);
  main.engine.die(0);
});

test('Alt+F4 com a dashboard travada oferece confirmação nativa e Fechar ainda aguarda o motor', async (t) => {
  const main = await running(t);
  const dashboard = main.openDashboard().load();
  main.dialogs.response = 0;
  dashboard.systemCommand(0xf060);
  dashboard.close();
  assert.equal(dashboard.destroyed, false);
  assert.equal(main.app.quits, 0);
  t.mock.timers.tick(2_000);
  await Promise.resolve();
  assert.equal(main.dialogs.messages.length, 1);
  const [{ owner, options }] = main.dialogs.messages;
  assert.equal(owner, dashboard);
  assert.deepEqual(options.buttons, ['Fechar', 'Minimizar', 'Cancelar']);
  assert.equal(options.buttons[options.cancelId], 'Cancelar');
  assert.equal(options.buttons[options.defaultId], 'Minimizar');
  assert.equal(main.app.quits, 1);
  main.app.emit('before-quit');
  assert.equal(dashboard.destroyed, true, 'dispensa a resposta do renderizador travado para fechar a janela');
  assert.deepEqual(main.engine.written.at(-1), { cmd: 'quit' });
  assert.equal(finish(main), false);
  assert.equal(main.engine.kills, 0);
  main.engine.die(0);
  assert.equal(finish(main), true);
});

test('dashboard que mostrou o diálogo só usa o nativo se travar, com Cancelar e Minimizar disponíveis', async (t) => {
  const main = await running(t);
  t.after(() => main.app.emit('before-quit'));
  const dashboard = main.openDashboard().load();
  for (const response of [2, 1]) {
    main.dialogs.response = response;
    dashboard.ask('close');
    dashboard.ask('dashboard-close-shown');
    const previous = main.dialogs.messages.length;
    t.mock.timers.tick(3_000);
    assert.equal(main.dialogs.messages.length, previous);
    dashboard.emit('unresponsive');
    dashboard.emit('unresponsive');
    await Promise.resolve();
    assert.equal(main.dialogs.messages.length, previous + 1);
    assert.equal(dashboard.minimized, response === 1);
    assert.equal(dashboard.destroyed, false);
    assert.equal(main.app.quits, 0);
  }
});

test('WM_CLOSE direto do instalador encerra sem oferecer escolha nem reabrir', async (t) => {
  for (const dashboardLast of [false, true]) {
    const main = await running(t);
    const dashboard = main.openDashboard().load();
    for (const win of dashboardLast ? [main.overlay, dashboard] : [dashboard, main.overlay]) win.close();
    assert.ok(main.windows.every((window) => window.destroyed));
    assert.ok(!dashboard.sent.some(([channel]) => channel === 'dashboard-close-requested'));
    main.app.emit('window-all-closed');
    assert.equal(leave(main), false);
    main.app.emit('second-instance');
    assert.equal(main.app.relaunches, 0);
    main.engine.die(0);
    t.mock.timers.reset();
  }
});

test('os outros comandos do menu do Windows (mover, minimizar, restaurar) não contam como fechar', async (t) => {
  const main = await running(t);
  main.overlay.load();
  for (const code of [0xf000, 0xf010, 0xf020, 0xf030, 0xf090, 0xf120, 0xf050, 0xf070, 0x0060]) main.overlay.systemCommand(code);
  main.overlay.close();
  main.windows[1].close();
  main.app.emit('window-all-closed');
  assert.equal(leave(main), false);
  main.app.emit('second-instance');
  assert.equal(main.app.relaunches, 0);
});

test('o X da dashboard também confirma a saída quando o gancho do Windows não está disponível', async () => {
  const main = await bootMain({ hooks: false });
  confirmQuit(main);
  assert.equal(main.app.quits, 1);
});

test('ao sair: a última mensagem do motor não abre a dashboard, e a segunda abertura reabre o app em vez de mexer na janela fechada', async (t) => {
  const main = await running(t);
  confirmQuit(main);
  leave(main);
  await main.engine.say({ type: 'state', session_prompt: { id: 1 } });
  main.app.emit('second-instance');
  assert.deepEqual([main.windows.length, main.app.relaunches], [2, 1]);
});

// ---------- Overlay fechado por outro programa, com a dashboard aberta ----------

test('overlay fechado por fora: a dashboard é avisada e Mostrar overlay abre uma nova janela', async (t) => {
  const main = await bootMain();
  t.after(() => main.app.emit('before-quit'));
  main.overlay.load().emit('ready-to-show');
  main.engine.emit('spawn');
  const dashboard = main.openDashboard().load();
  main.overlay.close();
  assert.deepEqual(dashboard.sent.at(-1), ['overlay-visibility', false]);
  assert.deepEqual(dashboard.ask('display-check'), { scale: 1, displays: 1, overlay_visible: false, overlay_on_screen: false });
  for (const mode of ['minimal', 'compact', 'extended']) dashboard.ask('set-mode', mode);
  dashboard.ask('overlay-corner', 'center');
  dashboard.ask('overlay-visible', true);
  const reopened = main.windows.at(-1);
  assert.notEqual(reopened, dashboard);
  reopened.load().emit('ready-to-show');
  assert.deepEqual(dashboard.sent.at(-1), ['overlay-visibility', true]);
  main.electron.nativeTheme.emit('updated');
  main.electron.screen.emit('display-metrics-changed');
  await main.engine.say({ type: 'state' });
  assert.equal(dashboard.ask('get-mode'), 'extended');
  assert.equal(dashboard.ask('get-overlay-visible'), true);
  assert.equal(main.app.quits, 0);
  assert.equal(main.procs.length, 1);
  assert.equal(dashboard.ask('engine-command', 'state'), undefined);
});
