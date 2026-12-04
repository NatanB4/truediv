const { t } = require('./i18n.cjs');
// Janela da dashboard: tamanho que cabe na tela e zoom (régua v2, item 5).
const { BrowserWindow, screen } = require('electron');

// Zoom: Ctrl + / Ctrl − / Ctrl 0 (e Ctrl + roda), de 100% a 200%, salvo. O layout é desenhado para 960 px de largura útil: o
// zoom aplicado para no que cabe na janela, e o aviso diz quando a janela precisa ficar mais larga.
const ZOOM_MIN = 1;
const ZOOM_MAX = 2;
const ZOOM_STEP = 0.1;
const DASHBOARD_MIN_CSS = 960;
const SIZE = { width: 1280, height: 780, minWidth: DASHBOARD_MIN_CSS, minHeight: 600 };

// Tela menor que a janela (720p em 150% tem 853 × 480): maior que a tela, os botões do topo ficariam fora do alcance.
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
    // Parte do zoom aplicado (não do desejado): Ctrl − responde já, mesmo com a janela limitando o zoom.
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

// `page`: endereço do index.html. `settings`: { load, save } do window.json.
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
