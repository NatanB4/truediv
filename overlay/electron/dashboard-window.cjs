const { t } = require('./i18n.cjs');
// Dashboard window: sizing to fit the screen and zoom (v2 checklist, item 5).
const { BrowserWindow, screen } = require('electron');

// Zoom: Ctrl + / Ctrl − / Ctrl 0 (and Ctrl + wheel), from 100% to 200%, saved. The layout is designed for 960 px of usable width:
// the applied zoom is capped at what fits, and the notice says when the window needs to be wider.
const ZOOM_MIN = 1;
const ZOOM_MAX = 2;
const ZOOM_STEP = 0.1;
const DASHBOARD_MIN_CSS = 960;
const SIZE = { width: 1280, height: 780, minWidth: DASHBOARD_MIN_CSS, minHeight: 600 };

// Screen smaller than the window (720p at 150% is 853 × 480): a window larger than the screen would put its top buttons out of reach.
function sizeFor(area) {
  const { width, height, minWidth, minHeight } = SIZE;
  return {
    width: Math.min(width, area.width),
    height: Math.min(height, area.height),
    minWidth: Math.min(minWidth, area.width),
    minHeight: Math.min(minHeight, area.height),
  };
}

function enableZoom(target, { load, save }) {
  const round = (value) => Math.round(value * 100) / 100;
  const wanted = () => Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, Number(load().dashboardZoom) || ZOOM_MIN));
  const apply = (notify) => {
    if (target.isDestroyed()) return;
    const [width] = target.getContentSize();
    const fit = Math.max(ZOOM_MIN, Math.floor((width / DASHBOARD_MIN_CSS) * 20) / 20);
    const zoom = round(Math.min(wanted(), fit));
    target.webContents.setZoomFactor(zoom);
    if (!notify) return;
    const percent = Math.round(zoom * 100);
    const limited = zoom < wanted() ? t('electron.dashboardWindow.maximumWidthWidenWindowReach', { value1: Math.round(wanted() * 100) }) : '';
    target.webContents.send('engine', { type: 'zoom', zoom, message: t('electron.dashboardWindow.zoomCtrlResets', { percent, limited }) });
  };
  const step = (delta) => {
    // Starts from the applied zoom instead of the requested zoom: Ctrl − responds immediately even when window width limits the zoom.
    const current = target.webContents.getZoomFactor();
    const next = delta === 0 ? ZOOM_MIN : round(Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, current + delta)));
    save({ dashboardZoom: next });
    apply(true);
  };
  target.webContents.on('before-input-event', (event, input) => {
    if (input.type !== 'keyDown' || !(input.control || input.meta) || input.alt) return;
    const key = input.key;
    if (key === '+' || key === '=' || input.code === 'NumpadAdd') step(ZOOM_STEP);
    else if (key === '-' || input.code === 'NumpadSubtract') step(-ZOOM_STEP);
    else if (key === '0' || input.code === 'Numpad0') step(0);
    else return;
    event.preventDefault();
  });
  target.webContents.on('zoom-changed', (_event, direction) => step(direction === 'in' ? ZOOM_STEP : -ZOOM_STEP));
  target.webContents.on('did-finish-load', () => apply(false));
  target.on('resize', () => apply(false));
}

// `page`: address of index.html. `settings`: { load, save } for window.json.
function createDashboard({ page, icon, webPreferences, settings }) {
  const dashboard = new BrowserWindow({
    ...sizeFor(screen.getPrimaryDisplay().workArea),
    icon,
    frame: false,
    backgroundColor: '#0c1018',
    title: t('electron.dashboardWindow.title'),
    webPreferences,
  });
  dashboard.loadURL(`${page}#dashboard`);
  enableZoom(dashboard, settings);
  return dashboard;
}

module.exports = { createDashboard, sizeFor };
