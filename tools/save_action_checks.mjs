// Save regressions, run with engine_window_test.mjs, without opening Electron.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { test } from 'node:test';
import { useEngineReplies } from '../overlay/src/dashboard/useEngineReplies.js';
import { setLanguage } from '../overlay/src/i18n/index.js';
import { bootMain } from './electron_main_kit.mjs';
import { mount, tick } from './engine_exit_kit.mjs';

test('tela: CSV aceita um pedido por vez e libera com a resposta ou com o prazo', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  setLanguage('ja');
  const commands = [];
  let finishDialog;
  const api = {
    command: (...args) => commands.push(args),
    saveCsv: () => new Promise((resolve) => (finishDialog = resolve)),
  };
  const view = mount(() => useEngineReplies(api));
  t.after(() => {
    view.unmount();
    setLanguage('pt-BR');
  });
  view.onMessage({ type: 'session_receipt', session: { id: 7 } });
  view.exportCsv(7);
  view.exportCsv(7);
  assert.deepEqual(commands, [['session_csv', { session: 7, language: 'ja' }]]);
  setLanguage('pt-BR');
  assert.equal(view.exporting.value, true);
  view.onMessage({ type: 'session_csv', session: 7, filename: 'mapas.csv', text: 'a;b' });
  assert.equal(view.exporting.value, true);
  const error = { ok: false, message: 'Não foi possível acessar a pasta Documentos.' };
  finishDialog(error);
  await tick();
  assert.deepEqual(view.exported.value, error);
  assert.equal(view.exporting.value, false);

  view.exportCsv(7);
  t.mock.timers.tick(120_000);
  assert.equal(view.exporting.value, false);
  assert.match(view.exported.value.message, /motor.*CSV/i);
  assert.doesNotMatch(view.exported.value.message, /confira o arquivo/i);
  finishDialog = null;
  view.onMessage({ type: 'session_csv', session: 7, filename: 'mapas.csv', text: 'a;b' });
  assert.equal(finishDialog, null, 'resposta vencida não abre o seletor');

  view.exportCsv(7);
  t.mock.timers.tick(119_000);
  view.onMessage({ type: 'session_csv', session: 7, filename: 'mapas.csv', text: 'a;b' });
  t.mock.timers.tick(120_000);
  assert.equal(view.exporting.value, true, 'aguarda a escolha no seletor do Windows');
  assert.equal(view.exported.value, null);
  const success = { ok: true, message: 'Salvo em mapas.csv.' };
  finishDialog(success);
  await tick();
  assert.deepEqual(view.exported.value, success);
  assert.equal(view.exporting.value, false);
});

test('tela: relatório mostra a falha na própria seção e aguarda a confirmação da gravação', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const error = { ok: false, message: 'Não foi possível acessar a pasta Documentos.' };
  let reply = error;
  let finishDialog;
  let calls = 0;
  const api = {
    async saveSupportBundle() {
      calls += 1;
      return reply;
    },
  };
  const view = mount(() => useEngineReplies(api));
  t.after(() => view.unmount());
  const info = view.dataInfo;
  const saving = info.saveBundle();
  info.saveBundle();
  assert.equal(calls, 1);
  assert.equal(info.savingBundle, true);
  await saving;
  assert.deepEqual(info.bundle, error);
  assert.equal(info.savingBundle, false);

  reply = { ok: true };
  await info.saveBundle();
  assert.equal(info.savingBundle, true, 'o motor ainda não confirmou o ZIP');
  view.onMessage({ type: 'support_bundle', ok: true, message: 'Salvo.' });
  assert.equal(info.savingBundle, false);
  assert.equal(info.bundle.message, 'Salvo.');

  reply = new Promise((resolve) => (finishDialog = resolve));
  const choosing = info.saveBundle();
  t.mock.timers.tick(120_000);
  assert.equal(info.savingBundle, true, 'aguarda a escolha no seletor do Windows');
  assert.equal(info.bundle, null);
  finishDialog({ ok: true });
  await choosing;
  t.mock.timers.tick(119_000);
  assert.equal(info.savingBundle, true, 'o prazo começa quando fecha o seletor');
  t.mock.timers.tick(1000);
  assert.equal(info.savingBundle, false);
  assert.match(info.bundle.message, /tempo|confirmação/i);
  view.onMessage({ type: 'support_bundle', ok: true, message: 'Salvo.' });
  assert.equal(info.bundle.message, 'Salvo.', 'a confirmação tardia substitui o aviso');
});

for (const [channel, args] of [
  ['save-csv', ['mapas.csv', 'a;b']],
  ['save-support-bundle', []],
]) {
  test(`main: ${channel} devolve mensagem e grava no log se a pasta Documentos falhar`, async (t) => {
    const main = await bootMain({ packaged: true });
    t.after(() => main.app.emit('before-quit'));
    const dashboard = main.openDashboard().load();
    const getPath = main.app.getPath;
    main.app.getPath = (name) => {
      if (name === 'documents') throw new Error('Failed to get documents path');
      return getPath(name);
    };

    const result = await dashboard.ask(channel, ...args);
    assert.equal(result.ok, false);
    assert.match(result.message, /pasta Documentos/);
    assert.doesNotMatch(result.message, /Failed to get/);
    assert.equal(main.dialogs.options, undefined);
    const log = readFileSync(join(main.folder, 'logs', 'engine.log'), 'utf8');
    assert.ok(log.includes(channel));
    assert.match(log, /Failed to get documents path/);
    main.app.getPath = getPath;
    assert.deepEqual(await dashboard.ask(channel, ...args), { ok: null }, 'liberou para tentar de novo');
  });

  test(`main: ${channel} ignora outra abertura enquanto o seletor ainda está aberto`, async (t) => {
    const main = await bootMain();
    t.after(() => main.app.emit('before-quit'));
    const dashboard = main.openDashboard().load();
    let finishDialog;
    let calls = 0;
    main.electron.dialog.showSaveDialog = () => {
      calls += 1;
      return new Promise((resolve) => (finishDialog = resolve));
    };

    const first = dashboard.ask(channel, ...args);
    const second = await dashboard.ask(channel, ...args);
    assert.equal(calls, 1);
    assert.equal(second.ok, false);
    assert.match(second.message, /janela de salvamento aberta/);
    finishDialog({ canceled: true });
    assert.deepEqual(await first, { ok: null });
  });
}
