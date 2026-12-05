const { DEFAULT_LANGUAGE, LEGACY_LANGUAGE, LANGUAGES, resolveLanguage, setLanguage, getLanguage, setMissingTranslationLogger, t } = require('./i18n.cjs');
// Overlay main process: always-on-top window + Python engine over a pipe.
const { app, BrowserWindow, dialog, ipcMain, nativeTheme, screen, session } = require('electron');
const { getAppName } = require('./app-name.cjs');
const { createLineParser, dataFolders, engineLaunch, engineLogger, ignoreRemoteDebugging, useDataFolder } = require('./engine-runtime.cjs');
const { createClientLogSetup } = require('./client-log-setup.cjs');
const { checkCommand } = require('./engine-commands.cjs');
const { MESSAGES: MAILBOX_MESSAGES, createEngineMailbox } = require('./engine-mailbox.cjs');
const { createEngineRelay } = require('./engine-relay.cjs');
const { createEngineSupervisor } = require('./engine-supervisor.cjs');
const { createEngineWatchdog } = require('./engine-watchdog.cjs');
const { createIpcGuard, createRefusalLog, pageUrl } = require('./ipc-guard.cjs');
const { createDashboard } = require('./dashboard-window.cjs');
const { createDashboardClose } = require('./dashboard-close.cjs');
const { createOverlayVisibility } = require('./overlay-visibility.cjs');
const { MIN, createOverlayPlacement } = require('./overlay-placement.cjs');
const { createOverlayPointer } = require('./overlay-pointer.cjs');
const { lockDown } = require('./page-lockdown.cjs');
const { writeFileAtomic } = require('./atomic-file.cjs');
const { createSettingsStore } = require('./settings-store.cjs');
const { spawn } = require('node:child_process');
const path = require('node:path');

app.setName(getAppName(require('../package.json')));

const ROOT = path.resolve(__dirname, '..', '..');
const PAGE = path.join(__dirname, '..', 'dist', 'index.html');
const APP_ICON = path.join(app.isPackaged ? __dirname : path.join(__dirname, '..', 'installer'), 'icon.png');
// Packaged app: data in %APPDATA%\TrueDiv (before the single-instance lock and any userData read).
useDataFolder(app);
ignoreRemoteDebugging(app);

let win = null;
let dashboard = null;
let quitting = false;
let closedByPlayer = false;
let reopening = false;
const dashboardClose = createDashboardClose({ dialog, quit: quitFromDashboard, log: logEngine });
const { load: loadSettings, save: saveSettings } = createSettingsStore({
  file: () => path.join(app.getPath('userData'), 'window.json'),
  log: (line) => logEngine(line),
});
const overlayPointer = createOverlayPointer(() => win);
const placement = createOverlayPlacement({ getWindow: () => win, load: loadSettings, save: saveSettings });
const overlayVisibility = createOverlayVisibility({
  getOverlay: () => win,
  setHidden: (value) => overlayPointer.setHidden(value),
  boundsOf: () => placement.resting(),
  broadcast: (visible) => send('overlay-visibility', visible),
});
// The prompt about the previous session appears on the dashboard: open it once per engine launch.
let promptShown = false;

function send(channel, payload) {
  for (const target of [win, dashboard]) {
    if (target && !target.isDestroyed()) target.webContents.send(channel, payload);
  }
}

const engineRelay = createEngineRelay({ windows: () => [win, dashboard] });

let engineLog = null;
function logEngine(line) {
  engineLog = engineLog || engineLogger(app);
  engineLog(line);
}
const parseEngineLine = createLineParser(logEngine);
const refused = createRefusalLog(logEngine);
const mailbox = createEngineMailbox({ engine: () => supervisor.accepting(), log: logEngine });
const watchdog = createEngineWatchdog({ send: (message) => send('engine', message), log: logEngine });

