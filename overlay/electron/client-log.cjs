// Onde está o Client.txt do PoE 2: detecção só por leitura do registro e de caminhos conhecidos no disco
// (nunca varre o disco inteiro, nunca escreve na pasta do jogo) e validação do arquivo escolhido.
// Tudo com `fs` e `readRegistry` injetáveis: os testes (tools/client_log_test.mjs) usam um disco e um registro falsos.
const { execFile } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');

const win = path.win32;
const GAME = 'Path of Exile 2';
const LOG_TAIL = ['logs', 'Client.txt'];
// Nomes aceitos do log: o do cliente da GGG/Steam e o do cliente coreano (Kakao), na mesma pasta `logs`.
const LOG_NAMES = ['Client.txt', 'KakaoClient.txt'];
const DEFAULT_LOG = 'C:\\Program Files (x86)\\Steam\\steamapps\\common\\Path of Exile 2\\logs\\Client.txt';
const DEFAULT_STEAM = 'C:\\Program Files (x86)\\Steam';
const DETECT_MS = 2500;
const STAT_CONCURRENCY = 3; // poucos stat ao mesmo tempo (o libuv tem 4 threads): um disco caído não trava os outros
const ROOT_MS = 300; // prazo da raiz de cada disco nos caminhos comuns
const REG_MS = 1500;
// Letras de disco testadas nos caminhos comuns (A: e B: ficam de fora: disquete).
const DRIVES = 'CDEFGHIJKLMNOPQRSTUVWXYZ'.split('').map((letter) => `${letter}:\\`);
// Pastas do jogo relativas à raiz de cada disco: Steam (pasta padrão e bibliotecas) e cliente da GGG.
const DRIVE_DIRS = [
  ['Program Files (x86)', 'Steam', 'steamapps', 'common', GAME],
  ['Program Files', 'Steam', 'steamapps', 'common', GAME],
  ['SteamLibrary', 'steamapps', 'common', GAME],
  ['Steam', 'steamapps', 'common', GAME],
  ['Games', 'SteamLibrary', 'steamapps', 'common', GAME],
  ['Games', 'Steam', 'steamapps', 'common', GAME],
  ['Program Files (x86)', 'Grinding Gear Games', GAME],
  ['Program Files', 'Grinding Gear Games', GAME],
  ['Grinding Gear Games', GAME],
  ['Games', 'Grinding Gear Games', GAME],
  ['Games', GAME],
];

const key = (file) => win.normalize(file).toLowerCase();
// Só disco local (`X:\`): um caminho UNC (`\\host\share`) vindo do VDF ou do registro faria o Windows mandar
// credenciais NTLM para fora ao abrir o arquivo.
const isLocalPath = (file) => typeof file === 'string' && /^[A-Za-z]:\\/.test(win.normalize(file));
const localPaths = (list) => (Array.isArray(list) ? list : []).filter(isLocalPath).map((file) => win.normalize(file));

// Nome `Client.txt` (ou `KakaoClient.txt`, cliente coreano) é obrigatório; a pasta `logs` é só o lugar de
// costume (aviso, não bloqueia).
function validateClientLog(file) {
  if (typeof file !== 'string' || !file.trim()) return { ok: false, error: 'name' };
  const name = win.basename(file).toLowerCase();
  if (!LOG_NAMES.some((allowed) => allowed.toLowerCase() === name)) return { ok: false, error: 'name' };
  const folder = win.dirname(file);
  if (win.basename(folder).toLowerCase() !== 'logs') return { ok: true, warning: 'folder' };
  // logs dentro de "Path of Exile" (sem o 2): provavelmente o Client.txt do PoE 1. Avisa, mas aceita.
  return win.basename(win.dirname(folder)).toLowerCase() === 'path of exile' ? { ok: true, warning: 'game' } : { ok: true };
}

// libraryfolders.vdf: cada biblioteca tem `"path"  "D:\\SteamLibrary"` (barras escapadas).
function parseLibraryFolders(text) {
  const paths = [];
  for (const match of String(text || '').matchAll(/"path"\s+"((?:[^"\\]|\\.)*)"/gi)) {
    paths.push(match[1].replace(/\\(.)/g, '$1'));
  }
  return paths;
}

