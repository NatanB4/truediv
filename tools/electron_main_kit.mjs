// O main.cjs de verdade com um Electron e um motor de mentira: nenhuma janela é aberta e nenhum processo sobe.
// Não é um teste.
import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { mkdtempSync, rmSync } from 'node:fs';
import Module, { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { fakeProcess, tick } from './engine_exit_kit.mjs';

const require = createRequire(import.meta.url);
const MAIN = require.resolve('../overlay/electron/main.cjs');
const ELECTRON_DIR = MAIN.replace(/main\.cjs$/, '');
const PAGE_URL = pathToFileURL(join(ELECTRON_DIR, '..', 'dist', 'index.html')).href;

const FOLDERS = new Set();
process.on('exit', () => {
  for (const folder of FOLDERS) rmSync(folder, { recursive: true, force: true });
});
function newFolder() {
  const folder = mkdtempSync(join(tmpdir(), 'truediv-main-'));
  FOLDERS.add(folder);
  return folder;
}

const DISPLAY = { id: 1, scaleFactor: 1, bounds: { x: 0, y: 0, width: 1920, height: 1080 }, workArea: { x: 0, y: 0, width: 1920, height: 1040 } };

// Tela mais parecida com o retângulo: a de maior área em comum e, sem nenhuma, a mais perto (como o Chromium).
function matching(displays, r) {
  const overlap = ({ bounds: b }) =>
    Math.max(0, Math.min(r.x + r.width, b.x + b.width) - Math.max(r.x, b.x)) * Math.max(0, Math.min(r.y + r.height, b.y + b.height) - Math.max(r.y, b.y));
  const distance = ({ bounds: b }) => Math.hypot(r.x + r.width / 2 - b.x - b.width / 2, r.y + r.height / 2 - b.y - b.height / 2);
  return [...displays].sort((a, b) => overlap(b) - overlap(a) || distance(a) - distance(b))[0];
}

const realSleep = ((later) => (ms) => new Promise((resolve) => later(resolve, ms)))(setTimeout); // não o relógio de mentira do teste
process.resourcesPath ??= join(tmpdir(), 'truediv-pacote', 'resources'); // só existe no Electron

// Cada chamada carrega um app novo, com a pasta de dados `folder`.
// `rounding`: o quanto o `getBounds()` devolve a mais do que foi pedido (1 ou 2 px em 125% e 150%, medido no Electron 45).
// `shift`: o quanto a posição lida difere da pedida (arredondamento entre monitores de escalas diferentes).
// `floor`: a menor altura que o Windows dá a uma janela (39 px em 100%, medido).
// `packaged`, `switches`: app instalado e linha de comando do Electron. `primary`: false é a segunda abertura.
// `hooks`: false é um Electron sem o `hookWindowMessage` (ele só existe no Windows).
// `modules`: módulos do Electron trocados por outros, pelo nome do require. `clientLog`: null deixa o app procurar (e não achar). `env`, `argv`: do processo, só durante a abertura.
async function bootMain({
  folder = newFolder(),
  displays = [DISPLAY],
  systemLanguages = ['pt-BR'],
  appLocale = 'pt-BR',
  rounding = 0,
  shift = 0,
  floor = 0,
  packaged = false,
  switches = { 'user-data-dir': folder },
  primary = true,
  clientLog = 'Client.txt',
  env = {},
  argv = [],
  modules = {},
  hooks = true,
} = {}) {
  const ipc = {};
  const windows = [];
  const procs = [];
  const dialogs = { save: { canceled: true }, messages: [] };
  const screens = { list: displays };
  const calls = []; // [quem, método, ...argumentos], na ordem
  const spawned = [];
  const session = new EventEmitter();
  const handlers = {};
  for (const name of ['setPermissionRequestHandler', 'setPermissionCheckHandler', 'setDevicePermissionHandler', 'setDisplayMediaRequestHandler']) {
    session[name] = (fn) => (handlers[name] = fn);
  }
  session.webRequest = { onBeforeRequest: (...args) => (handlers.onBeforeRequest = args.at(-1)) };

  class FakeWindow extends EventEmitter {
    constructor(options = {}) {
      super();
      this.options = options;
      this.destroyed = false;
      this.minimized = false;
      this.maximized = false;
      this.visible = options.show !== false;
      this.received = [];
      this.sent = [];
      this.loaded = false;
      this.bounds = { x: options.x ?? 0, y: options.y ?? 0, width: options.width ?? 800, height: options.height ?? 600 };
      this.placed = []; // todo setBounds e setSize, na ordem
      this.hooks = {};
      if (hooks) this.hookWindowMessage = (message, callback) => (this.hooks[message] = callback);
      this.zoom = 1;
      this.webContents = Object.assign(new EventEmitter(), {
        session,
        setWindowOpenHandler: (fn) => (this.openHandler = fn),
        setZoomFactor: (zoom) => (this.zoom = zoom),
        getZoomFactor: () => this.zoom,
        isDestroyed: () => this.destroyed,
        // Antes de a página carregar, a mensagem se perde, como no Electron.
        send: (channel, message) => {
          if (this.destroyed) throw new TypeError('Object has been destroyed');
          if (!this.loaded) return;
          this.sent.push([channel, message]);
          if (channel === 'engine') this.received.push(message);
        },
      });
      windows.push(this);
      app.emit('web-contents-created', {}, this.webContents);
    }
    static fromWebContents(contents) {
      return windows.find((w) => w.webContents === contents) ?? null;
    }
    isDestroyed() {
      return this.destroyed;
    }
    isVisible() {
      return this.visible;
    }
    isMinimized() {
      return this.minimized;
    }
    isMaximized() {
      return this.maximized;
    }
    getBounds() {
      const [x, y] = this.getPosition();
      return { x, y, width: this.bounds.width + rounding, height: this.bounds.height + rounding };
    }
    getPosition() {
      return [this.bounds.x + shift, this.bounds.y + shift];
    }
    getSize() {
      return [this.bounds.width, this.bounds.height];
    }
    getContentSize() {
      return this.contentSize ?? [1280, 780];
    }
    setBounds(next) {
      Object.assign(this.bounds, next);
      this.bounds.height = Math.max(floor, this.bounds.height);
      this.placed.push({ ...this.bounds });
    }
    setSize(width, height) {
      this.setBounds({ width, height });
    }
    minimize() {
      this.minimized = true;
      this.emit('minimize');
    }
    restore() {
      calls.push([this, 'restore']);
      const before = this.minimized;
      this.minimized = false;
      if (before) this.emit('restore');
    }
    maximize() {
      this.maximized = true;
    }
    unmaximize() {
      this.maximized = false;
    }
    showInactive() {
      calls.push([this, 'showInactive']);
      const before = this.visible;
      this.visible = true;
      if (!before) this.emit('show');
    }
    // A página montou: registra o ouvinte e pede o estado (Dashboard.vue e App.vue, onMounted).
    load() {
      this.loaded = true;
      this.ask('engine-command', 'state');
      return this;
    }
    // Pedido da página, como o preload manda. `frame`: troca a origem (iframe, outra URL).
    ask(channel, ...args) {
      return ipc[channel]?.({ sender: this.webContents, senderFrame: { url: PAGE_URL, parent: null, ...this.frame } }, ...args);
    }
    // O "Fechar" do Windows (menu da barra, Alt+F4, barra de tarefas): um WM_SYSCOMMAND com SC_CLOSE, e o Windows fecha a janela.
    systemCommand(code) {
      const wParam = Buffer.alloc(8);
      wParam.writeUInt32LE(code);
      this.hooks[0x0112]?.(wParam, Buffer.alloc(8));
    }
    // Um WM_CLOSE direto (o instalador, o desinstalador, o taskkill), ou o fim do "Fechar".
    close() {
      let prevented = false;
      this.emit('close', { preventDefault: () => (prevented = true) });
      if (!prevented) this.destroy();
    }
    destroy() {
      if (this.destroyed) return;
      this.destroyed = true;
      this.emit('closed');
    }
  }
  for (const name of ['setAlwaysOnTop', 'setContentProtection', 'loadURL', 'show', 'focus', 'setOpacity', 'moveTop', 'setIgnoreMouseEvents', 'setMinimumSize']) {
    FakeWindow.prototype[name] = function record(...args) {
      calls.push([this, name, ...args]);
    };
  }
  const app = Object.assign(new EventEmitter(), {
    getPreferredSystemLanguages: () => systemLanguages,
    getLocale: () => appLocale,
    isPackaged: packaged,
    commandLine: {
      hasSwitch: (name) => name in switches,
      getSwitchValue: (name) => switches[name] ?? '',
      removeSwitch: (name) => calls.push([app, 'removeSwitch', name]),
    },
    paths: {},
    getPath: (name) => app.paths[name] ?? folder,
    setPath: (name, value) => (app.paths[name] = value),
    requestSingleInstanceLock: () => primary,
    whenReady: () => Promise.resolve(),
    quits: 0,
    relaunches: 0,
    relaunch() {
      app.relaunches += 1;
    },
    quit() {
      app.quits += 1;
    },
  });
  const electron = {
    app,
    BrowserWindow: FakeWindow,
    dialog: {
      showSaveDialog: async (_owner, options) => {
        dialogs.options = options;
        return dialogs.save;
      },
      showOpenDialog: async () => dialogs.open ?? { canceled: true, filePaths: [] },
      showMessageBox: async (owner, options) => {
        dialogs.messages.push({ owner, options });
        return { response: dialogs.response ?? options.cancelId };
      },
    },
    ipcMain: { on: (name, fn) => (ipc[name] = fn), handle: (name, fn) => (ipc[name] = fn) },
    nativeTheme: Object.assign(new EventEmitter(), { shouldUseHighContrastColors: true }),
    session: { defaultSession: session },
    screen: Object.assign(new EventEmitter(), {
      getPrimaryDisplay: () => screens.list[0],
      getAllDisplays: () => screens.list,
      getDisplayMatching: (rect) => matching(screens.list, rect),
      getCursorScreenPoint: () => ({ x: 0, y: 0 }),
    }),
  };
  const childProcess = require('node:child_process');
  const saved = { load: Module._load, spawn: childProcess.spawn, env: { ...process.env }, argv: process.argv };
  for (const key of Object.keys(require.cache)) if (key.startsWith(ELECTRON_DIR)) delete require.cache[key];
  // O laço do mouse do overlay se reagenda para sempre: fica de fora.
  const recorded = (name) => [name, (...args) => calls.push(['pointer', name, ...args])];
  const pointer = { createOverlayPointer: () => Object.fromEntries(['start', 'setHidden', 'configure', 'setInteractive'].map(recorded)) };
  const fakes = { electron, './overlay-pointer.cjs': pointer, ...modules };
  Module._load = (name, ...rest) => fakes[name] ?? saved.load.call(Module, name, ...rest);
  childProcess.spawn = (command, args, options) => {
    spawned.push({ command, args, options });
    return procs[procs.push(fakeProcess()) - 1];
  };
  Object.assign(process.env, clientLog === null ? { TRUEDIV_NO_LOG_SEARCH: '1' } : { TRUEDIV_CLIENT_LOG: clientLog }, env); // sem procurar no disco
  process.argv = [...saved.argv.slice(0, 2), ...argv];
  try {
    require(MAIN);
    for (let i = 0; i < 50 && !procs.length; i += 1) await tick();
    for (let i = 0; i < 200 && primary && !procs.length; i += 1) await realSleep(5); // procurando o Client.txt no disco
  } finally {
    Module._load = saved.load;
    childProcess.spawn = saved.spawn;
    for (const name of Object.keys(process.env)) if (!(name in saved.env)) delete process.env[name];
    Object.assign(process.env, saved.env);
    process.argv = saved.argv;
  }
  assert.equal(procs.length, primary ? 1 : 0, 'o motor subiu');
  const [overlay] = windows;
  const openDashboard = () => {
    overlay.ask('open-dashboard');
    return windows.at(-1);
  };
  const called = (who, name) => calls.filter(([target, method]) => target === who && method === name).map(([, , ...args]) => args);
  return {
    ...{ app, electron, overlay, openDashboard, engine: procs[0], procs, spawned, windows, ipc, dialogs, screens, session, handlers, folder },
    ...{ calls, called },
  };
}

export { DISPLAY, ELECTRON_DIR, PAGE_URL, bootMain, newFolder };
