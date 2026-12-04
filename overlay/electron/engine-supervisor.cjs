const { t } = require('./i18n.cjs');
// Sobe o motor e cuida dele: reinício com espera crescente e um limite para o motor que não sobe
// (exe ausente ou bloqueado pelo antivírus) ou que cai logo depois de subir. Sem Electron aqui:
// `spawn`, `launch` e os relógios são injetados, para os testes.
const readline = require('node:readline');

// Código de saída do motor depois de restaurar o banco (truediv/engine_backups.py: RESTART_EXIT).
const RESTART_AFTER_RESTORE = 75;
// Banco que não abre, corrompido ou de app mais novo (truediv/db_recovery.py: DB_PROBLEM_EXIT): reiniciar não
// adianta. A tela mantém a mensagem `db_problem` do motor (o que fazer) até o jogador reabrir o app.
const DB_PROBLEM_EXIT = 76;
// Banco em uso por outro programa ou sem acesso (truediv/db_busy.py: DB_BUSY_EXIT): indisponível agora, nunca queda do
// motor. Espera e tenta de novo até abrir, sem desistir; o motor sobe no máximo a cada BASE_DELAY_MS.
const DB_BUSY_EXIT = 77;
const MAX_BUSY_DELAY_MS = 15000;
const BASE_DELAY_MS = 3000;
const MAX_DELAY_MS = 60000;
// Saída antes disso conta como falha seguida; um motor que rodou mais que isso zera a contagem.
const STABLE_MS = 30000;
const MAX_FAILURES = 5;

const MESSAGES = {
  // Ainda tentando: reinstalar e antivírus só depois de desistir ('start').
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
};

function retryDelay(failures) {
  return Math.min(MAX_DELAY_MS, BASE_DELAY_MS * 2 ** Math.max(0, failures - 1));
}

function parse(text) {
  try {
    return JSON.parse(text);
  } catch {
    return null; // fora do protocolo
  }
}

function createEngineSupervisor({ launch, spawn, send, log, onLine, onStart = () => {}, onEnd = () => {}, timers = globalThis, now = Date.now }) {
  let child = null;
  let latest = null; // último processo criado, vivo ou não
  let failures = 0;
  let waits = 0; // esperas seguidas pelo banco em uso
  let waiting = false; // a tela diz que o banco está em uso: só o `state` de um motor prova que ele abriu
  let quitting = false;
  let timer = null;
  let dbProblem = null; // mensagem do último `db_problem` do motor
  let seq = 0; // ordem dos engine_status: a tela ignora um mais velho que o que já tem

  // `reason` (parado): 'start' não subiu, 'crash' caiu, 'database' banco que não abre, 'busy' banco em uso. A dashboard compõe a frase com ele.
  const status = (payload) => send({ type: 'engine_status', seq: ++seq, at: new Date(now()).toISOString(), ...payload });

  function databaseStopped() {
    const { code, params, message = MESSAGES.database } = dbProblem ?? {};
    const engineMessage = typeof code === 'string' ? { code, params, message } : null;
    // engine_status usa code para o código numérico de saída do processo.
    status({ status: 'stopped', code: DB_PROBLEM_EXIT, restart_in: null, reason: 'database', message, ...(engineMessage && { engineMessage }) });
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

  // Fim de uma tentativa: `started` diz se o processo chegou a subir; `code` vem do 'exit'.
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
      waiting = false;
      log(`banco não abre (código ${code}); sem reinício até reabrir o app`);
      databaseStopped();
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
    else log(`saiu com código ${code}`); // o código fica no log, não na tela
    failures = stable ? 1 : failures + 1;
    const reason = started ? 'crash' : 'start';
    const message = MESSAGES[reason];
    if (failures >= MAX_FAILURES) {
      log(`desisti depois de ${failures} falhas seguidas`);
      // L16: sem restart_in, a tela mantém a mensagem até o jogador reabrir o app.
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
    latest = null; // daqui em diante, uma linha atrasada do motor anterior não fala por esta tentativa
    let proc;
    try {
      // `launch` falha sem a pasta de dados; o `spawn` lança na hora nos erros que o Node não manda por 'error' (no
      // Windows, o UNKNOWN de um exe que o antivírus bloqueou).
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
    // O 'exit' pode vir antes das últimas linhas do stdout. Depois dele, estado e espera não valem mais.
    // O `db_problem` atrasado ainda troca a mensagem padrão pela do motor.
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
    proc.leaving = () => planned; // já mandado parar: não recebe mais comando
    // 'spawn' só vem quando o processo existe de fato: antes disso a tela não diz "rodando".
    proc.on('spawn', () => {
      started = true;
      startedAt = now();
      if (!waiting) status({ status: 'running' });
      onStart();
    });
    // Exe ausente ou bloqueado (ENOENT, EACCES): o Node manda 'error' e 'close', nunca 'exit'. Depois do 'spawn', um 'error'
    // é de outra coisa (o kill que o Windows negou): o processo continua vivo, e quem diz que ele acabou é o 'exit' ou o 'close'.
    proc.on('error', (error) => {
      if (!started) return finish({ error });
      planned = false; // o kill não valeu: uma saída futura deste motor é dele, não a troca do Client.txt
      log(`erro no processo do motor: ${error?.code || error?.message}`);
    });
    proc.on('exit', (code) => finish({ code }));
    proc.on('close', (code) => finish({ code }));
    // Comando escrito num motor que acabou de morrer (EPIPE): sem isto, derrubaria o app.
    proc.stdin?.on('error', (error) => log(`comando não entregue ao motor: ${error?.code || error?.message}`));
    if (proc.stdout) readline.createInterface({ input: proc.stdout }).on('line', line);
    if (proc.stderr) readline.createInterface({ input: proc.stderr }).on('line', (line) => log(line));
  }

  return {
    start,
    current: () => child,
    // O motor que aceita comando agora, ou null: parado, de saída ou com o pipe fechado, o comando se perderia.
    accepting: () => (child && !child.leaving() && child.stdin?.writable ? child : null),
    // Troca de Client.txt: encerra este motor e sobe outro logo, sem contar como falha. Devolve false se o Windows negou o
    // encerramento (o 'error' do kill vem na hora): o motor antigo continua, lendo o arquivo antigo.
    restart() {
      if (quitting) return false;
      if (!child) {
        failures = 0; // pedido do jogador depois de desistir: uma rodada nova de tentativas
        timers.clearTimeout(timer);
        start();
        return true;
      }
      const target = child;
      target.restartPlanned();
      target.kill();
      return target.leaving();
    },
    // "Tentar de novo" da dashboard depois de desistir: com o motor vivo não faz nada (nunca derruba um
    // motor que está rodando); sem motor, uma rodada nova de tentativas.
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
