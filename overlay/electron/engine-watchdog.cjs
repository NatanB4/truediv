const { t } = require('./i18n.cjs');
// Motor vivo e mudo: o processo existe e não fala mais (laço preso, disco que não responde). O motor manda um `state` por
// segundo; ele nunca é derrubado daqui: a janela recebe `engine_silent` e o "Tentar de novo" passa a valer.
// Sem Electron aqui: o relógio é injetado, para os testes.
const TICK_MS = 1000;
// Antes do primeiro `state`, a partida pode demorar calada (a primeira abertura copia a semente, e os leitores carregam).
const STARTING_MS = 120_000;
const SILENT_MS = 20_000;

const stoppedResponding = () => t('electron.engineWatchdog.engineOpenButStoppedRespondingFigures');

function createEngineWatchdog({ send, log = () => {}, timers = globalThis, now = Date.now }) {
  let timer = null;
  let last = 0;
  let quiet = 0; // tempo calado com o PC acordado
  let ready = false; // já mandou um `state`
  let waiting = false; // ele mesmo avisou que espera (banco aberto em outro programa, disco cheio)
  let dbWait = null;
  let silent = false;

  const status = () => ({ type: 'engine_silent', silent, at: new Date(now()).toISOString() });

  function tell(next) {
    silent = next;
    send(status());
  }

  function tick() {
    // PC suspenso: a volta traz um salto do relógio, que não é silêncio do motor.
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
    // Uma linha do motor (`type`: o da mensagem, se ela fez parse). Depois de um `db_wait` ele se cala até conseguir abrir.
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
    // O motor no ar já mandou um `state` (antes disso, não há mapa em andamento).
    ready: () => timer !== null && ready,
    // Janela aberta depois: o que ela perdeu.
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