// A line of engine stdout: protocol JSON for the windows.
function engineLine(line) {
  const message = parseEngineLine(line);
  watchdog.heard(message?.type, message);
  if (message === null) return; // line outside the protocol: already logged (without the contents)
  mailbox.onMessage(message);
  if (message.type === 'state') clientLogSetup.onState(message);
  // The session prompt and the unconfirmed current league (W7) require the dashboard: open it once per engine launch.
  if (message.type === 'state' && (message.session_prompt || message.league?.confirmed === false) && !promptShown && !quitting) {
    promptShown = true;
    if (!dashboard || dashboard.isMinimized()) openDashboard();
  }
  send('engine', message);
}

// Restart with increasing delays and a failure cap (electron/engine-supervisor.cjs). L16: renderers
// replace old data with the "Engine stopped" banner using the engine_status message until the engine returns.
// Code 75 (engine that restored the database) restarts immediately, as before.
const supervisor = createEngineSupervisor({
  // TRUEDIV_DEMO=1 replaces the engine with simulated data (preview the UI without playing).
  launch: () => ({
    ...engineLaunch(app, { root: ROOT, demo: Boolean(process.env.TRUEDIV_DEMO), clientLog: clientLogSetup.forLaunch() }),
    env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
  }),
  spawn,
  send: (message) => engineRelay.send(message),
  log: logEngine,
  onLine: engineLine,
  onStart() {
    watchdog.start();
    mailbox.onStart();
  },
  onEnd() {
    promptShown = false;
    watchdog.stop();
    mailbox.onEnd();
  },
});

let systemLocale;
function webPreferences() {
  return {
    additionalArguments: [`--truediv-system-locale=${systemLocale}`, `--truediv-language=${getLanguage()}`],
    preload: path.join(__dirname, 'preload.cjs'),
    contextIsolation: true,
    nodeIntegration: false,
    sandbox: true,
    spellcheck: false, // Chromium's spell checker would download dictionaries from the internet
  };
}

function createWindow() {
  // A saved location on a display that no longer exists (or outside the work area) moves back inside.
  win = new BrowserWindow({
    ...placement.start(),
    icon: APP_ICON,
    minWidth: MIN.width,
    minHeight: MIN.height,
    frame: false,
    transparent: true,
    resizable: true,
    maximizable: false,
    skipTaskbar: true,
    // Keeps the game focused: capture requires PoE 2 in the foreground.
    focusable: false,
    show: false,
    backgroundColor: '#00000000',
    webPreferences: { ...webPreferences(), backgroundThrottling: false },
  });
  win.setAlwaysOnTop(true, 'screen-saver');
  // Excluded from screenshots: never appears in the inventory PNG.
  // TRUEDIV_ALLOW_CAPTURE=1 is only for taking screenshots of the overlay itself.
  if (!process.env.TRUEDIV_ALLOW_CAPTURE) win.setContentProtection(true);
  win.loadURL(pageUrl(PAGE));
  win.once('ready-to-show', () => showOverlay());
  win.on('show', () => overlayVisibility.shownBySystem());
  win.on('restore', () => overlayVisibility.shownBySystem());
  win.on('minimize', () => overlayVisibility.hiddenBySystem());
  win.on('hide', () => overlayVisibility.hiddenBySystem());
  win.on('will-move', () => placement.willMove());
  win.on('moved', () => placement.moved()); // dragged outside: move it fully onto the screen before saving
  win.on('resized', () => placement.resized());
  watchClose(win);
  win.on('closed', () => {
    win = null;
    overlayVisibility.hiddenBySystem();
  });
  // Windows high contrast: the overlay switches to an opaque black background and light text (item 25).
  win.webContents.on('did-finish-load', sendHighContrast);
}

// Who closed the window: the player (the page's X or Windows "Close": title bar menu, Alt+F4, taskbar), or the installer and
// Windows itself, which send WM_CLOSE directly without SC_CLOSE? The last window closed is what counts.
const WM_SYSCOMMAND = 0x0112;
const SC_CLOSE = 0xf060; // the low 4 bits are reserved by Windows
const askedToClose = new WeakSet(); // windows the player asked to close

