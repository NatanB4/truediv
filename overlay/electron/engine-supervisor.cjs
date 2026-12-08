const { t } = require('./i18n.cjs');
// Starts and supervises the engine: restarts with increasing delays and a cap for an engine that cannot start
// (exe missing or blocked by antivirus) or crashes right after starting. No Electron here:
// `spawn`, `launch`, and the clocks are injected for testing.
const readline = require('node:readline');

// Engine exit code after restoring the database (truediv/engine_backups.py: RESTART_EXIT).
const RESTART_AFTER_RESTORE = 75;
// Database that cannot open, is corrupt, or comes from a newer app (truediv/db_recovery.py: DB_PROBLEM_EXIT): restarting
// will not help. The UI keeps the engine's `db_problem` message (what to do) until the player reopens the app.
const DB_PROBLEM_EXIT = 76;
// Database in use by another program or inaccessible (truediv/db_busy.py: DB_BUSY_EXIT): currently unavailable, never an engine
// crash. Wait and retry until it opens, without giving up. The engine starts at most once every BASE_DELAY_MS.
const DB_BUSY_EXIT = 77;
// OpenCV needs Windows media DLLs (tools/packaging/engine_entry.py).
const MEDIA_FEATURE_PACK_EXIT = 78;
const MAX_BUSY_DELAY_MS = 15000;
const BASE_DELAY_MS = 3000;
const MAX_DELAY_MS = 60000;
// An earlier exit counts as a consecutive failure; an engine that runs longer resets the count.
const STABLE_MS = 30000;
const MAX_FAILURES = 5;

const MESSAGES = {
  // Still retrying: suggest reinstalling and checking antivirus only after giving up ('start').
  get starting() {
    return t('electron.engineSupervisor.couldStartEngineTrying');
  },
  get start() {
    return t('electron.engineSupervisor.couldStartEngineReinstallTruedivCheck');
  },
  get crash() {
    return t('electron.engineSupervisor.engineStoppedSeveralTimesRowClose');
  },
  get restarting() {
    return t('electron.engineSupervisor.engineStoppedRestarting');
  },
  get busy() {
    return t('electron.engineSupervisor.truedivDatabaseCurrentlyUnavailableUseAnother');
  },
  get restored() {
    return t('electron.engineSupervisor.databaseRestoredRestartingEngine');
  },
  get database() {
    return t('electron.engineSupervisor.truedivDatabaseWonTOpenClose');
  },
  get media() {
    return t('electron.engineSupervisor.mediaFeaturePack');
  },
};

function retryDelay(failures) {
  return Math.min(MAX_DELAY_MS, BASE_DELAY_MS * 2 ** Math.max(0, failures - 1));
}

function parse(text) {
  try {
    return JSON.parse(text);
  } catch {
    return null; // outside the protocol
  }
}