function gameLog(dir) {
  return win.join(dir, ...LOG_TAIL);
}

// Pastas do jogo a conferir, sem repetição, na ordem: bibliotecas da Steam, instalação da GGG, caminhos comuns.
function gameDirs({ libraries = [], installs = [], drives = DRIVES }) {
  const dirs = [
    ...libraries.map((library) => win.join(library, 'steamapps', 'common', GAME)),
    ...installs,
    ...drives.flatMap((drive) => DRIVE_DIRS.map((parts) => win.join(drive, ...parts))),
  ];
  const seen = new Set();
  return dirs.filter((dir) => {
    const id = key(dir);
    if (!dir || seen.has(id)) return false;
    seen.add(id);
    return true;
  });
}

async function statOrNull(fsApi, file) {
  try {
    return await fsApi.stat(file);
  } catch {
    return null;
  }
}

// Bibliotecas de todas as raízes da Steam (a própria raiz conta como biblioteca).
async function steamLibraries(fsApi, roots) {
  const libraries = [];
  for (const root of roots) {
    libraries.push(root);
    try {
      libraries.push(...localPaths(parseLibraryFolders(await fsApi.readFile(win.join(root, 'steamapps', 'libraryfolders.vdf')))));
    } catch {
      // raiz sem libraryfolders.vdf: fica só a pasta padrão
    }
  }
  return libraries;
}

// Roda as tarefas com no máximo `limit` ao mesmo tempo; depois do prazo (`stopped()`), não começa outras.
async function pooled(items, limit, task, stopped) {
  const queue = [...items];
  const worker = async () => {
    while (queue.length && !stopped()) await task(queue.shift());
  };
  await Promise.all(Array.from({ length: Math.min(limit, queue.length) }, worker));
}

// Raiz do disco com prazo curto: a que não responde a tempo conta como disco fora.
async function driveAlive(fsApi, drive) {
  let timer;
  const late = new Promise((resolve) => (timer = setTimeout(() => resolve(null), ROOT_MS)));
  const stat = await Promise.race([statOrNull(fsApi, drive), late]);
  clearTimeout(timer);
  return Boolean(stat);
}

async function scan({ fsApi, readRegistry, drives, found, installs, stopped }) {
  const logAt = async (file) => {
    const stat = await statOrNull(fsApi, file);
    if (!stat?.isFile() || !validateClientLog(file).ok) return false;
    found.push({ path: file, mtimeMs: stat.mtimeMs, size: stat.size });
    return true;
  };
  const check = async (dir) => {
    if (await logAt(gameLog(dir))) return;
    if (!(await statOrNull(fsApi, dir))?.isDirectory()) return;
    // Pasta do jogo existe: o outro nome só é conferido aqui (não dobra os stat nos caminhos que não existem).
    const others = LOG_NAMES.filter((name) => name !== LOG_TAIL[1]);
    let any = false;
    for (const name of others) any = (await logAt(win.join(dir, LOG_TAIL[0], name))) || any;
    if (!any) installs.push(dir); // jogo instalado, ainda sem log
  };
  const registry = (await readRegistry().catch(() => null)) || {};
  const roots = localPaths([...(registry.steam || []), DEFAULT_STEAM]);
  const libraries = await steamLibraries(fsApi, roots);
  // 1) O que o registro e o VDF apontam, direto (sem depender dos outros discos).
  const known = gameDirs({ libraries, installs: localPaths(registry.installs), drives: [] });
  await pooled(known, STAT_CONCURRENCY, check, stopped);
  // 2) Caminhos comuns, só nos discos cuja raiz respondeu a tempo.
  const live = [];
  await pooled(drives, STAT_CONCURRENCY, async (drive) => (await driveAlive(fsApi, drive)) && live.push(drive), stopped);
  const seen = new Set(known.map(key));
  const common = gameDirs({ drives: drives.filter((drive) => live.includes(drive)) }).filter((dir) => !seen.has(key(dir)));
  await pooled(common, STAT_CONCURRENCY, check, stopped);
}

