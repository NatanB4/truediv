const { LANGUAGES, resolveLanguage, setLanguage, getLanguage, setMissingTranslationLogger, t } = require('./i18n.cjs');
// Processo principal do overlay: janela sempre no topo + motor Python por pipe.
const { app, BrowserWindow, dialog, ipcMain, nativeTheme, screen, session } = require('electron');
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

const ROOT = path.resolve(__dirname, '..', '..');
const PAGE = path.join(__dirname, '..', 'dist', 'index.html');
const APP_ICON = path.join(app.isPackaged ? __dirname : path.join(__dirname, '..', 'installer'), 'icon.png');
// App empacotado: dados em %APPDATA%\TrueDiv (antes do lock de instância única e de qualquer leitura do userData).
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
// A pergunta da sessão anterior aparece na dashboard: abre ela uma vez por partida do motor.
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

// Uma linha do stdout do motor: JSON do protocolo para as janelas.
function engineLine(line) {
  const message = parseEngineLine(line);
  watchdog.heard(message?.type, message);
  if (message === null) return; // linha fora do protocolo: já foi para o log (sem o conteúdo)
  mailbox.onMessage(message);
  // A pergunta da sessão e a liga em uso sem confirmação (W7) pedem a dashboard: abre uma vez por partida do motor.
  if (message.type === 'state' && (message.session_prompt || message.league?.confirmed === false) && !promptShown && !quitting) {
    promptShown = true;
    if (!dashboard || dashboard.isMinimized()) openDashboard();
  }
  send('engine', message);
}

// Reinício com espera crescente e limite de falhas (electron/engine-supervisor.cjs). L16: os renderizadores
// trocam os dados velhos pela faixa "Motor parado", com a mensagem do engine_status, até o motor voltar.
// O código 75 (motor que restaurou o banco) reinicia logo, como antes.
const supervisor = createEngineSupervisor({
  // TRUEDIV_DEMO=1 troca o motor por dados simulados (ver o visual sem jogar).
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
    spellcheck: false, // o corretor do Chromium baixaria dicionários da internet
  };
}

function createWindow() {
  // Posição salva de uma tela que não existe mais (ou fora da área útil) volta para dentro.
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
    // Não rouba o foco do jogo: a captura exige o PoE 2 em primeiro plano.
    focusable: false,
    show: false,
    backgroundColor: '#00000000',
    webPreferences: { ...webPreferences(), backgroundThrottling: false },
  });
  win.setAlwaysOnTop(true, 'screen-saver');
  // Fica fora de capturas de tela: nunca aparece no PNG do inventário.
  // TRUEDIV_ALLOW_CAPTURE=1 só para tirar screenshot do próprio overlay.
  if (!process.env.TRUEDIV_ALLOW_CAPTURE) win.setContentProtection(true);
  win.loadURL(pageUrl(PAGE));
  win.once('ready-to-show', () => showOverlay());
  win.on('show', () => overlayVisibility.shownBySystem());
  win.on('restore', () => overlayVisibility.shownBySystem());
  win.on('minimize', () => overlayVisibility.hiddenBySystem());
  win.on('hide', () => overlayVisibility.hiddenBySystem());
  win.on('will-move', () => placement.willMove());
  win.on('moved', () => placement.moved()); // arrastado para fora: volta inteiro para a tela antes de salvar
  win.on('resized', () => placement.resized());
  watchClose(win);
  win.on('closed', () => {
    win = null;
    overlayVisibility.hiddenBySystem();
  });
  // Alto contraste do Windows: o overlay passa a fundo preto opaco e texto claro (item 25).
  win.webContents.on('did-finish-load', sendHighContrast);
}

// Quem fechou a janela: o jogador (o X da página, ou o "Fechar" do Windows: menu da barra, Alt+F4, barra de tarefas), ou o instalador e
// o próprio Windows, que mandam o WM_CLOSE direto, sem o SC_CLOSE? Vale a última janela fechada.
const WM_SYSCOMMAND = 0x0112;
const SC_CLOSE = 0xf060; // os 4 bits de baixo são do Windows
const askedToClose = new WeakSet(); // janelas que o jogador mandou fechar

function watchClose(target) {
  // Sem o gancho, só o X da página conta como o jogador.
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
    // O motor recebe quit no before-quit. A janela travada pode ser destruída sem esperar o renderer.
    app.once('before-quit', () => {
      if (!unresponsiveWindow.isDestroyed()) unresponsiveWindow.destroy();
    });
  }
  app.quit();
}

const ipc = createIpcGuard({ ipcMain, getOverlay: () => win, getDashboard: () => dashboard, page: PAGE, refused });
const { fromDashboard } = ipc;