function createEngineSupervisor({ launch, spawn, send, log, onLine, onStart = () => {}, onEnd = () => {}, timers = globalThis, now = Date.now }) {
  let child = null;
  let latest = null; // last process created, alive or not
  let failures = 0;
  let waits = 0; // consecutive waits for the database in use
  let waiting = false; // the UI says the database is in use: only a `state` from the engine proves it opened
  let quitting = false;
  let timer = null;
  let dbProblem = null; // message from the engine's last `db_problem`
  let recoveryStopped = false;
  let seq = 0; // engine_status order: the UI ignores any older than the one it already has

  // `reason` (stopped): 'start' failed to start, 'crash' crashed, 'database' cannot open, 'busy' in use. The dashboard uses it to build the message.
  const status = (payload) => send({ type: 'engine_status', seq: ++seq, at: new Date(now()).toISOString(), ...payload });

  function databaseStopped() {
    const { code, params, message = MESSAGES.database } = dbProblem ?? {};
    const engineMessage = typeof code === 'string' ? { code, params, message } : null;
    // engine_status uses code for the process's numeric exit code.
    const recovery = dbProblem && { kind: dbProblem.kind, backups: dbProblem.backups ?? [] };
    status({ status: 'stopped', code: DB_PROBLEM_EXIT, restart_in: null, reason: 'database', message, recovery, ...(engineMessage && { engineMessage }) });
    send({ type: 'log', ...(engineMessage ?? { message }) });
  }

  function databaseBusy(stable) {
    waits = stable ? 1 : waits + 1;
    if (stable) failures = 0;
    const delay = Math.min(MAX_BUSY_DELAY_MS, retryDelay(waits));
    status({ status: 'stopped', code: DB_BUSY_EXIT, restart_in: Math.round(delay / 1000), reason: 'busy', message: MESSAGES.busy });
    if (!waiting) {
      log(`banco em uso ou sem acesso (código ${DB_BUSY_EXIT}); tentando até abrir`);
      send({ type: 'log', message: MESSAGES.busy });
    }
    waiting = true;
    schedule(delay);
  }

  function schedule(delay) {
    timers.clearTimeout(timer);
    timer = timers.setTimeout(() => {
      timer = null;
      start();
    }, delay);
  }

  // End of an attempt: `started` indicates whether the process started; `code` comes from 'exit'.
  function ended({ started, code, error, startedAt, planned }) {
    child = null;
    onEnd();
    if (quitting) return;
    if (planned || code === RESTART_AFTER_RESTORE) {
      failures = 0;
      if (code === RESTART_AFTER_RESTORE) send({ type: 'log', message: MESSAGES.restored });
      schedule(300);
      return;
    }
    if (code === DB_PROBLEM_EXIT) {
      recoveryStopped = true;
      waiting = false;
      log(`banco não abre (código ${code}); sem reinício até reabrir o app`);
      databaseStopped();
      return;
    }
    if (code === MEDIA_FEATURE_PACK_EXIT) {
      waiting = false;
      log(`motor sem as DLLs de mídia do Windows (código ${code})`);
      status({ status: 'stopped', code, restart_in: null, reason: 'media', message: MESSAGES.media });
      return;
    }
    const stable = started && now() - startedAt >= STABLE_MS;
    if (code === DB_BUSY_EXIT) {
      databaseBusy(stable);
      return;
    }
    waits = 0;
    waiting = false;
    if (!started) log(`não foi possível iniciar o motor: ${error?.code || error?.message || 'erro desconhecido'}`);
    else log(`saiu com código ${code}`); // the code is logged and stays off the UI
    failures = stable ? 1 : failures + 1;
    const reason = started ? 'crash' : 'start';
    const message = MESSAGES[reason];
    if (failures >= MAX_FAILURES) {
      log(`desisti depois de ${failures} falhas seguidas`);
      // L16: without restart_in, the UI keeps the message until the player reopens the app.
      status({ status: 'stopped', code: code ?? null, restart_in: null, reason, message });
      send({ type: 'log', message });
      return;
    }
    const delay = retryDelay(failures);
    const shown = started ? MESSAGES.restarting : MESSAGES.starting;
    status({ status: 'stopped', code: code ?? null, restart_in: Math.round(delay / 1000), reason, message: shown });
    send({ type: 'log', message: shown });
    schedule(delay);
  }

  function start() {
    if (quitting || child) return;
    dbProblem = null;
    recoveryStopped = false;
    latest = null; // from here on, a late line from the previous engine does not represent this attempt
    let proc;
    try {
      // `launch` fails without the data folder; `spawn` immediately throws errors Node does not send through 'error' (on
      // Windows, the UNKNOWN error for an exe blocked by antivirus).
      const spec = launch();
      proc = spawn(spec.command, spec.args, { cwd: spec.cwd, windowsHide: true, env: spec.env });
    } catch (error) {
      ended({ started: false, error });
      return;
    }
    child = proc;
    latest = proc;
    let started = false;
    let done = false;
    let planned = false;
    let startedAt = 0;
    let exitCode = null;
    const finish = (info) => {
      if (done) return;
      done = true;
      exitCode = info.code;
      ended({ started, startedAt, planned, ...info });
    };
    // 'exit' can arrive before the last stdout lines. After it, state and wait messages are no longer valid.
    // A late `db_problem` still replaces the default message with the engine's message.
    const line = (text) => {
      const message = done || waiting || text.includes('"db_problem"') ? parse(text) : null;
      if (waiting && !done && message?.type === 'state') {
        waiting = false;
        status({ status: 'running' });
      }
      if (message?.type === 'db_problem' && (typeof message.code === 'string' || typeof message.message === 'string') && proc === latest) {
        dbProblem = message;
        if (done && exitCode === DB_PROBLEM_EXIT && !quitting) databaseStopped();
      }
      if (!done || (message?.type !== 'state' && message?.type !== 'db_wait')) onLine(text);
    };
    proc.restartPlanned = () => (planned = true);
    proc.leaving = () => planned; // already told to stop: accepts no more commands
    // 'spawn' only comes once the process actually exists: until then the UI does not say "running".
    proc.on('spawn', () => {
      started = true;
      startedAt = now();
      if (!waiting) status({ status: 'running' });
      onStart();
    });
    // Missing or blocked exe (ENOENT, EACCES): Node sends 'error' and 'close', never 'exit'. After 'spawn', an 'error'
    // means something else (a kill denied by Windows): the process is still alive, and 'exit' or 'close' signals its end.
    proc.on('error', (error) => {
      if (!started) return finish({ error });
      planned = false; // the kill did not take effect: a future exit of this engine is its own, unrelated to switching Client.txt
      log(`erro no processo do motor: ${error?.code || error?.message}`);
    });
    proc.on('exit', (code) => finish({ code }));
    proc.on('close', (code) => finish({ code }));
    // Command written to an engine that just died (EPIPE): without this it would crash the app.
    proc.stdin?.on('error', (error) => log(`comando não entregue ao motor: ${error?.code || error?.message}`));
    if (proc.stdout) readline.createInterface({ input: proc.stdout }).on('line', line);
    if (proc.stderr) readline.createInterface({ input: proc.stderr }).on('line', (line) => log(line));
  }

  return {
    start,
    current: () => child,
    recoveryProblem: () => (recoveryStopped && !child && !quitting ? dbProblem : null),
    // The engine that accepts commands now, or null: if stopped, exiting, or with the pipe closed, the command would be lost.
    accepting: () => (child && !child.leaving() && child.stdin?.writable ? child : null),
    // Switching Client.txt: stop this engine and start another immediately, without counting a failure. Returns false if Windows denied
    // termination (the kill 'error' arrives immediately): the old engine stays up and reads the old file.
    restart() {
      if (quitting) return false;
      if (!child) {
        failures = 0; // player request after giving up: a fresh round of attempts
        timers.clearTimeout(timer);
        start();
        return true;
      }
      const target = child;
      if (target.leaving()) return true;
      target.restartPlanned();
      target.kill();
      return target.leaving();
    },
    // Dashboard "Try again" after giving up: does nothing with a live engine (never takes down a
    // running engine); without one, starts a fresh round of attempts.
    retry() {
      if (quitting || child) return false;
      this.restart();
      return true;
    },
    quit() {
      quitting = true;
      timers.clearTimeout(timer);
    },
  };
}

module.exports = { DB_BUSY_EXIT, DB_PROBLEM_EXIT, MAX_FAILURES, MESSAGES, STABLE_MS, createEngineSupervisor, retryDelay };
