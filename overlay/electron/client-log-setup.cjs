const { t } = require('./i18n.cjs');
// Client.txt no processo principal: caminho em uso, detecção na abertura e pedidos da dashboard
// ("Procurar de novo", "Escolher o arquivo"/"Trocar"). O caminho salvo vem sempre daqui (detecção ou
// seletor do sistema), nunca da página. Detecção e validação ficam em client-log.cjs.
const fs = require('node:fs');
const path = require('node:path');
const { DEFAULT_LOG, detectClientLog, samePath, validateClientLog } = require('./client-log.cjs');

const STARTUP_MS = 3000;
const envMessage = () => t('electron.clientLogSetup.truedivClientLogSetTakesPrecedence');
const MESSAGES = {
  found: (file) => t('electron.clientLogSetup.foundClientTxt', { value1: path.win32.dirname(file) }),
  get notFound() {
    return t('electron.clientLogSetup.weCouldnTFindClientTxt');
  },
  get wrongName() {
    return t('electron.clientLogSetup.fileNeitherClientTxtNorKakaoclient');
  },
  get notLogs() {
    return t('electron.clientLogSetup.savedClientTxtUsuallyGameS');
  },
  get otherGame() {
    return t('electron.clientLogSetup.clientTxtAppearsBePathExile');
  },
  kept: (chosen, found) =>
    t('electron.clientLogSetup.alreadySelectedClientTxtSStill', { value1: path.win32.dirname(chosen), value2: path.win32.dirname(found) }),
  chosen: (file) => t('electron.clientLogSetup.readingClientTxt', { value1: path.win32.dirname(file) }),
  // O Windows negou encerrar o motor: o caminho está salvo, e quem lê ainda é o motor antigo.
  notApplied: (file) => t('electron.clientLogSetup.savedButEngineStillReadingOld', { value1: path.win32.dirname(file) }),
};

