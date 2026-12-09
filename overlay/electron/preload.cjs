// Minimal bridge: the page only receives state and sends a fixed set of commands. No shell.
const { contextBridge, ipcRenderer } = require('electron');

const flag = (prefix) => process.argv.find((arg) => arg.startsWith(prefix))?.slice(prefix.length);

contextBridge.exposeInMainWorld('truediv', {
  systemLocale: flag('--truediv-system-locale='),
  initialLanguage: flag('--truediv-language='),
  setLanguage: (language) => ipcRenderer.send('set-language', language),
  onEngine: (callback) => {
    ipcRenderer.removeAllListeners('engine');
    ipcRenderer.on('engine', (_event, message) => callback(message));
  },
  command: (cmd, extra) => ipcRenderer.send('engine-command', cmd, extra),
  openDashboard: () => ipcRenderer.send('open-dashboard'),
  openLatestRelease: () => ipcRenderer.invoke('open-latest-release'),
  showOverlay: () => ipcRenderer.send('show-overlay'),
  placeOverlay: (corner) => ipcRenderer.send('overlay-corner', corner),
  onHighContrast: (callback) => {
    ipcRenderer.removeAllListeners('high-contrast');
    ipcRenderer.on('high-contrast', (_event, on) => callback(Boolean(on)));
  },
  onOverlayMode: (callback) => {
    ipcRenderer.removeAllListeners('overlay-mode');
    ipcRenderer.on('overlay-mode', (_event, mode) => callback(mode));
  },
  onOverlayHover: (callback) => {
    ipcRenderer.removeAllListeners('overlay-hover');
    ipcRenderer.on('overlay-hover', (_event, inside) => callback(Boolean(inside)));
  },
  onOverlayBar: (callback) => {
    ipcRenderer.removeAllListeners('overlay-bar');
    ipcRenderer.on('overlay-bar', (_event, onBar) => callback(Boolean(onBar)));
  },
  toggleMaximize: () => ipcRenderer.send('toggle-maximize'),
  setPointer: (config) => ipcRenderer.send('overlay-pointer', config),
  setInteractive: (value) => ipcRenderer.send('overlay-interactive', value),
  setMode: (mode) => ipcRenderer.send('set-mode', mode),
  getMode: () => ipcRenderer.invoke('get-mode'),
  displayCheck: () => ipcRenderer.invoke('display-check'),
  chooseClientLog: () => ipcRenderer.invoke('choose-client-log'),
  // Engine that has given up restarting: "Try again" on the dashboard (supervisor.restart).
  restartEngine: () => ipcRenderer.send('engine-restart'),
  recoverDatabase: (action) => ipcRenderer.invoke('database-recovery', action),
  // Client.txt: path in use and whether it exists, "Search again", and notification on change (electron/client-log-setup.cjs).
  clientLogStatus: () => ipcRenderer.invoke('client-log-status'),
  findClientLog: () => ipcRenderer.invoke('find-client-log'),
  onClientLog: (callback) => {
    ipcRenderer.removeAllListeners('client-log');
    ipcRenderer.on('client-log', (_event, status) => callback(status));
  },
  saveCsv: (name, text) => ipcRenderer.invoke('save-csv', name, text),
  saveSupportBundle: () => ipcRenderer.invoke('save-support-bundle'),
  readingReportPreview: (id) => ipcRenderer.invoke('reading-report-preview', id),
  readingReportConfirm: (id) => ipcRenderer.invoke('reading-report-confirm', id),
  fitSize: (width, height) => ipcRenderer.send('fit-size', width, height),
  minimize: () => ipcRenderer.send('minimize'),
  close: () => ipcRenderer.send('close'),
  dashboardCloseShown: () => ipcRenderer.send('dashboard-close-shown'),
  dashboardCloseChoice: (choice) => ipcRenderer.send('dashboard-close-choice', choice),
  onDashboardCloseRequested: (callback) => {
    const listener = (_event, show) => callback(Boolean(show));
    ipcRenderer.on('dashboard-close-requested', listener);
    return () => ipcRenderer.removeListener('dashboard-close-requested', listener);
  },
  getOverlayVisible: () => ipcRenderer.invoke('get-overlay-visible'),
  setOverlayVisible: (visible) => ipcRenderer.send('overlay-visible', Boolean(visible)),
  onOverlayVisibility: (callback) => {
    const listener = (_event, visible) => callback(Boolean(visible));
    ipcRenderer.on('overlay-visibility', listener);
    return () => ipcRenderer.removeListener('overlay-visibility', listener);
  },
});
