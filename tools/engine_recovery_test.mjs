// Engine recovery: the real useEngineHealth mounted without a display and what the dashboard requests again.
// Run: node --test tools/engine_recovery_test.mjs
import assert from 'node:assert/strict';
import { mock, test } from 'node:test';
import { askAgain } from '../overlay/src/dashboard/engineRecovered.js';
import { initialLive } from '../overlay/src/dashboard/liveState.js';
import { useSessions } from '../overlay/src/dashboard/sessions.js';
import { useRunHistory } from '../overlay/src/dashboard/useRunHistory.js';
import { STALE_MS } from '../overlay/src/engineHealth.js';
import { useEngineHealth } from '../overlay/src/useEngineHealth.js';
import { tick, supervised, giveUp, crashes, mount, reactive, ref } from './engine_exit_kit.mjs';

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
      if (message.type === 'state') live.alive = true;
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
  view.feed({ type: 'state' });
  assert.equal(view.problem.value, null);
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
