// Where PoE 2's Client.txt is located: detection only reads the registry and known paths on disk
// (never scans the entire disk or writes to the game folder), and the selected file is validated.
// Both `fs` and `readRegistry` are injectable: the tests (tools/client_log_test.mjs) use a fake disk and registry.
const { execFile } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');

const win = path.win32;
const GAME = 'Path of Exile 2';
const LOG_TAIL = ['logs', 'Client.txt'];
// Accepted log names: the GGG/Steam client's and the Korean client's (Kakao), in the same `logs` folder.
const LOG_NAMES = ['Client.txt', 'KakaoClient.txt'];
const DEFAULT_LOG = 'C:\\Program Files (x86)\\Steam\\steamapps\\common\\Path of Exile 2\\logs\\Client.txt';
const DEFAULT_STEAM = 'C:\\Program Files (x86)\\Steam';
const DETECT_MS = 2500;
const STAT_CONCURRENCY = 3; // only a few concurrent stat calls (libuv has 4 threads): an unavailable drive cannot stall the others
const ROOT_MS = 300; // deadline for each drive root when checking common paths
const REG_MS = 1500;
// Drive letters checked for common paths (A: and B: are skipped because they are floppy drives).
const DRIVES = 'CDEFGHIJKLMNOPQRSTUVWXYZ'.split('').map((letter) => `${letter}:\\`);
// Game folders relative to each drive root: Steam (default folder and libraries) and the GGG client.
const DRIVE_DIRS = [
  ['Program Files (x86)', 'Steam', 'steamapps', 'common', GAME],
  ['Program Files', 'Steam', 'steamapps', 'common', GAME],
  ['Program Files', 'Epic Games', 'PathOfExile2'],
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
// Local drives only (`X:\`): a UNC path (`\\host\share`) from the VDF or registry would make Windows send
// NTLM credentials externally when opening the file.
const isLocalPath = (file) => typeof file === 'string' && /^[A-Za-z]:\\/.test(win.normalize(file));
const localPaths = (list) => (Array.isArray(list) ? list : []).filter(isLocalPath).map((file) => win.normalize(file));

// The name `Client.txt` (or `KakaoClient.txt` for the Korean client) is required. The `logs` folder is only the
// usual location (warn without blocking).
function validateClientLog(file) {
  if (typeof file !== 'string' || !file.trim()) return { ok: false, error: 'name' };
  const name = win.basename(file).toLowerCase();
  if (!LOG_NAMES.some((allowed) => allowed.toLowerCase() === name)) return { ok: false, error: 'name' };
  const folder = win.dirname(file);
  if (win.basename(folder).toLowerCase() !== 'logs') return { ok: true, warning: 'folder' };
  // logs inside "Path of Exile" (without the 2): likely the PoE 1 Client.txt. Warns but accepts it.
  return win.basename(win.dirname(folder)).toLowerCase() === 'path of exile' ? { ok: true, warning: 'game' } : { ok: true };
}

// libraryfolders.vdf: each library has `"path"  "D:\\SteamLibrary"` (escaped backslashes).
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

// Game folders to check, without duplicates, in this order: Steam libraries, GGG installation, common paths.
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

// Libraries from all Steam roots (the root itself counts as a library).
async function steamLibraries(fsApi, roots) {
  const libraries = [];
  for (const root of roots) {
    libraries.push(root);
    try {
      libraries.push(...localPaths(parseLibraryFolders(await fsApi.readFile(win.join(root, 'steamapps', 'libraryfolders.vdf')))));
    } catch {
      // root without libraryfolders.vdf: only the default folder remains
    }
  }
  return libraries;
}

// Runs up to `limit` tasks at a time. Once the deadline passes (`stopped()`), starts no more.
async function pooled(items, limit, task, stopped) {
  const queue = [...items];
  const worker = async () => {
    while (queue.length && !stopped()) await task(queue.shift());
  };
  await Promise.all(Array.from({ length: Math.min(limit, queue.length) }, worker));
}

// Short deadline for the drive root: a drive that fails to respond in time counts as unavailable.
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
    // The game folder exists: only check the alternate name here (avoids doubling stat calls on nonexistent paths).
    const others = LOG_NAMES.filter((name) => name !== LOG_TAIL[1]);
    let any = false;
    for (const name of others) any = (await logAt(win.join(dir, LOG_TAIL[0], name))) || any;
    if (!any) installs.push(dir); // game installed, no log yet
  };
  const registry = (await readRegistry().catch(() => null)) || {};
  const roots = localPaths([...(registry.steam || []), DEFAULT_STEAM]);
  const libraries = await steamLibraries(fsApi, roots);
  // 1) Paths from the registry and VDF directly (without waiting on the other drives).
  const known = gameDirs({ libraries, installs: localPaths(registry.installs), drives: [] });
  await pooled(known, STAT_CONCURRENCY, check, stopped);
  // 2) Common paths, only on drives whose root responded in time.
  const live = [];
  await pooled(drives, STAT_CONCURRENCY, async (drive) => (await driveAlive(fsApi, drive)) && live.push(drive), stopped);
  const seen = new Set(known.map(key));
  const common = gameDirs({ drives: drives.filter((drive) => live.includes(drive)) }).filter((dir) => !seen.has(key(dir)));
  await pooled(common, STAT_CONCURRENCY, check, stopped);
}

// Looks for Client.txt. If multiple files exist, keeps the most recently modified one. `installs`: game folders found without
// Client.txt (the game never ran there). Returns whatever it found before the deadline.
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

// libraryfolders.vdf is only a few KB: a huge file in its place is never read into memory.
const SMALL_FILE_BYTES = 1024 * 1024;
async function readSmallFile(file) {
  const { size } = await fs.promises.stat(file);
  if (size > SMALL_FILE_BYTES) throw new Error('arquivo grande demais');
  return fs.promises.readFile(file, 'utf-8');
}

const nodeFs = { stat: (file) => fs.promises.stat(file), readFile: readSmallFile };

// Windows folder: `windir` is accepted only if it is `X:\Windows`; otherwise use C:\Windows (the environment cannot choose the exe).
function windowsDir(env = process.env) {
  const dir = env.windir || env.WINDIR;
  return typeof dir === 'string' && /^[A-Za-z]:\\Windows$/i.test(dir) ? dir : 'C:\\Windows';
}

// reg.exe only reads. Output: `HKEY_...` (key) and `    Name    REG_SZ    Value` lines.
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

// Steam roots and PoE 2 install folders (uninstall keys with an exact DisplayName).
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