function watchClose(target) {
  // Without the hook, only the page's X counts as the player.
  target.hookWindowMessage?.(WM_SYSCOMMAND, (wParam) => {
    if ((wParam.readUInt32LE(0) & 0xfff0) === SC_CLOSE) askedToClose.add(target);
  });
  target.on('closed', () => {
    if (!quitting) closedByPlayer = askedToClose.has(target);
  });
}

function sendHighContrast() {
  if (win && !win.isDestroyed()) win.webContents.send('high-contrast', nativeTheme.shouldUseHighContrastColors);
}

function openDashboard() {
  if (quitting) return;
  if (dashboard && !dashboard.isDestroyed()) {
    if (dashboard.isMinimized()) dashboard.restore();
    dashboard.show();
    dashboard.focus();
    return;
  }
  dashboard = createDashboard({
    page: pageUrl(PAGE),
    icon: APP_ICON,
    webPreferences: webPreferences(),
    settings: { load: loadSettings, save: saveSettings },
  });
  watchClose(dashboard);
  dashboard.on('close', (event) => {
    if (quitting || !askedToClose.delete(dashboard)) return;
    event.preventDefault();
    if (dashboard.isMinimized()) openDashboard();
    requestDashboardClose();
  });
  dashboard.on('unresponsive', dashboardClose.fallback);
  dashboard.webContents.on('did-start-loading', dashboardClose.reset);
  dashboard.on('closed', () => {
    dashboardClose.reset();
    dashboard = null;
    if (win && !overlayVisibility.isVisible()) showOverlay();
  });
}

function requestDashboardClose() {
  if (!quitting) dashboardClose.request(dashboard);
}

function quitFromDashboard(unresponsiveWindow) {
  closedByPlayer = true;
  if (unresponsiveWindow) {
    // The engine receives quit in before-quit. A stuck window can be destroyed without waiting for the renderer.
    app.once('before-quit', () => {
      if (!unresponsiveWindow.isDestroyed()) unresponsiveWindow.destroy();
    });
  }
  app.quit();
}

const ipc = createIpcGuard({ ipcMain, getOverlay: () => win, getDashboard: () => dashboard, page: PAGE, refused });
const { fromDashboard } = ipc;

// Who can send what is defined in ipc-guard.cjs (channels) and engine-commands.cjs (engine commands).
ipc.on('engine-command', (event, cmd, extra) => {
  if (quitting) return;
  const command = checkCommand(ipc.from(event), cmd, extra);
  if (!command.ok) {
    refused(`Comando recusado: ${command.reason}.`);
    if (command.error) {
      const { profile_request_id } = command;
      event.sender.send('engine', { type: 'error', message: command.error, undelivered: cmd, ...(profile_request_id && { profile_request_id }) });
    }
    return;
  }
  if (cmd === 'state') {
    // New window: the supervisor state and any wait or silence warnings it missed.
    engineRelay.replay(event.sender);
    watchdog.replay(event.sender);
  }
  mailbox.send(command, event.sender);
});
ipc.on('open-dashboard', () => openDashboard());
// Dashboard "Try again": after the supervisor gives up, start a fresh round of attempts; if the engine is alive but silent,
// replace it. If the engine is alive and responding, do nothing.
ipc.on('set-language', (_event, language) => {
  if (!LANGUAGES.includes(language)) return;
  setLanguage(language);
  if (loadSettings().language !== language) saveSettings({ language });
});
ipc.on('engine-restart', (event) => {
  if (quitting) return;
  if (!watchdog.silent()) return supervisor.retry();
  if (supervisor.restart()) return;
  event.sender.send('engine', { type: 'error', message: t('electron.main.windowsDidnTAllowEngineStop') });
});
// Shows the overlay without stealing focus from the game: unminimize it (without a taskbar icon
// it could not be restored), bring it onto the screen, and put it in front.
function showOverlay() {
  if (quitting) return;
  if (!win) return createWindow(); // ready-to-show displays the new window
  if (win.isDestroyed()) return;
  if (win.isMinimized()) win.restore();
  placement.bringBack();
  overlayVisibility.show();
  win.moveTop();
}
// Settings › Overlay on the dashboard: "Show overlay" and mode (visual settings go through localStorage).
ipc.on('show-overlay', () => showOverlay());
// Only the overlay configures its own mouse handling; the ignore state lives in overlay-pointer.cjs.
ipc.on('overlay-pointer', (_event, config) => overlayPointer.configure(config));
ipc.on('overlay-interactive', (_event, value) => overlayPointer.setInteractive(value));
// Corner buttons (Overlay settings › Position), from the overlay or the dashboard.
ipc.on('overlay-corner', (_event, corner) => placement.setCorner(corner));
ipc.on('set-mode', (event, mode) => {
  const moved = placement.setMode(mode) && fromDashboard(event);
  if (moved && win && !win.isDestroyed()) win.webContents.send('overlay-mode', mode); // the overlay follows the change
});
ipc.on('fit-size', (_event, width, height) => placement.fit(width, height));
// Minimize, maximize, and close buttons belong to the dashboard.
ipc.on('minimize', () => dashboard.minimize());
ipc.on('toggle-maximize', () => (dashboard.isMaximized() ? dashboard.unmaximize() : dashboard.maximize()));
ipc.on('close', requestDashboardClose);
ipc.on('dashboard-close-shown', dashboardClose.shown);
ipc.on('dashboard-close-choice', (_event, choice) => dashboardClose.choose(choice));
ipc.handle('get-mode', () => placement.mode());