// Quem pode mandar o quê está em ipc-guard.cjs (canais) e engine-commands.cjs (comandos do motor).
ipc.on('engine-command', (event, cmd, extra) => {
  if (quitting) return;
  const command = checkCommand(ipc.from(event), cmd, extra);
  if (!command.ok) {
    refused(`Comando recusado: ${command.reason}.`);
    if (command.error) event.sender.send('engine', { type: 'error', message: command.error, undelivered: cmd });
    return;
  }
  if (cmd === 'state') {
    // Janela nova: o estado do supervisor e os avisos de espera ou silêncio que ela perdeu.
    engineRelay.replay(event.sender);
    watchdog.replay(event.sender);
  }
  mailbox.send(command, event.sender);
});
ipc.on('open-dashboard', () => openDashboard());
// "Tentar de novo" da dashboard: depois que o supervisor desistiu, uma rodada nova de tentativas; com o motor vivo e mudo,
// troca por outro. Com o motor vivo e respondendo, não faz nada.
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
// Mostra o overlay sem roubar o foco do jogo: desfaz o minimizar (sem ícone na barra de tarefas,
// ele não teria como voltar), traz para dentro da tela e põe na frente.
function showOverlay() {
  if (quitting) return;
  if (!win) return createWindow(); // ready-to-show mostra a nova janela
  if (win.isDestroyed()) return;
  if (win.isMinimized()) win.restore();
  placement.bringBack();
  overlayVisibility.show();
  win.moveTop();
}
// Configurações › Overlay da dashboard: "Mostrar o overlay" e o modo (os ajustes visuais vão pelo localStorage).
ipc.on('show-overlay', () => showOverlay());
// Só o overlay configura o próprio mouse; o estado de ignorar fica em overlay-pointer.cjs.
ipc.on('overlay-pointer', (_event, config) => overlayPointer.configure(config));
ipc.on('overlay-interactive', (_event, value) => overlayPointer.setInteractive(value));
// Botões de canto (Configurações do overlay › Posição), pelo overlay ou pela dashboard.
ipc.on('overlay-corner', (_event, corner) => placement.setCorner(corner));
ipc.on('set-mode', (event, mode) => {
  const moved = placement.setMode(mode) && fromDashboard(event);
  if (moved && win && !win.isDestroyed()) win.webContents.send('overlay-mode', mode); // o overlay acompanha a troca
});
ipc.on('fit-size', (_event, width, height) => placement.fit(width, height));
// Os botões de minimizar, maximizar e fechar são da dashboard.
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

// Relatório de problema (W4): só a dashboard pede; o usuário escolhe onde salvar e o motor grava
// o .zip ali (o caminho nunca vem da página). Nada é enviado.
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
// W6: escala da tela e se o overlay está visível e inteiro numa tela (verificação ao abrir).
ipc.handle('display-check', () => placement.check(overlayVisibility.isVisible()));
// Client.txt: detecção na abertura, "Procurar de novo" e o seletor do arquivo (electron/client-log-setup.cjs).
const clientLogSetup = createClientLogSetup({
  ipcMain: ipc,
  dialog,
  getDashboard: () => dashboard,
  fromDashboard,
  loadSettings,
  saveSettings,
  restartEngine: () => supervisor.restart(), // sobe outro motor logo, lendo o caminho novo
  send,
  demo: Boolean(process.env.TRUEDIV_DEMO),
});
// CSV do recibo da sessão: só a dashboard pede, o usuário escolhe onde salvar e só texto é gravado.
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
// Controle no cabeçalho da dashboard e olho no próprio overlay.
ipc.on('overlay-visible', (event, visible) => {
  if (quitting) return;
  if (visible === true && fromDashboard(event)) showOverlay();
  else if (visible === false) overlayVisibility.hide();
});
ipc.handle('get-overlay-visible', () => overlayVisibility.isVisible());

// Uma instância só: dois motores apertariam o I juntos na mesma volta ao Hideout.
// O lock é por pasta de dados, então o demo com --user-data-dir próprio continua abrindo.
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
    // O jogador abriu de novo enquanto este app esperava o motor gravar: outro abre quando este sair. Um só, e só se foi ele que
    // fechou: reabrir no meio de uma atualização ou desinstalação seguraria os arquivos.
    if (reopening || !closedByPlayer) return;
    reopening = true;
    app.relaunch();
  });
}

app.whenReady().then(async () => {
  if (!primary) return; // segunda abertura: só encerra, sem janela nem motor
  systemLocale = app.getPreferredSystemLanguages()[0] ?? 'en';
  const saved = loadSettings();
  const initialLanguage = LANGUAGES.includes(saved.language) ? saved.language : Object.keys(saved).length ? 'pt-BR' : resolveLanguage(systemLocale);
  setLanguage(initialLanguage);
  if (!app.isPackaged) setMissingTranslationLogger((locale, key) => logEngine('[i18n] Missing translation ' + locale + ' ' + key));
  lockDown({ app, session, page: PAGE, folders: dataFolders(app, ROOT), refused });
  createWindow();
  // Monitor desligado ou resolução trocada: o overlay volta para dentro da tela que sobrou.
  for (const change of ['display-removed', 'display-metrics-changed']) screen.on(change, () => placement.screenChanged());
  nativeTheme.on('updated', sendHighContrast);
  overlayPointer.start();
  // Primeira abertura ou Client.txt salvo que sumiu: procura (prazo curto) antes de subir o motor.
  await clientLogSetup.startup();
  if (quitting) return;
  openDashboard();
  supervisor.start();
});

// O motor recebe `quit` para gravar e fechar o banco. Na saída pedida pelo jogador, espera até durante a abertura do banco.
// No Windows o motor morre junto com o app. O prazo permite sair se ele ficar preso.
const ENGINE_QUIT_MS = 8000;
let farewell = null; // null: nem pediu; 'waiting': o motor está gravando; 'over': saiu, ou o prazo acabou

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
    leave(); // o Windows pode ter negado
  }, ENGINE_QUIT_MS);
  for (const end of ['exit', 'close']) engine.once(end, leave);
});

app.on('window-all-closed', () => app.quit());
