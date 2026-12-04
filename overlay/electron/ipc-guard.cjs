// Quem pode usar cada canal do ipcMain. Canal sem regra não é registrado (o app nem abre, e o teste falha) e mensagem de
// fora da janela certa é descartada. Só vale a página do app, no frame principal da janela.
const { pathToFileURL } = require('node:url');

const DASHBOARD = ['dashboard'];
const OVERLAY = ['overlay'];
const ANY_WINDOW = ['overlay', 'dashboard'];

const CHANNELS = {
  'engine-command': ANY_WINDOW, // cada comando ainda tem a sua regra em engine-commands.cjs
  'engine-restart': DASHBOARD,
  'open-dashboard': ANY_WINDOW,
  'show-overlay': DASHBOARD,
  'overlay-visible': ANY_WINDOW, // o overlay só esconde
  'overlay-pointer': OVERLAY,
  'overlay-interactive': OVERLAY,
  'overlay-corner': ANY_WINDOW,
  'set-mode': ANY_WINDOW,
  'fit-size': OVERLAY,
  // O overlay não tem ícone na barra de tarefas: minimizado pela página, não teria como voltar.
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
  'save-csv': DASHBOARD,
};

// URL sem o `#dashboard`, na forma que o Chromium mostra; no Windows, maiúscula e minúscula são o mesmo arquivo.
function bare(url) {
  try {
    const { href } = new URL(url);
    const file = href.split(/[?#]/)[0];
    return process.platform === 'win32' ? file.toLowerCase() : file;
  } catch {
    return null; // não é uma URL
  }
}

// Endereço do index.html. As janelas são abertas com ele (o `loadFile` do Electron não escapa o `%` da pasta).
const pageUrl = (page) => pathToFileURL(page).href;

// A URL é o index.html do app? Compara endereços, não caminhos: pasta com %, # ou acento, e pasta de rede.
function isPage(url, page) {
  const found = bare(url);
  return found !== null && found === bare(pageUrl(page));
}

// `page`: caminho do index.html. `refused(texto)`: registro do que foi descartado.
function createIpcGuard({ ipcMain, getOverlay, getDashboard, page, refused = () => {} }) {
  const owns = (target, sender) => Boolean(target && !target.isDestroyed() && target.webContents === sender);

  // 'overlay', 'dashboard' ou null (outra página, um iframe ou uma janela que já fechou).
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
    // Recusado responde null: a página não fica esperando para sempre.
    handle(channel, handler) {
      needsRule(channel);
      ipcMain.handle(channel, (event, ...args) => (allowed(channel, event) ? handler(event, ...args) : null));
    },
  };
}

// No máximo um aviso por minuto para o mesmo texto: uma página em laço não enche o log.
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
