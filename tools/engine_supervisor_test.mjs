// Engine supervisor tests: overlay/electron/engine-supervisor.cjs (engine failing to start or crashing immediately,
// database restore, and switching Client.txt). Run: node --test tools/engine_supervisor_test.mjs
import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import { PassThrough } from "node:stream";
import { spawn as realSpawn } from "node:child_process";
import { createRequire } from "node:module";
import { test } from "node:test";

const require = createRequire(import.meta.url);
const { DB_PROBLEM_EXIT, MAX_FAILURES, MESSAGES, createEngineSupervisor } = require("../overlay/electron/engine-supervisor.cjs");

// Manual clock and timers: `run()` fires the pending timer.
function fakeTimers() {
  const clock = { now: 0, pending: null };
  return {
    clock,
    timers: {
      setTimeout: (fn, delay) => (clock.pending = { fn, delay }),
      clearTimeout: () => (clock.pending = null),
    },
    run() {
      const { fn, delay } = clock.pending;
      clock.pending = null;
      clock.now += delay;
      fn();
    },
  };
}

function fakeProcess() {
  const proc = new EventEmitter();
  proc.kill = () => {
    proc.emit("exit", null);
    proc.emit("close", null);
  };
  return proc;
}

function harness({ launch } = {}) {
  const { clock, timers, run } = fakeTimers();
  const sent = [];
  const logs = [];
  const procs = [];
  const supervisor = createEngineSupervisor({
    launch: launch || (() => ({ command: "truediv-engine.exe", args: ["engine"], cwd: "C:/dados" })),
    spawn: () => {
      const proc = fakeProcess();
      procs.push(proc);
      return proc;
    },
    send: (message) => sent.push(message),
    log: (line) => logs.push(line),
    onLine: () => {},
    timers,
    now: () => clock.now,
  });
  const statuses = () => sent.filter((m) => m.type === "engine_status");
  return { clock, run, sent, logs, procs, supervisor, statuses, last: () => procs.at(-1) };
}

function failToSpawn(proc, code = "ENOENT") {
  // What Node does with a missing or blocked exe: 'error' and 'close' without 'spawn' or 'exit'.
  proc.emit("error", Object.assign(new Error(`spawn ${code}`), { code }));
  proc.emit("close", -4058);
}

test("exe ausente: nunca diz 'rodando', mostra a mensagem e tenta de novo com espera crescente até desistir", () => {
  const h = harness();
  h.supervisor.start();
  const delays = [];
  for (let attempt = 1; attempt <= MAX_FAILURES; attempt += 1) {
    failToSpawn(h.last());
    assert.equal(h.supervisor.current(), null);
    const status = h.statuses().at(-1);
    assert.equal(status.status, "stopped");
    assert.equal(status.message, attempt < MAX_FAILURES ? MESSAGES.starting : MESSAGES.start);
    if (attempt < MAX_FAILURES) {
      delays.push(h.clock.pending.delay);
      assert.equal(status.restart_in, h.clock.pending.delay / 1000);
      h.run();
    }
  }
  assert.deepEqual(delays, [3000, 6000, 12000, 24000]);
  assert.equal(h.statuses().at(-1).restart_in, null, "desistiu: a tela mantém a mensagem");
  assert.equal(h.clock.pending, null, "sem nova tentativa");
  assert.equal(h.procs.length, MAX_FAILURES);
  assert.ok(!h.statuses().some((m) => m.status === "running"));
  assert.ok(h.logs.some((line) => line.includes("ENOENT")));
  assert.ok(h.sent.some((m) => m.type === "log" && m.message === MESSAGES.start));
});

test("'error' e 'close' do mesmo processo contam uma falha só", () => {
  const h = harness();
  h.supervisor.start();
  failToSpawn(h.last(), "EACCES");
  assert.equal(h.statuses().length, 1);
  assert.equal(h.clock.pending.delay, 3000);
});

