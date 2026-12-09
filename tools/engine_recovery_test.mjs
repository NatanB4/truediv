// Engine recovery: the real useEngineHealth mounted without a display and what the dashboard requests again.
// Run: node --test tools/engine_recovery_test.mjs
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import path from 'node:path';
import { mock, test } from 'node:test';
import { askAgain } from '../overlay/src/dashboard/engineRecovered.js';
import { initialLive } from '../overlay/src/dashboard/liveState.js';
import { useSessions } from '../overlay/src/dashboard/sessions.js';
import { useRunHistory } from '../overlay/src/dashboard/useRunHistory.js';
import { STALE_MS } from '../overlay/src/engineHealth.js';
import { useEngineHealth } from '../overlay/src/useEngineHealth.js';
import { DATABASE_RECOVERY, useDatabaseRecovery } from '../overlay/src/dashboard/useDatabaseRecovery.js';
import { component, mount as mountDom, text, vue } from './click_dom.mjs';
import { setLanguage } from '../overlay/src/i18n/index.js';
import { tick, supervised, giveUp, crashes, mount, reactive, ref } from './engine_exit_kit.mjs';

const require = createRequire(import.meta.url);
const { createDatabaseRecovery } = require('../overlay/electron/database-recovery.cjs');
const { recoveryLaunch } = require('../overlay/electron/engine-runtime.cjs');
const { createEngineRelay } = require('../overlay/electron/engine-relay.cjs');

test('the interrupted restore notice goes to the dashboard once even if the dashboard opens later', () => {
  const sent = [];
  const relay = createEngineRelay({ windows: () => [] });
  const dashboard = { send: (_channel, message) => sent.push(message) };
  const overlay = { send: () => assert.fail('notice is only shown in the dashboard') };
  relay.send({ type: 'restore_interrupted' });
  relay.replay(overlay);
  relay.replay(dashboard, true);
  relay.replay(dashboard, true);
  assert.deepEqual(sent, [{ type: 'restore_interrupted' }]);
});

test('the recovery button confirms once, runs the packaged CLI directly and restarts after success', async (t) => {
  setLanguage('en');
  t.after(() => setLanguage('pt-BR'));
  const oldWindow = globalThis.window;
  globalThis.window = { truediv: {} };
  t.after(() => (globalThis.window = oldWindow));
  const motor = supervised();
  const backup = { name: 'truediv-20261208-142500-daily.db', at: '2026-12-08T14:25:00Z' };
  await motor.last().say({ type: 'db_problem', kind: 'corrupt', message: 'CLI fallback', backups: [backup] });
  motor.last().die(76);
  const status = vue.ref(motor.statuses().at(-1));
  let answer, finish, invocation;
  const confirms = [];
  const folder = path.resolve('synthetic TrueDiv data');
  const recovery = createDatabaseRecovery({
    supervisor: motor.supervisor,
    launch: (action) => ({ command: 'truediv-engine.exe', args: [action, '--db', path.join(folder, 'data', 'truediv.db')], cwd: folder }),
    run: (...args) => {
      finish = args.pop();
      invocation = args;
    },
    dialog: { showMessageBox: (_parent, options) => (confirms.push(options), new Promise((resolve) => (answer = resolve))) },
    window: () => ({ isDestroyed: () => false }),
    quitting: () => false,
    log: () => {},
  });
  const Settings = await component('dashboard/BackupsSection.vue');
  const Banner = await component('dashboard/DashboardStartup.vue');
  const Harness = {
    setup() {
      vue.provide(DATABASE_RECOVERY, useDatabaseRecovery({ recoverDatabase: recovery.recover }, status));
      return () => [vue.h(Banner, { engine: { status }, live: {} }), vue.h(Settings)];
    },
  };
  const page = mountDom(() => vue.h(Harness));
  t.after(page.unmount);
  const restore = page.button('Restore the latest backup');
  assert.equal(restore.length, 2, 'banner and Settings');
  assert.equal(page.find((el) => el.tag === 'time').props.datetime, backup.at);
  await page.click(restore[0]);
  await page.click(restore[1]);
  assert.equal(confirms.length, 1);
  assert.equal(confirms[0].defaultId, confirms[0].cancelId);
  assert.equal(invocation, undefined);
  answer({ response: 1 });
  await tick();
  assert.deepEqual(invocation.slice(0, 2), ['truediv-engine.exe', ['restore', '--db', path.join(folder, 'data', 'truediv.db')]]);
  assert.equal(invocation[2].shell ?? false, false);
  assert.equal(invocation[2].timeout, 600_000);
  assert.equal(motor.procs.length, 1);
  assert.deepEqual(await recovery.recover('new-db'), { status: 'refused' });
  assert.ok(restore.every((button) => button.disabled));
  finish(null);
  await tick();
  assert.equal(motor.procs.length, 2);
});

