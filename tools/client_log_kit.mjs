// Disco, processo principal e diálogo de mentira dos testes do Client.txt (client_log_test.mjs). Não é um teste.
import path from "node:path";
import { createRequire } from "node:module";

const { createClientLogSetup } = createRequire(import.meta.url)("../overlay/electron/client-log-setup.cjs");

const win = path.win32;
const GAME = "Path of Exile 2";
const steamLog = (library) => win.join(library, "steamapps", "common", GAME, "logs", "Client.txt");

// Disco falso: arquivos { caminho: { mtimeMs, size, content } } e pastas (as pastas-pai dos arquivos existem).
function fakeFs(files = {}, dirs = []) {
  const norm = (p) => win.normalize(p).toLowerCase();
  const fileMap = new Map(Object.entries(files).map(([p, info]) => [norm(p), info]));
  const dirSet = new Set(dirs.map(norm));
  for (const p of [...Object.keys(files), ...dirs]) {
    for (let d = win.dirname(p); ; d = win.dirname(d)) {
      dirSet.add(norm(d));
      if (d === win.dirname(d)) break; // a raiz do disco também existe
    }
  }
  const missing = () => Object.assign(new Error("ENOENT"), { code: "ENOENT" });
  const touched = [];
  return {
    touched,
    stat: async (p) => {
      touched.push(p);
      const file = fileMap.get(norm(p));
      if (file) return { isFile: () => true, isDirectory: () => false, mtimeMs: file.mtimeMs ?? 0, size: file.size ?? 10 };
      if (dirSet.has(norm(p))) return { isFile: () => false, isDirectory: () => true, mtimeMs: 0, size: 0 };
      throw missing();
    },
    readFile: async (p) => {
      touched.push(p);
      const file = fileMap.get(norm(p));
      if (!file || typeof file.content !== "string") throw missing();
      return file.content;
    },
  };
}

// Processo principal falso para o client-log-setup.
function setup({ settings = {}, detect, files = {}, env = {}, pick = null, demo = false, restarted = () => true, stat } = {}) {
  const handlers = {};
  const saved = { ...settings };
  const calls = { restart: 0, saves: [], weak: [], sent: [] };
  const fs = fakeFs(files);
  const api = createClientLogSetup({
    ipcMain: { handle: (channel, fn) => (handlers[channel] = fn) },
    dialog: {
      showOpenDialog: async () => {
        const file = typeof pick === "function" ? pick() : pick;
        return file ? { canceled: false, filePaths: [file] } : { canceled: true, filePaths: [] };
      },
    },
    getDashboard: () => null,
    fromDashboard: (event) => event === "dashboard",
    loadSettings: () => ({ ...saved }),
    saveSettings: (patch, { weak = false } = {}) => {
      Object.assign(saved, patch);
      calls.saves.push(patch);
      calls.weak.push(weak);
    },
    restartEngine: () => {
      calls.restart += 1;
      return restarted(); // false: o Windows negou encerrar o motor
    },
    send: (channel, payload) => calls.sent.push([channel, payload]),
    env,
    demo,
    detect: detect || (async () => ({ path: null, installs: [] })),
    stat: stat ?? fs.stat,
  });
  return { api, handlers, saved, calls };
}

export { fakeFs, setup, steamLog };