test("pasta de dados que não pode ser criada (mkdirSync do engineLaunch) vira a mesma mensagem, sem derrubar o app", () => {
  const h = harness({
    launch: () => {
      throw Object.assign(new Error("EPERM: operation not permitted, mkdir"), { code: "EPERM" });
    },
  });
  h.supervisor.start();
  assert.equal(h.procs.length, 0);
  assert.equal(h.statuses().at(-1).message, MESSAGES.starting);
  assert.ok(h.logs.some((line) => line.includes("EPERM")));
});

test("motor que sobe e cai na hora: 'Reiniciando…' com espera crescente e para depois de N quedas", () => {
  const h = harness();
  h.supervisor.start();
  for (let attempt = 1; attempt <= MAX_FAILURES; attempt += 1) {
    h.last().emit("spawn");
    assert.equal(h.statuses().at(-1).status, "running");
    h.clock.now += 1000;
    h.last().emit("exit", 1);
    h.last().emit("close", 1);
    if (attempt < MAX_FAILURES) {
      assert.equal(h.statuses().at(-1).message, MESSAGES.restarting);
      h.run();
    }
  }
  const status = h.statuses().at(-1);
  assert.equal(status.status, "stopped");
  assert.equal(status.restart_in, null);
  assert.equal(status.message, MESSAGES.crash);
  assert.equal(h.clock.pending, null);
  assert.ok(h.logs.includes("saiu com código 1"));
});

test("queda depois de um bom tempo rodando zera a contagem: volta a esperar 3 s", () => {
  const h = harness();
  h.supervisor.start();
  for (let attempt = 0; attempt < 3; attempt += 1) {
    h.last().emit("spawn");
    h.last().emit("exit", 1);
    h.run();
  }
  h.last().emit("spawn");
  h.clock.now += 120000;
  h.last().emit("exit", 1);
  assert.equal(h.clock.pending.delay, 3000);
});

test("código 75 (banco restaurado) reinicia logo, sem contar falha nem mostrar 'Motor parado'", () => {
  const h = harness();
  h.supervisor.start();
  h.last().emit("spawn");
  h.last().emit("exit", 75);
  assert.equal(h.clock.pending.delay, 300);
  assert.ok(h.sent.some((m) => m.type === "log" && m.message === MESSAGES.restored));
  assert.ok(!h.statuses().some((m) => m.status === "stopped"));
});

test("troca de Client.txt: o restart encerra o motor e sobe outro logo, sem contar falha", () => {
  const h = harness();
  h.supervisor.start();
  h.last().emit("spawn");
  h.supervisor.restart();
  assert.equal(h.clock.pending.delay, 300);
  h.run();
  assert.equal(h.procs.length, 2);
});

test("Tentar de novo: retry com o motor vivo não faz nada; depois de desistir, sobe outro e zera as falhas", () => {
  const h = harness();
  h.supervisor.start();
  h.last().emit("spawn");
  assert.equal(h.supervisor.retry(), false);
  assert.equal(h.procs.length, 1, "motor vivo: nada é derrubado");
  assert.equal(h.clock.pending, null);
  const g = harness();
  g.supervisor.start();
  for (let attempt = 1; attempt <= MAX_FAILURES; attempt += 1) {
    failToSpawn(g.last());
    if (attempt < MAX_FAILURES) g.run();
  }
  assert.equal(g.supervisor.current(), null);
  assert.equal(g.supervisor.retry(), true);
  assert.equal(g.procs.length, MAX_FAILURES + 1, "restart sem motor sobe outro na hora");
  failToSpawn(g.last());
  assert.equal(g.statuses().at(-1).restart_in, 3, "falhas zeradas: volta à primeira espera");
});

test("ao fechar o app, a saída do motor não agenda reinício", () => {
  const h = harness();
  h.supervisor.start();
  h.last().emit("spawn");
  h.supervisor.quit();
  h.last().emit("exit", 0);
  assert.equal(h.clock.pending, null);
  assert.equal(h.statuses().length, 1);
});