test('a newer database with no compatible backup offers the release and requires confirmation to start empty', async (t) => {
  setLanguage('en');
  t.after(() => setLanguage('pt-BR'));
  const View = await component('dashboard/DatabaseRecovery.vue');
  const motor = supervised();
  await motor.last().say({ type: 'db_problem', kind: 'newer', message: 'CLI fallback', backups: [] });
  motor.last().die(76);
  const status = vue.ref(motor.statuses().at(-1));
  let opened = 0;
  let confirms = 0;
  const recovery = createDatabaseRecovery({
    supervisor: motor.supervisor,
    dialog: { showMessageBox: () => (++confirms, { response: 0 }) },
    window: () => ({ isDestroyed: () => false }),
    quitting: () => false,
    launch: () => assert.fail('cancel must not launch a recovery command'),
  });
  const Harness = {
    setup() {
      vue.provide(DATABASE_RECOVERY, useDatabaseRecovery({ recoverDatabase: recovery.recover, openLatestRelease: () => ++opened }, status));
      return () => vue.h(View);
    },
  };
  const page = mountDom(() => vue.h(Harness));
  t.after(page.unmount);
  assert.equal(page.button('Restore the latest backup').length, 0);
  await page.click(page.button('Get the latest TrueDiv release')[0]);
  assert.equal(opened, 1);
  assert.equal(confirms, 0);
  await page.click(page.button('Start a new empty database')[0]);
  assert.equal(confirms, 1);
  assert.equal(motor.procs.length, 1);
});

test('packaged recovery uses the same executable and explicit user data folder as the engine', () => {
  const previous = process.resourcesPath;
  process.resourcesPath = path.resolve('synthetic program');
  try {
    const folder = path.resolve('.delegar/tmp/qa3-node-profile');
    const spec = recoveryLaunch({ isPackaged: true, getPath: () => folder }, '.', 'new-db');
    assert.deepEqual(spec, {
      command: path.join(process.resourcesPath, 'engine', 'truediv-engine.exe'),
      args: ['new-db', '--db', path.join(folder, 'data', 'truediv.db'), '--require-problem'],
      cwd: folder,
    });
  } finally {
    if (previous === undefined) delete process.resourcesPath;
    else process.resourcesPath = previous;
  }
});

test('a healthy database refusal replaces the stale recovery instructions and asks for a restart', async (t) => {
  setLanguage('en');
  t.after(() => setLanguage('pt-BR'));
  const View = await component('dashboard/DatabaseRecovery.vue');
  const problem = { kind: 'corrupt', backups: [] };
  const recovery = createDatabaseRecovery({
    supervisor: {
      recoveryProblem: () => problem,
      restart: () => assert.fail('a refusal must not restart the engine'),
    },
    launch: () => ({ command: 'truediv-engine.exe', args: [], cwd: '.' }),
    run: (_command, _args, _options, callback) =>
      callback(
        { code: 1 },
        JSON.stringify({
          type: 'db_new',
          ok: false,
          code: 'engine.recovery.healthy',
        }),
      ),
    dialog: { showMessageBox: () => ({ response: 1 }) },
    window: () => ({ isDestroyed: () => false }),
    quitting: () => false,
    log: () => {},
  });
  const page = mountDom(() =>
    vue.h({
      setup() {
        vue.provide(DATABASE_RECOVERY, useDatabaseRecovery({ recoverDatabase: recovery.recover }, vue.ref({ recovery: problem })));
        return () => vue.h(View);
      },
    }),
  );
  t.after(page.unmount);
  await page.click(page.button('Start a new empty database')[0]);
  await tick();
  assert.equal(page.button('Start a new empty database').length, 0);
  assert.equal(text(page.find((el) => el.props?.role === 'alert')), 'The database is healthy. Restart TrueDiv.');
});

