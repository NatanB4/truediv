const { t } = require('./i18n.cjs');
// Live but silent engine: the process exists but stops sending messages (stuck loop, unresponsive disk). The engine sends one `state` per
// second. This module never kills it: the window receives `engine_silent` and "Try again" becomes actionable.
// No Electron here: the clock is injected for testing.
const TICK_MS = 1000;
// Before the first `state`, startup can take a while in silence (first launch copies the seed data, and the readers load).
const STARTING_MS = 120_000;
const SILENT_MS = 20_000;

const stoppedResponding = () => t('electron.engineWatchdog.engineOpenButStoppedRespondingFigures');

function createEngineWatchdog({ send, log = () => {}, timers = globalThis, now = Date.now }) {
  let timer = null;
  let last = 0;
  let quiet = 0; // time spent silent while the PC was awake
  let ready = false; // already sent a `state`
  let waiting = false; // the engine itself announced a wait (database open in another program, full disk)
  let dbWait = null;
  let silent = false;

  const status = () => ({ type: 'engine_silent', silent, at: new Date(now()).toISOString() });

  function tell(next) {
    silent = next;
    send(status());
  }

  function tick() {
    // PC suspended: resuming jumps the clock, which does not count as engine silence.
    quiet += Math.min(Math.max(0, now() - last), 2 * TICK_MS);
    last = now();
    if (silent || waiting || quiet < (ready ? SILENT_MS : STARTING_MS)) return;
    log(`o motor está vivo e sem resposta há ${Math.round(quiet / 1000)} s`);
    tell(true);
    send({ type: 'error', message: stoppedResponding() });
  }

  function stop() {
    timers.clearInterval(timer);
    timer = null;
    dbWait = null;
    if (silent) tell(false);
  }

  return {
    start() {
      stop();
      [last, quiet, ready, waiting] = [now(), 0, false, false];
      timer = timers.setInterval(tick, TICK_MS);
      timer?.unref?.();
    },
    // An engine line (`type`: the message type, if it parsed). After a `db_wait` the engine goes quiet until it can open the database.
    heard(type, message) {
      quiet = 0;
      ready = ready || type === 'state';
      waiting = type === 'db_wait' || (waiting && type === 'log');
      if (type === 'db_wait') dbWait = message;
      if (type === 'state') dbWait = null;
      if (!silent) return;
      log('o motor voltou a responder');
      tell(false);
    },
    stop,
    silent: () => silent,
    // The running engine has already sent a `state` (before that, there is no map in progress).
    ready: () => timer !== null && ready,
    // Window opened later: what it missed.
    replay(sender) {
      if (sender.isDestroyed?.()) return;
      if (dbWait) sender.send('engine', dbWait);
      if (silent) sender.send('engine', status());
    },
  };
}

module.exports = {
  get MESSAGE() {
    return stoppedResponding();
  },
  STARTING_MS,
  SILENT_MS,
  TICK_MS,
  createEngineWatchdog,
};
