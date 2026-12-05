const { t } = require('./i18n.cjs');
// Client.txt in the main process: path in use, startup detection, and requests from the dashboard
// ("Procurar de novo", "Escolher o arquivo"/"Trocar"). The saved path always comes from here (detection or
// the system picker), never from the page. Detection and validation are in client-log.cjs.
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
  // Windows refused to stop the engine: the path is saved, and the old engine is still reading.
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
  let searching = null; // promise for the search in progress
  let lastSearch = null; // { found, installs }
  let picks = 0; // how many times the player picked the file during this launch
  let reading = null; // path the engine is reading (null: it has yet to start); the saved path may differ if the engine could not be replaced
  let logState = null;
  let latestLookup = 0;

  function current() {
    if (env.TRUEDIV_CLIENT_LOG) return { path: env.TRUEDIV_CLIENT_LOG, source: 'env' };
    const saved = loadSettings().clientLog;
    return typeof saved === 'string' && saved ? { path: saved, source: 'saved' } : { path: DEFAULT_LOG, source: 'default' };
  }

  async function status() {
    const { path: file, source } = current();
    const info = await stat(file).catch(() => null);
    const exists = Boolean(info?.isFile());
    // `stale`: the running engine is still reading another file (close and reopen TrueDiv).
    return { path: file, source, exists, size: exists ? info.size : null, searching: Boolean(searching), search: lastSearch, stale: stale() };
  }

  // Is the running engine reading a different file from the saved one?
  function stale() {
    return Boolean(!demo && reading && !samePath(reading, current().path));
  }

  async function publishStatus(publish = (next) => next) {
    const lookup = ++latestLookup;
    const next = await status();
    return lookup === latestLookup ? publish(next) : null;
  }

  function broadcast() {
    return publishStatus((next) => send('client-log', next));
  }

  // Path for an engine to start with. Every new engine reads the most recently saved path.
  function forLaunch() {
    reading = current().path;
    logState = null;
    return reading;
  }

  function onState({ health }) {
    const log = health?.log;
    if (demo || typeof log?.path !== 'string' || !samePath(log.path, current().path)) return;
    const next = log.ok ? (log.last_data_at ? 'reading' : 'empty') : log.status;
    if (next === logState) return;
    const previous = logState;
    logState = next;
    // Initial setup already checks for an absent or empty file.
    if (previous === null && next !== 'reading') return;
    return broadcast().catch(() => {});
  }

  // Saves the path that was found or selected. Restarts the engine only if it was already running and reading a different file (the demo
  // does not read Client.txt and is never restarted). Returns false if the engine could not be replaced and keeps reading the old file.
  // `from`: 'player' (picked the file) or 'search' (found automatically without overwriting the path on disk).
  function adopt(file, from) {
    saveSettings({ clientLog: file, clientLogFrom: from }, { weak: from === 'search' });
    if (!stale()) return true;
    if (restartEngine() === false) return false;
    reading = file;
    return true;
  }

  // The player's choice takes precedence while the file exists, even if the search finds a newer one. A path saved by a version that
  // did not store its origin counts as a choice.
  async function playersChoice() {
    const { source, path: file } = current();
    if (source !== 'saved' || loadSettings().clientLogFrom === 'search') return null;
    return (await status()).exists ? file : null;
  }

  async function runSearch() {
    const picksBefore = picks;
    // TRUEDIV_NO_LOG_SEARCH=1: the search finds nothing (for testing the first-run step on a machine with the game).
    const result = env.TRUEDIV_NO_LOG_SEARCH ? { path: null, installs: [] } : await detect().catch(() => ({ path: null, installs: [] }));
    lastSearch = { found: result.path || null, installs: (result.installs || []).slice(0, 3) };
    if (!result.path) return result;
    const saved = await playersChoice();
    // The player may pick a file during the search or during this check (an unavailable network drive can stall it): the search never wins.
    const chosen = picks === picksBefore ? saved : current().path;
    if (chosen && !samePath(chosen, result.path)) return { ...result, kept: chosen };
    if (chosen || adopt(result.path, 'search')) return result;
    // This also applies when the startup search finishes late with nobody waiting for the result.
    send('engine', { type: 'error', message: MESSAGES.notApplied(result.path) });
    return { ...result, notApplied: true };
  }

  async function search() {
    if (env.TRUEDIV_CLIENT_LOG) return { ok: false, message: envMessage() };
    if (!searching) {
      searching = runSearch().finally(() => (searching = null));
      broadcast().catch(() => {}); // "searching" notice; the final response goes out below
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

  // At startup: if there is no saved path (first run) or the saved file is gone, search before starting the engine.
  // One deadline for everything (an unavailable network drive can stall even stat calls): once it expires, the engine starts
  // anyway and a late result restarts it. Returns true if Client.txt is still missing.
  async function startup(timeoutMs = STARTUP_MS) {
    let timer;
    const deadline = new Promise((resolve) => (timer = setTimeout(() => resolve(false), timeoutMs)));
    try {
      return await Promise.race([check().catch(() => false), deadline]);
    } finally {
      clearTimeout(timer);
      reading = reading ?? current().path; // the engine starts next with whatever path is saved now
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

  ipcMain.handle('client-log-status', (event) => (fromDashboard(event) ? publishStatus() : null));
  ipcMain.handle('find-client-log', (event) => (fromDashboard(event) ? search() : { ok: false }));
  ipcMain.handle('choose-client-log', (event) => (fromDashboard(event) ? choose() : { ok: false }));

  return { current: () => current().path, forLaunch, onState, startup, status, search, choose };
}

module.exports = { MESSAGES, createClientLogSetup };