for (const [label, code, expected] of [
  ['engine open', 'engine.recovery.engine_open', 'engine.recovery.engine_open'],
  ['busy database', 'engine.recovery.busy', 'engine.recovery.busy'],
  ['disk full', 'engine.recovery.disk_full', 'engine.recovery.disk_full'],
  ['no usable copy', 'engine.recovery.no_copy', 'engine.recovery.no_copy'],
  ['unknown reason', 'engine.recovery.unknown', null],
]) {
  test(`the dashboard recovery IPC handles a CLI refusal for ${label}`, async () => {
    const problem = { kind: 'corrupt', backups: [{}] };
    const recovery = createDatabaseRecovery({
      supervisor: { recoveryProblem: () => problem, restart: () => assert.fail('a refusal must not restart the engine') },
      launch: () => ({ command: 'truediv-engine.exe', args: [], cwd: '.' }),
      run: (_command, _args, _options, callback) => callback({ code: 1 }, JSON.stringify({ type: 'db_restore', ok: false, code })),
      dialog: { showMessageBox: () => ({ response: 1 }) },
      window: () => ({ isDestroyed: () => false }),
      quitting: () => false,
      log: () => {},
    });
    assert.deepEqual(await recovery.recover('restore'), { status: 'failed', reason: expected });
  });
}

// ---------- Real composable (useEngineHealth) ----------

function health(t) {
  mock.timers.enable({ apis: ['setInterval', 'Date'], now: 1_000_000 });
  const live = reactive({ alive: false, health: null });
  const calls = { recovered: 0 };
  const view = mount(() => useEngineHealth(live, { onRecovered: () => (calls.recovered += 1) }));
  t.after(() => {
    view.unmount();
    mock.timers.reset();
  });
  const feed = (...messages) => {
    for (const message of messages) {
      view.onMessage(message);
      if (message.type === 'state') Object.assign(live, message, { alive: true });
    }
  };
  return { ...view, feed, calls };
}

test('a replacement engine keeps the restarting banner until its first state', async (t) => {
  const h = supervised();
  const view = health(t);
  h.last().emit('spawn');
  await h.last().say({ type: 'state', location: 'map' });
  const seen = h.sent.length;
  view.feed(...h.sent);
  h.last().die(1);
  h.run();
  h.last().emit('spawn');
  view.feed(...h.sent.slice(seen));
  assert.match(view.problem.value?.detail ?? '', /reiniciando/i);
  await h.last().say({ type: 'state', location: 'hideout' });
  view.feed(h.sent.at(-1));
  assert.equal(view.problem.value, null);
});

test('the database lock banner survives the footer timeout and clears on the first unlocked state', (t) => {
  const view = health(t);
  view.feed({ type: 'engine_status', seq: 1, status: 'running' });
  for (let second = 0; second < 40; second++) {
    view.feed({ type: 'state', db_busy: true, db_pending: 1 });
    mock.timers.tick(1000);
    assert.equal(view.problem.value?.kind, 'db_wait');
  }
  view.feed({ type: 'state', db_busy: false, db_pending: 0 });
  assert.equal(view.problem.value, null);
});

test('composable: a queda mostra a faixa, um state atrasado não a tira e só o motor novo a tira', (t) => {
  const h = supervised();
  const view = health(t);
  giveUp(h, crashes);
  view.feed(...h.sent);
  assert.equal(view.problem.value.kind, 'stopped');
  assert.equal(view.gaveUp.value, true);
  view.feed({ type: 'state' });
  assert.equal(view.problem.value.kind, 'stopped');
  assert.equal(view.gaveUp.value, true, 'o botão não some');
  const seen = h.sent.length;
  h.supervisor.retry();
  h.last().emit('spawn');
  view.feed(...h.sent.slice(seen));
  assert.equal(view.problem.value, null);
  assert.equal(view.gaveUp.value, false);
});