// Procura o Client.txt. Mais de um: fica o modificado por último. `installs`: pastas do jogo achadas sem o
// Client.txt (o jogo nunca rodou ali). Passado o prazo, devolve o que achou até então.
async function detectClientLog({ fs: fsApi = nodeFs, readRegistry = readWindowsRegistry, drives = DRIVES, timeoutMs = DETECT_MS } = {}) {
  const found = [];
  const installs = [];
  let timer;
  let late = false;
  const deadline = new Promise((resolve) => (timer = setTimeout(() => resolve((late = true)), timeoutMs)));
  const timedOut = await Promise.race([scan({ fsApi, readRegistry, drives, found, installs, stopped: () => late }).then(() => false), deadline]);
  clearTimeout(timer);
  const best = [...found].sort((a, b) => b.mtimeMs - a.mtimeMs)[0] || null;
  return { path: best?.path || null, candidates: found.map((item) => item.path), installs: [...installs], timedOut };
}

// O libraryfolders.vdf tem poucos KB: um arquivo enorme no lugar dele não é lido para a memória.
const SMALL_FILE_BYTES = 1024 * 1024;
async function readSmallFile(file) {
  const { size } = await fs.promises.stat(file);
  if (size > SMALL_FILE_BYTES) throw new Error('arquivo grande demais');
  return fs.promises.readFile(file, 'utf-8');
}

const nodeFs = { stat: (file) => fs.promises.stat(file), readFile: readSmallFile };

// Pasta do Windows: o `windir` só vale se for `X:\Windows`; senão, C:\Windows (o ambiente não escolhe o exe).
function windowsDir(env = process.env) {
  const dir = env.windir || env.WINDIR;
  return typeof dir === 'string' && /^[A-Za-z]:\\Windows$/i.test(dir) ? dir : 'C:\\Windows';
}

// reg.exe só lê. Saída: linhas `HKEY_...` (chave) e `    Nome    REG_SZ    Valor`.
function regQuery(args, run = execFile) {
  const reg = win.join(windowsDir(), 'System32', 'reg.exe');
  return new Promise((resolve) => {
    run(reg, ['query', ...args], { windowsHide: true, timeout: REG_MS, maxBuffer: 1024 * 1024 }, (error, stdout) => resolve(error ? '' : String(stdout)));
  });
}

function regValues(output, name) {
  const values = [];
  for (const line of output.split(/\r?\n/)) {
    const match = line.match(/^\s+(\S.*?)\s+REG_(?:EXPAND_)?SZ\s+(.*)$/);
    if (match && match[1].toLowerCase() === name.toLowerCase() && match[2].trim()) values.push(match[2].trim());
  }
  return values;
}

function regKeys(output) {
  return output
    .split(/\r?\n/)
    .filter((line) => line.startsWith('HKEY_'))
    .map((line) => line.trim());
}

const UNINSTALL = [
  'HKLM\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall',
  'HKLM\\SOFTWARE\\WOW6432Node\\Microsoft\\Windows\\CurrentVersion\\Uninstall',
  'HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall',
];

// Raízes da Steam e pastas de instalação do PoE 2 (chaves de desinstalação com DisplayName exato).
async function readWindowsRegistry(run = execFile) {
  if (process.platform !== 'win32' && run === execFile) return { steam: [], installs: [] };
  const query = (args) => regQuery(args, run);
  const [user, machine, ...uninstall] = await Promise.all([
    query(['HKCU\\Software\\Valve\\Steam', '/v', 'SteamPath']),
    query(['HKLM\\SOFTWARE\\WOW6432Node\\Valve\\Steam', '/v', 'InstallPath']),
    ...UNINSTALL.map((root) => query([root, '/s', '/f', GAME, '/d', '/e'])),
  ]);
  const keys = uninstall.flatMap(regKeys);
  const locations = await Promise.all(keys.map((entry) => query([entry, '/v', 'InstallLocation'])));
  return {
    steam: [...regValues(machine, 'InstallPath'), ...regValues(user, 'SteamPath')],
    installs: locations.flatMap((output) => regValues(output, 'InstallLocation')),
  };
}

module.exports = {
  DEFAULT_LOG,
  DRIVES,
  detectClientLog,
  gameDirs,
  isLocalPath,
  parseLibraryFolders,
  readSmallFile,
  readWindowsRegistry,
  regKeys,
  regValues,
  samePath: (a, b) => Boolean(a && b) && key(a) === key(b),
  validateClientLog,
  windowsDir,
};