const saveDialogs = new Set();
async function saveWithDialog(channel, fileName, options, save) {
  if (saveDialogs.has(channel)) return { ok: false, message: t('electron.main.saveDialogAlreadyOpenCompleteCancel') };
  saveDialogs.add(channel);
  let errorMessage = t('electron.main.couldAccessDocumentsFolderCheckAvailable');
  try {
    const defaultPath = path.join(app.getPath('documents'), fileName);
    errorMessage = t('electron.main.couldOpenSaveDialogTry');
    const result = await dialog.showSaveDialog(dashboard, { ...options, defaultPath });
    if (result.canceled || !result.filePath) return { ok: null };
    errorMessage = t('electron.main.couldSaveFileChooseAnotherFolder');
    return save(result.filePath);
  } catch (error) {
    logEngine(`${channel}: ${error?.stack ?? error}`);
    return { ok: false, message: errorMessage };
  } finally {
    saveDialogs.delete(channel);
  }
}

// Problem report (W4): only the dashboard requests it; the user chooses where to save it and the engine writes
// the .zip there (the path never comes from the page). Nothing is sent.
ipc.handle('save-support-bundle', () => {
  const day = new Date().toISOString().slice(0, 10);
  return saveWithDialog(
    'save-support-bundle',
    `truediv-relatorio-${day}.zip`,
    { title: t('electron.main.saveProblemReport'), filters: [{ name: 'Zip', extensions: ['zip'] }] },
    (filePath) => {
      const target = filePath.toLowerCase().endsWith('.zip') ? filePath : `${filePath}.zip`;
      if (mailbox.command({ cmd: 'support_bundle', path: target })) return { ok: true };
      send('engine', { type: 'error', message: MAILBOX_MESSAGES.stopped, undelivered: 'support_bundle' });
      return { ok: false, message: MAILBOX_MESSAGES.stopped };
    },
  );
});
// W6: display scaling and whether the overlay is visible and fully on one display (checked on launch).
ipc.handle('display-check', () => placement.check(overlayVisibility.isVisible()));
// Client.txt: startup detection, "Search again", and the file picker (electron/client-log-setup.cjs).
const clientLogSetup = createClientLogSetup({
  ipcMain: ipc,
  dialog,
  getDashboard: () => dashboard,
  fromDashboard,
  loadSettings,
  saveSettings,
  restartEngine: () => supervisor.restart(), // starts another engine immediately, reading the new path
  send,
  demo: Boolean(process.env.TRUEDIV_DEMO),
});
// Session receipt CSV: only the dashboard requests it, the user chooses where to save it, and only text is written.
const CSV_MAX_CHARS = 5_000_000;
ipc.handle('save-csv', async (_event, name, text) => {
  if (typeof text !== 'string' || text.length > CSV_MAX_CHARS) return { ok: false, message: t('electron.main.fileTooLargeExport') };
  const safe = String(name || 'truediv.csv')
    .replace(/[^A-Za-z0-9_.-]+/g, '-')
    .replace(/^\.+/, '')
    .slice(0, 60);
  const fileName = safe.toLowerCase().endsWith('.csv') ? safe : `${safe}.csv`;
  return saveWithDialog('save-csv', fileName, { title: t('electron.main.exportSessionMaps'), filters: [{ name: 'CSV', extensions: ['csv'] }] }, (filePath) => {
    writeFileAtomic(filePath, text);
    return { ok: true, message: t('electron.main.saved', { value1: path.basename(filePath) }) };
  });
});
// Control in the dashboard header and eye icon on the overlay itself.
ipc.on('overlay-visible', (event, visible) => {
  if (quitting) return;
  if (visible === true && fromDashboard(event)) showOverlay();
  else if (visible === false) overlayVisibility.hide();
});
ipc.handle('get-overlay-visible', () => overlayVisibility.isVisible());