test('composable: onRecovered uma vez por motor novo, nunca na primeira subida nem na repetição do mesmo aviso', (t) => {
  const h = supervised();
  const view = health(t);
  h.last().emit('spawn');
  view.feed(...h.sent, h.sent[0], { type: 'state' }, h.sent[0]);
  assert.equal(view.calls.recovered, 0);
  assert.equal(view.status.value.ready, true, 'o aviso repetido do mesmo motor não o faz parecer novo');
  let seen = h.sent.length;
  h.last().die(1);
  h.run();
  h.last().emit('spawn');
  view.feed(...h.sent.slice(seen));
  assert.equal(view.calls.recovered, 1, 'queda');
  assert.equal(view.status.value.ready, false);
  seen = h.sent.length;
  h.last().die(75);
  h.run();
  h.last().emit('spawn');
  view.feed({ type: 'state' }, ...h.sent.slice(seen));
  assert.equal(view.calls.recovered, 2, 'reinício planejado, sem "parado" no meio');
});

test('composable: motor mudo depois do último state vira "sem resposta"; um state novo desfaz', (t) => {
  const view = health(t);
  view.feed({ type: 'engine_status', seq: 1, status: 'running' });
  mock.timers.tick(STALE_MS * 4);
  assert.equal(view.problem.value, null, 'subindo, ainda sem state');
  view.feed({ type: 'state' });
  mock.timers.tick(STALE_MS - 1000);
  assert.equal(view.problem.value, null);
  mock.timers.tick(3000);
  assert.equal(view.problem.value.kind, 'stale');
  assert.equal(view.restartAvailable.value, false);
  view.feed({ type: 'engine_silent', silent: true });
  assert.equal(view.restartAvailable.value, true);
  view.feed({ type: 'engine_silent', silent: false });
  view.feed({ type: 'state' });
  assert.equal(view.problem.value, null);
  assert.equal(view.restartAvailable.value, false);
});

test('composable: a contagem até a próxima tentativa anda com o relógio; outras mensagens não mexem em nada', (t) => {
  const h = supervised();
  const view = health(t);
  crashes(h.last());
  view.feed(...h.sent);
  assert.equal(view.restartIn.value, 3);
  mock.timers.tick(2000);
  assert.equal(view.restartIn.value, 1);
  const before = view.status.value;
  view.feed({ type: 'log', message: 'x' }, { type: 'history', runs: [] });
  assert.equal(view.status.value, before);
});

// ---------- What the dashboard requests again ----------

test('All Sessions Statistics refreshes on map open and close', async (t) => {
  const live = reactive({ ...initialLive(), session_info: { id: 7 }, league: { id: 'Runes of Aldur' } });
  const calls = [];
  const view = mount(() => useSessions({ command: (cmd, data) => calls.push({ cmd, ...data }) }, live));
  t.after(view.unmount);
  const stats = { cmd: 'stats', session: 'all', league: 'Runes of Aldur' };
  view.choice.value = 'all';
  await tick();
  assert.deepEqual(calls.splice(0), [stats]);
  live.current = { started_at: '2026-12-04T23:00:00Z', seed: 13, active: true };
  await tick();
  view.onMessage({ type: 'stats', session: 'all', league: stats.league, periods: { all: { open_maps: 1 } } });
  assert.equal(view.periods.value.all.open_maps, 1);
  await tick();
  live.current = { ...live.current, active: false };
  await tick();
  assert.deepEqual(calls, [stats, stats]);
  assert.equal(view.periods.value, null);
  view.onMessage({ type: 'stats', session: 'all', league: stats.league, periods: { all: { overall: { runs: 3 } } } });
  assert.equal(view.periods.value.all.open_maps, undefined);
});