test("spawn real de um exe que não existe: o supervisor recebe a falha e não fica em 'rodando'", async () => {
  const sent = [];
  const logs = [];
  let pending = null;
  await new Promise((resolve) => {
    const supervisor = createEngineSupervisor({
      launch: () => ({ command: "C:/truediv-nao-existe/truediv-engine.exe", args: ["engine"], cwd: process.cwd() }),
      spawn: realSpawn,
      send: (message) => {
        sent.push(message);
        if (message.type === "engine_status") resolve();
      },
      log: (line) => logs.push(line),
      onLine: () => {},
      timers: { setTimeout: (fn, delay) => (pending = delay), clearTimeout: () => {} },
    });
    supervisor.start();
  });
  const status = sent.find((m) => m.type === "engine_status");
  assert.equal(status.status, "stopped");
  assert.equal(status.message, MESSAGES.starting);
  assert.equal(pending, 3000);
  assert.ok(logs.some((line) => line.includes("ENOENT")));
});

function dbProblemHarness() {
  const sent = [];
  const logs = [];
  const lines = [];
  let pending = null;
  let proc = null;
  const supervisor = createEngineSupervisor({
    launch: () => ({ command: "truediv-engine.exe", args: ["engine"], cwd: "C:/dados" }),
    spawn: () => {
      proc = new EventEmitter();
      proc.stdout = new PassThrough();
      return proc;
    },
    send: (message) => sent.push(message),
    log: (line) => logs.push(line),
    onLine: (line) => lines.push(line),
    timers: { setTimeout: (fn, delay) => (pending = delay), clearTimeout: () => (pending = null) },
  });
  supervisor.start();
  return { sent, logs, lines, supervisor, proc: () => proc, pending: () => pending };
}

const tick = () => new Promise((resolve) => setImmediate(resolve));

test("banco que não abre (código 76): não reinicia e a faixa mantém a mensagem do motor", async () => {
  const h = dbProblemHarness();
  h.proc().emit("spawn");
  const problem = { type: "db_problem", kind: "corrupt", message: "O banco do TrueDiv está corrompido e não abre. Rode restore." };
  h.proc().stdout.write(`${JSON.stringify(problem)}\n`);
  await tick();
  h.proc().emit("exit", DB_PROBLEM_EXIT);
  h.proc().emit("close", DB_PROBLEM_EXIT);
  const status = h.sent.filter((m) => m.type === "engine_status").at(-1);
  assert.equal(status.status, "stopped");
  assert.equal(status.restart_in, null);
  assert.equal(status.message, problem.message);
  assert.equal(h.pending(), null, "sem reinício");
  assert.equal(h.lines.length, 1, "a linha também segue para as janelas");
  assert.equal(h.supervisor.current(), null);
});

test("código 76 sem a linha db_problem: mensagem padrão do banco", () => {
  const h = dbProblemHarness();
  h.proc().emit("spawn");
  h.proc().emit("exit", DB_PROBLEM_EXIT);
  const status = h.sent.filter((m) => m.type === "engine_status").at(-1);
  assert.equal(status.message, MESSAGES.database);
  assert.equal(h.pending(), null);
});

test("código 76 mantém o código e os parâmetros da mensagem do banco", async () => {
  const h = dbProblemHarness();
  h.proc().emit("spawn");
  const engineMessage = { code: "engine.recovery.newer_without_copy", params: { new_command: "truediv-engine.exe new" }, message: "Mensagem de reserva." };
  h.proc().stdout.write(`${JSON.stringify({ type: "db_problem", ...engineMessage })}\n`);
  await tick();
  h.proc().emit("exit", DB_PROBLEM_EXIT);
  const status = h.sent.findLast((event) => event.type === "engine_status");
  assert.equal(status.code, DB_PROBLEM_EXIT);
  assert.deepEqual(status.engineMessage, engineMessage);
  assert.deepEqual(h.sent.findLast((event) => event.type === "log"), { type: "log", ...engineMessage });
});


test("Windows media dependency exit stops retries and sends the installation instructions", () => {
  const h = harness();
  h.supervisor.start();
  h.last().emit("spawn");
  h.last().emit("exit", 78);
  assert.equal(h.clock.pending, null);
  const status = h.statuses().at(-1);
  assert.equal(status.status, "stopped");
  assert.equal(status.reason, "media");
  assert.equal(status.restart_in, null);
  assert.equal(status.message, MESSAGES.media);
  assert.match(status.message, /Media Feature Pack/);
});