function createClientLogSetup({
  ipcMain,
  dialog,
  getDashboard,
  fromDashboard,
  loadSettings,
  saveSettings,
  restartEngine,
  send,
  env = process.env,
  demo = false,
  detect = detectClientLog,
  stat = (file) => fs.promises.stat(file),
}) {
  let searching = null; // promessa da busca em andamento
  let lastSearch = null; // { found, installs }
  let picks = 0; // quantas vezes o jogador escolheu o arquivo nesta abertura
  let reading = null; // caminho que o motor está lendo (null: ainda não subiu); o salvo pode ser outro, se ele não pôde ser trocado

  function current() {
    if (env.TRUEDIV_CLIENT_LOG) return { path: env.TRUEDIV_CLIENT_LOG, source: 'env' };
    const saved = loadSettings().clientLog;
    return typeof saved === 'string' && saved ? { path: saved, source: 'saved' } : { path: DEFAULT_LOG, source: 'default' };
  }

  async function status() {
    const { path: file, source } = current();
    const info = await stat(file).catch(() => null);
    const exists = Boolean(info?.isFile());
    // `stale`: o motor no ar ainda lê outro arquivo (feche e abra o TrueDiv).
    return { path: file, source, exists, size: exists ? info.size : null, searching: Boolean(searching), search: lastSearch, stale: stale() };
  }

  // O motor que está no ar lê um arquivo diferente do salvo?
  function stale() {
    return Boolean(!demo && reading && !samePath(reading, current().path));
  }

  async function broadcast() {
    send('client-log', await status());
  }

  // Caminho para a partida de um motor. Todo motor novo lê o salvo mais recente.
  function forLaunch() {
    reading = current().path;
    return reading;
  }

  // Salva o caminho achado ou escolhido. O motor relê só se o que ele lê é outro e ele já estava rodando (o demo não lê o
  // Client.txt: não reinicia). Devolve false quando o motor não pôde ser trocado: ele segue no arquivo antigo.
  // `from`: 'player' (escolheu o arquivo) ou 'search' (achado sozinho: não passa por cima do que está no disco).
  function adopt(file, from) {
    saveSettings({ clientLog: file, clientLogFrom: from }, { weak: from === 'search' });
    if (!stale()) return true;
    if (restartEngine() === false) return false;
    reading = file;
    return true;
  }

  // O que o jogador escolheu vale enquanto existir, mesmo que a busca ache outro mais novo. Caminho salvo por versão que não
  // guardava a origem conta como escolha.
  async function playersChoice() {
    const { source, path: file } = current();
    if (source !== 'saved' || loadSettings().clientLogFrom === 'search') return null;
    return (await status()).exists ? file : null;
  }

  async function runSearch() {
    const picksBefore = picks;
    // TRUEDIV_NO_LOG_SEARCH=1: a busca não acha nada (testar o passo de primeiro uso numa máquina com o jogo).
    const result = env.TRUEDIV_NO_LOG_SEARCH ? { path: null, installs: [] } : await detect().catch(() => ({ path: null, installs: [] }));
    lastSearch = { found: result.path || null, installs: (result.installs || []).slice(0, 3) };
    if (!result.path) return result;
    const saved = await playersChoice();
    // Escolheu enquanto a busca corria, ou no meio desta conferência (um disco de rede caído a segura): a busca nunca vence.
    const chosen = picks === picksBefore ? saved : current().path;
    if (chosen && !samePath(chosen, result.path)) return { ...result, kept: chosen };
    if (chosen || adopt(result.path, 'search')) return result;
    // Também na busca da abertura que terminou tarde, sem ninguém esperando a resposta.
    send('engine', { type: 'error', message: MESSAGES.notApplied(result.path) });
    return { ...result, notApplied: true };
  }

  async function search() {
    if (env.TRUEDIV_CLIENT_LOG) return { ok: false, message: envMessage() };
    if (!searching) {
      searching = runSearch().finally(() => (searching = null));
      broadcast().catch(() => {}); // aviso de "procurando"; a resposta final sai abaixo
    }
    const result = await searching;
    await broadcast();
    if (result.kept) return { ok: true, message: MESSAGES.kept(result.kept, result.path) };
    if (result.notApplied) return { ok: false, message: MESSAGES.notApplied(result.path) };
    return result.path ? { ok: true, message: MESSAGES.found(result.path) } : { ok: false, message: MESSAGES.notFound };
  }

  async function check() {
    const { source } = current();
    if (source === 'env') return false;
    if (source === 'saved' && (await status()).exists) return false;
    await search();
    return !(await status()).exists;
  }

  // Abertura: sem caminho salvo (primeira vez) ou com o salvo sumido, procura antes de subir o motor.
  // Um prazo só para tudo (um disco de rede caído pode segurar até os stat): passado ele, o motor sobe
  // assim mesmo e um achado tardio reinicia o motor. Devolve true quando o Client.txt continua sem existir.
  async function startup(timeoutMs = STARTUP_MS) {
    let timer;
    const deadline = new Promise((resolve) => (timer = setTimeout(() => resolve(false), timeoutMs)));
    try {
      return await Promise.race([check().catch(() => false), deadline]);
    } finally {
      clearTimeout(timer);
      reading = reading ?? current().path; // o motor sobe em seguida, com o que está salvo agora
    }
  }

  async function choose() {
    const dashboard = getDashboard();
    const result = await dialog.showOpenDialog(dashboard, {
      title: t('electron.clientLogSetup.wherePathExileClientTxt'),
      defaultPath: path.dirname(current().path),
      filters: [{ name: t('electron.clientLogSetup.clientTxtKakaoclientTxt'), extensions: ['txt'] }],
      properties: ['openFile'],
    });
    const file = result.filePaths?.[0];
    if (result.canceled || !file) return { ok: null };
    const check = validateClientLog(file);
    if (!check.ok) return { ok: false, message: MESSAGES.wrongName };
    picks += 1;
    const applied = adopt(file, 'player');
    await broadcast();
    if (!applied) return { ok: false, message: MESSAGES.notApplied(file) };
    if (env.TRUEDIV_CLIENT_LOG) return { ok: false, message: t('electron.clientLogSetup.savedBut', { ENV_MESSAGE: envMessage() }) };
    const warning = { folder: MESSAGES.notLogs, game: MESSAGES.otherGame }[check.warning];
    return { ok: true, message: warning || MESSAGES.chosen(file) };
  }

  ipcMain.handle('client-log-status', (event) => (fromDashboard(event) ? status() : null));
  ipcMain.handle('find-client-log', (event) => (fromDashboard(event) ? search() : { ok: false }));
  ipcMain.handle('choose-client-log', (event) => (fromDashboard(event) ? choose() : { ok: false }));

  return { current: () => current().path, forLaunch, startup, status, search, choose };
}

module.exports = { MESSAGES, createClientLogSetup };
