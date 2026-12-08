// Live but silent engine: overlay/electron/engine-watchdog.cjs, with a manual clock. Imported by engine_window_test.mjs (does not run
// on its own).
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { test } from 'node:test';

const { FIRST_COPY_MS, SILENT_MS, STARTING_MS, MESSAGE: SILENT_MESSAGE, createEngineWatchdog } = createRequire(import.meta.url)('../overlay/electron/engine-watchdog.cjs');

const fakeWindow = () => {
  const received = [];
  return { received, webContents: { send: (_channel, message) => received.push(message) } };
};

function watched() {
  const clock = { now: 0, fn: null };
  const [sent, logs] = [[], []];
  const watchdog = createEngineWatchdog({
    send: (message) => sent.push(message),
    log: (line) => logs.push(line),
    timers: { setInterval: (fn) => (clock.fn = fn), clearInterval: () => (clock.fn = null) },
    now: () => clock.now,
  });
  const pass = (ms) => {
    for (let left = ms; left > 0; left -= 1000) {
      clock.now += 1000;
      clock.fn?.();
    }
  };
  return { watchdog, sent, logs, pass, clock };
}

test('motor mudo: avisa uma vez, com a mensagem; a primeira linha desfaz', () => {
  const h = watched();
  h.watchdog.start();
  h.watchdog.heard('state');
  h.pass(SILENT_MS - 1000);
  assert.deepEqual(h.sent, []);
  h.pass(60_000);
  assert.deepEqual(
    h.sent.map((m) => [m.type, m.silent ?? m.message]),
    [
      ['engine_silent', true],
      ['error', SILENT_MESSAGE],
    ],
  );
  assert.equal(h.watchdog.silent(), true);
  h.watchdog.heard();
  assert.deepEqual(h.sent.at(-1).silent, false);
  assert.equal(h.watchdog.silent(), false);
});

test('motor mudo: a primeira abertura, que copia a semente calada, tem o prazo maior', () => {
  const h = watched();
  h.watchdog.start();
  h.pass(STARTING_MS - 1000);
  assert.deepEqual(h.sent, []);
  h.pass(1000);
  assert.equal(h.sent[0].type, 'engine_silent');
});

test('motor mudo: só o primeiro state encurta o prazo; linha de log na partida não', () => {
  const h = watched();
  h.watchdog.start();
  h.watchdog.heard('log'); // "Preparando os dados…", and the readers are still loading
  h.pass(STARTING_MS - 1000);
  assert.deepEqual(h.sent, []);
  h.pass(1000);
  assert.equal(h.sent[0].type, 'engine_silent');
});

test('motor que avisou que espera (banco em uso, disco cheio) não está mudo, até voltar a falar', () => {
  const h = watched();
  h.watchdog.start();
  h.watchdog.heard('db_wait');
  h.watchdog.heard('log'); // the same message on the log line
  h.pass(3600_000);
  assert.deepEqual(h.sent, [], 'mandar fechar e abrir contradiria o que o motor acabou de dizer');
  h.watchdog.heard('state');
  h.pass(SILENT_MS);
  assert.equal(h.sent[0].type, 'engine_silent');
});

test('motor mudo: PC suspenso não conta como silêncio', () => {
  const h = watched();
  h.watchdog.start();
  h.watchdog.heard('state');
  h.clock.now += 8 * 3600_000; // the PC went to sleep with the app open
  h.clock.fn();
  h.pass(SILENT_MS - 4000);
  assert.deepEqual(h.sent, []);
});

test('motor mudo: quem saiu não está mudo, e a janela aberta depois recebe o aviso que perdeu', () => {
  const h = watched();
  h.watchdog.start();
  h.watchdog.heard('state');
  h.pass(SILENT_MS);
  const late = fakeWindow();
  h.watchdog.replay(late.webContents);
  assert.equal(late.received[0].silent, true);
  h.watchdog.stop();
  assert.equal(h.sent.at(-1).silent, false);
  h.pass(60_000);
  assert.equal(h.sent.length, 3, 'parado, o relógio não anda');
  h.watchdog.replay(late.webContents);
  assert.equal(late.received.length, 1);
});

test('motor falando a cada segundo por 10 minutos nunca vira mudo (cada linha zera a conta)', () => {
  const h = watched();
  h.watchdog.start();
  for (let i = 0; i < 600; i += 1) {
    h.watchdog.heard('state');
    h.pass(1000);
  }
  assert.deepEqual(h.sent, []);
});

test('outro motor: a conta, o "já falou" e o "espera" do anterior não passam para ele', () => {
  const ready = watched();
  ready.watchdog.start();
  ready.watchdog.heard('state');
  ready.watchdog.start();
  ready.pass(SILENT_MS * 2);
  assert.deepEqual(ready.sent, [], 'o novo ainda está subindo: vale o prazo maior');
  const waiting = watched();
  waiting.watchdog.start();
  waiting.watchdog.heard('db_wait');
  waiting.watchdog.start();
  waiting.pass(STARTING_MS);
  assert.equal(waiting.sent[0]?.type, 'engine_silent', 'quem esperava o banco era o anterior');
});

test('subir outro motor troca o relógio (nunca dois) e desfaz o aviso do anterior', () => {
  const running = new Set();
  const sent = [];
  let next = 0;
  const watchdog = createEngineWatchdog({
    send: (message) => sent.push(message),
    timers: { setInterval: (fn) => (running.add((next += 1)), (fns[next] = fn), next), clearInterval: (id) => running.delete(id) },
    now: () => clock,
  });
  const fns = {};
  let clock = 0;
  watchdog.start();
  watchdog.start();
  assert.equal(running.size, 1);
  for (let i = 0; i < STARTING_MS / 1000; i += 1) {
    clock += 1000;
    fns[next]();
  }
  assert.equal(watchdog.silent(), true);
  watchdog.start();
  assert.equal(watchdog.silent(), false);
  assert.equal(sent.at(-1).silent, false);
  watchdog.stop();
  assert.equal(running.size, 0);
});

test('relógio do Windows que volta para trás não desconta silêncio', () => {
  const h = watched();
  h.watchdog.start();
  h.watchdog.heard('state');
  h.pass(SILENT_MS - 2000);
  h.clock.now -= 3600_000;
  h.clock.fn();
  h.pass(2000);
  assert.equal(h.sent[0]?.type, 'engine_silent');
});


test('the first-run watchdog counts 300 seconds from the copy start', () => {
  const h = watched();
  h.watchdog.start();
  h.pass(STARTING_MS - 1000);
  h.watchdog.heard('preparing', { first: true, done: false });
  h.pass(FIRST_COPY_MS - 2000);
  h.watchdog.heard('log');
  h.pass(1000);
  assert.equal(h.watchdog.silent(), false);
  h.pass(1000);
  assert.equal(h.watchdog.silent(), true);
});

test('the normal startup and steady watchdog limits still apply after a copy and on later starts', () => {
  const h = watched();
  h.watchdog.start();
  h.watchdog.heard('preparing', { first: true, done: false });
  h.pass(FIRST_COPY_MS - 1000);
  h.watchdog.heard('preparing', { done: true });
  h.pass(STARTING_MS - 1000);
  assert.equal(h.watchdog.silent(), false);
  h.pass(1000);
  assert.equal(h.watchdog.silent(), true);
  h.watchdog.heard('state');
  h.pass(SILENT_MS);
  assert.equal(h.watchdog.silent(), true);

  h.watchdog.start();
  h.watchdog.heard('preparing', { first: false, done: false });
  h.pass(STARTING_MS);
  assert.equal(h.watchdog.silent(), true);
});
