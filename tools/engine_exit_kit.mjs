// Fake engine, supervisor, and UI for the engine_exit, engine_recovery, engine_order, and engine_window tests.
import { createRequire } from 'node:module';
import { EventEmitter } from 'node:events';
import { PassThrough } from 'node:stream';
import { ENGINE_UNKNOWN, engineMessageStep, engineProblem } from '../overlay/src/engineHealth.js';
import { problemText, sessionPromptView } from '../overlay/src/engineTexts.js';

const overlay = createRequire(new URL('../overlay/package.json', import.meta.url));
// The same Vue that the composables use: node_modules lives in overlay/.
const { createRenderer, reactive, ref } = overlay('vue');
const require = createRequire(import.meta.url);
const { DB_BUSY_EXIT, DB_PROBLEM_EXIT, MAX_FAILURES, MESSAGES, createEngineSupervisor } = require('../overlay/electron/engine-supervisor.cjs');
const { createEngineRelay } = require('../overlay/electron/engine-relay.cjs');

const DB_MESSAGE = 'O banco do TrueDiv está corrompido e não abre. Feche o TrueDiv e rode "truediv-engine.exe restore".';
const tick = () => new Promise((resolve) => setImmediate(resolve));

// What a screen shows after receiving messages, using the same functions as useEngineHealth and Dashboard.
function screen(messages, now = Date.now()) {
  let engine = ENGINE_UNKNOWN;
  let recovered = 0;
  for (const message of messages) {
    const step = engineMessageStep(engine, message, now);
    engine = step.next;
    if (step.recovered) recovered += 1;
  }
  const alive = messages.some((m) => m.type === 'state');
  const problem = engineProblem({ alive, lastStateAt: alive ? now : 0, engineStatus: engine.status, engineDetail: engine.detail }, now);
  const kind = problem?.kind ?? (alive ? 'running' : 'connecting');
  return { engine, recovered, problem, text: problem ? problemText(problem, engine) : null, kind, prompt: sessionPromptView(engine) };
}

function fakeProcess() {
  const proc = new EventEmitter();
  proc.stdout = new PassThrough();
  proc.exitCode = null;
  proc.written = [];
  proc.stdin = Object.assign(new EventEmitter(), { writable: true, write: (line) => proc.written.push(JSON.parse(line)) });
  proc.kill = () => {};
  proc.say = async (message) => {
    proc.stdout.write(`${JSON.stringify(message)}\n`);
    await tick();
  };
  proc.die = (code) => {
    proc.exitCode = code;
    proc.emit('exit', code);
  };
  return proc;
}

// Supervisor with a manual clock; `sent` is what the windows receive (supervisor messages and engine lines).
function supervised({ launch = () => ({ command: 'motor', args: [], cwd: '.' }), spawn = null } = {}) {
  const clock = { now: 0, fn: null, delay: 0 };
  const sent = [];
  const procs = [];
  const logs = [];
  const supervisor = createEngineSupervisor({
    launch: () => launch(procs.length),
    spawn: spawn ?? (() => procs[procs.push(fakeProcess()) - 1]),
    send: (message) => sent.push(message),
    log: (line) => logs.push(line),
    onLine: (line) => sent.push(JSON.parse(line)),
    timers: { setTimeout: (fn, delay) => Object.assign(clock, { fn, delay }), clearTimeout: () => (clock.fn = null) },
    now: () => clock.now,
  });
  const run = () => {
    const { fn } = clock;
    clock.now += clock.delay;
    clock.fn = null;
    fn();
  };
  const last = () => procs.at(-1);
  const statuses = () => sent.filter((m) => m.type === 'engine_status');
  supervisor.start();
  return { supervisor, sent, procs, logs, last, run, clock, statuses };
}

function giveUp(h, fail) {
  for (let i = 1; i <= MAX_FAILURES; i += 1) {
    fail(h.last());
    if (i < MAX_FAILURES) h.run();
  }
}
const neverStarts = (proc) => proc.emit('error', Object.assign(new Error('spawn EACCES'), { code: 'EACCES' }));
const crashes = (proc) => {
  proc.emit('spawn');
  proc.die(1);
};

// Mounts a component without a display so onMounted and onBeforeUnmount run.
function mount(setup) {
  const node = () => ({});
  const nothing = () => {};
  const ops = { insert: nothing, remove: nothing, createElement: node, createText: node, createComment: node, setText: nothing, setElementText: nothing };
  const renderer = createRenderer({ ...ops, parentNode: () => null, nextSibling: () => null, patchProp: nothing });
  let result;
  const app = renderer.createApp({ setup: () => ((result = setup()), () => null) });
  app.mount({});
  return { ...result, unmount: () => app.unmount() };
}

export {
  DB_MESSAGE,
  tick,
  screen,
  fakeProcess,
  supervised,
  giveUp,
  neverStarts,
  crashes,
  mount,
  reactive,
  ref,
  DB_BUSY_EXIT,
  DB_PROBLEM_EXIT,
  MAX_FAILURES,
  MESSAGES,
  createEngineSupervisor,
  createEngineRelay,
  require,
};