test('All Sessions Statistics retries a locked read when the database recovers', async (t) => {
  const live = reactive({ ...initialLive(), session_info: { id: 7 }, league: { id: 'Runes of Aldur' } });
  live.current = { started_at: '2026-12-04T23:00:00Z', seed: 13, active: true };
  const calls = [];
  const view = mount(() => useSessions({ command: (cmd, data) => calls.push({ cmd, ...data }) }, live));
  t.after(view.unmount);
  const scope = { session: 'all', league: 'Runes of Aldur' };
  const feed = async (message) => {
    view.onMessage(message);
    if (message.type === 'state') Object.assign(live, message);
    await tick();
  };
  view.choice.value = 'all';
  await tick();
  await feed({ type: 'stats', ...scope, periods: { all: { open_maps: 1 } } });
  calls.length = 0;
  await feed({ type: 'state', db_busy: true, current: { ...live.current, active: false } });
  assert.deepEqual(calls, [{ cmd: 'stats', ...scope }]);
  await feed({ type: 'error', cmd: 'stats', code: 'engine.command.db_busy' });
  await feed({ type: 'state', db_busy: true });
  assert.equal(calls.length, 1);
  assert.equal(view.periods.value, null);
  await feed({ type: 'state', db_busy: false });
  assert.deepEqual(calls, [{ cmd: 'stats', ...scope }, { cmd: 'stats', ...scope }]);
  await feed({ type: 'stats', ...scope, periods: { all: { overall: { runs: 3 } } } });
  await feed({ type: 'state', db_busy: false });
  assert.equal(calls.length, 2);
  assert.deepEqual(view.periods.value.all, { overall: { runs: 3 } });
});

test('período e sessão trocados com o motor parado: na volta, tudo é pedido de novo e a tela sai do "carregando"', async (t) => {
  const engineUp = { on: true };
  const reached = []; // only what reaches a live engine
  const api = { command: (cmd, extra) => engineUp.on && reached.push({ cmd, ...extra }) };
  const live = reactive(initialLive());
  const range = ref('today');
  const drops = [];
  const settings = { open: false, resets: 0 };
  mock.timers.enable({ apis: ['setInterval', 'Date'], now: 1_000_000 });
  const view = mount(() => {
    const sessions = useSessions(api, live);
    const history = useRunHistory(api, live, sessions, range, ref(false));
    const engine = useEngineHealth(live, {
      onRecovered: () =>
        askAgain({
          api,
          history,
          sessions,
          requestDrops: () => drops.push(range.value),
          settings: settings.open ? { reset: () => (settings.resets += 1) } : null,
        }),
    });
    return { sessions, history, engine };
  });
  t.after(() => {
    view.unmount();
    mock.timers.reset();
  });
  const { sessions, history, engine } = view;
  let seq = 0;
  const status = (extra) => engine.onMessage({ type: 'engine_status', seq: ++seq, ...extra });
  const state = async () => {
    const message = { type: 'state', session_info: { id: 7 }, stats: {} };
    engine.onMessage(message);
    Object.assign(live, message, { alive: true });
    await tick();
  };
  status({ status: 'running' });
  await state();
  history.onHistory({ session: 7, range: 'today', runs: [], total: 0 });
  assert.equal(history.loading.value || history.waiting.value, false);
  history.selected.value = 'mapa|1';

  status({ status: 'stopped', code: 1, restart_in: 3 });
  engineUp.on = false;
  range.value = 'week';
  sessions.choice.value = 3;
  await tick();
  history.selected.value = 'mapa|1';
  assert.equal(history.loading.value, true, 'o pedido foi para o vazio');
  reached.length = 0;

  engineUp.on = true;
  status({ status: 'running' });
  await state();
  assert.deepEqual(
    reached.filter((c) => c.cmd === 'history'),
    [{ cmd: 'history', range: 'week', session: 3 }],
  );
  assert.ok(reached.some((c) => c.cmd === 'sessions'));
  assert.ok(reached.some((c) => c.cmd === 'stats' && c.session === 3));
  assert.deepEqual(drops, ['week']);
  assert.ok(!reached.some((c) => c.cmd === 'backups'), 'Configurações fechadas: não pede o que é só delas');
  assert.equal(history.selected.value, 'mapa|1', 'o mapa escolhido continua');
  history.onHistory({ session: 3, range: 'week', runs: [], total: 0 });
  assert.equal(history.loading.value || history.waiting.value, false);

  settings.open = true;
  status({ status: 'running' }); // another engine
  for (const cmd of ['backups', 'data_usage'])
    assert.ok(
      reached.some((c) => c.cmd === cmd),
      cmd,
    );
  assert.equal(settings.resets, 1);
});
