// Who may use each ipcMain channel. A channel with no rule is never registered (the app fails to open and the test fails), and messages
// from the wrong window are discarded. Only the app page in the window's main frame is accepted.
const { pathToFileURL } = require('node:url');

const DASHBOARD = ['dashboard'];
const OVERLAY = ['overlay'];
const ANY_WINDOW = ['overlay', 'dashboard'];

const CHANNELS = {
  'engine-command': ANY_WINDOW, // each command still has its own rule in engine-commands.cjs
  'engine-restart': DASHBOARD,
  'database-recovery': DASHBOARD,
  'open-dashboard': ANY_WINDOW,
  'show-overlay': DASHBOARD,
  'overlay-visible': ANY_WINDOW, // the overlay only hides
  'overlay-pointer': OVERLAY,
  'overlay-interactive': OVERLAY,
  'overlay-corner': ANY_WINDOW,
  'set-mode': ANY_WINDOW,
  'fit-size': OVERLAY,
  // The overlay has no taskbar icon: if minimized by the page, there would be no way to restore it.
  minimize: DASHBOARD,
  'toggle-maximize': DASHBOARD,
  close: DASHBOARD,
  'dashboard-close-shown': DASHBOARD,
  'dashboard-close-choice': DASHBOARD,
  'get-mode': ANY_WINDOW,
  'set-language': ANY_WINDOW,
  'get-overlay-visible': ANY_WINDOW,
  'display-check': DASHBOARD,
  'client-log-status': DASHBOARD,
  'find-client-log': DASHBOARD,
  'choose-client-log': DASHBOARD,
  'save-support-bundle': DASHBOARD,
  'open-latest-release': DASHBOARD,
  'reading-report-preview': ANY_WINDOW,
  'reading-report-confirm': ANY_WINDOW,
  'save-csv': DASHBOARD,
};

// URL without `#dashboard` in the form Chromium displays; on Windows, uppercase and lowercase refer to the same file.
function bare(url) {
  try {
    const { href } = new URL(url);
    const file = href.split(/[?#]/)[0];
    return process.platform === 'win32' ? file.toLowerCase() : file;
  } catch {
    return null; // invalid URL
  }
}

// Address of index.html. Windows open with it (Electron's `loadFile` does not escape `%` in the folder).
const pageUrl = (page) => pathToFileURL(page).href;

// Is the URL the app's index.html? Compares URLs instead of paths: folder with %, #, or an accent, and network folder.
function isPage(url, page) {
  const found = bare(url);
  return found !== null && found === bare(pageUrl(page));
}

// `page`: path to index.html. `refused(text)`: logs what was discarded.
function createIpcGuard({ ipcMain, getOverlay, getDashboard, page, refused = () => {} }) {
  const owns = (target, sender) => Boolean(target && !target.isDestroyed() && target.webContents === sender);

  // 'overlay', 'dashboard', or null (another page, an iframe, or an already closed window).
  function from(event) {
    const frame = event?.senderFrame;
    if (!frame || frame.parent || !isPage(frame.url, page)) return null;
    if (owns(getOverlay(), event.sender)) return 'overlay';
    if (owns(getDashboard(), event.sender)) return 'dashboard';
    return null;
  }

  function allowed(channel, event) {
    const name = from(event);
    if (name && CHANNELS[channel].includes(name)) return true;
    refused(`Pedido recusado: canal ${channel}, janela ${name ?? 'desconhecida'}.`);
    return false;
  }

  function needsRule(channel) {
    if (!Object.hasOwn(CHANNELS, channel)) throw new Error(`Canal sem regra: ${channel}`);
  }

  return {
    from,
    fromDashboard: (event) => from(event) === 'dashboard',
    on(channel, handler) {
      needsRule(channel);
      ipcMain.on(channel, (event, ...args) => {
        if (allowed(channel, event)) handler(event, ...args);
      });
    },
    // Refusals return null so the page does not wait forever.
    handle(channel, handler) {
      needsRule(channel);
      ipcMain.handle(channel, (event, ...args) => (allowed(channel, event) ? handler(event, ...args) : null));
    },
  };
}

// At most one warning per minute for the same text: a page in a loop cannot fill the log.
function createRefusalLog(log, now = Date.now) {
  const last = new Map();
  return (text) => {
    if (now() - (last.get(text) ?? -Infinity) < 60_000) return;
    if (last.size >= 200) last.clear();
    last.set(text, now());
    log(text);
  };
}

module.exports = { CHANNELS, createIpcGuard, createRefusalLog, isPage, pageUrl };