// Single instance: two engines would press I together on the same return to the Hideout.
// The lock is per data folder, so the demo still launches with its own --user-data-dir.
const primary = app.requestSingleInstanceLock();
if (!primary) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (!quitting) {
      openDashboard();
      showOverlay();
      return;
    }
    // The player reopened while this app was waiting for the engine to save: another instance opens once this one exits. Just one, and
    // only if the player closed it: reopening during an update or uninstall would hold the files open.
    if (reopening || !closedByPlayer) return;
    reopening = true;
    app.relaunch();
  });
}

app.whenReady().then(async () => {
  if (!primary) return; // second launch: just exit, with no window or engine
  systemLocale = app.getPreferredSystemLanguages()[0] ?? DEFAULT_LANGUAGE;
  const saved = loadSettings();
  const initialLanguage = LANGUAGES.includes(saved.language) ? saved.language : Object.keys(saved).length ? LEGACY_LANGUAGE : resolveLanguage(systemLocale);
  setLanguage(initialLanguage);
  if (!app.isPackaged) setMissingTranslationLogger((locale, key) => logEngine('[i18n] Missing translation ' + locale + ' ' + key));
  lockDown({ app, session, page: PAGE, folders: dataFolders(app, ROOT), refused });
  createWindow();
  // Monitor turned off or resolution changed: the overlay moves back onto the remaining display.
  for (const change of ['display-removed', 'display-metrics-changed']) screen.on(change, () => placement.screenChanged());
  nativeTheme.on('updated', sendHighContrast);
  overlayPointer.start();
  // On first launch or when the saved Client.txt disappears: search (short deadline) before starting the engine.
  await clientLogSetup.startup();
  if (quitting) return;
  openDashboard();
  supervisor.start();
});

// The engine receives `quit` to save and close the database. On player-requested exit it waits even while the database is opening.
// On Windows the engine dies with the app. The deadline lets the app exit if the engine gets stuck.
const ENGINE_QUIT_MS = 8000;
let farewell = null; // null: no request yet; 'waiting': engine is saving; 'over': it exited or the deadline expired

app.on('before-quit', () => {
  if (quitting) return;
  quitting = true;
  dashboardClose.reset();
  supervisor.quit();
  mailbox.command({ cmd: 'quit' });
});

app.on('will-quit', (event) => {
  const engine = supervisor.current();
  if (!engine || farewell === 'over' || (!closedByPlayer && !watchdog.ready())) return;
  event.preventDefault();
  if (farewell) return;
  farewell = 'waiting';
  const leave = () => {
    clearTimeout(timer);
    if (farewell === 'over') return;
    farewell = 'over';
    app.quit();
  };
  const timer = setTimeout(() => {
    engine.kill();
    leave(); // Windows may have denied it
  }, ENGINE_QUIT_MS);
  for (const end of ['exit', 'close']) engine.once(end, leave);
});

app.on('window-all-closed', () => app.quit());
