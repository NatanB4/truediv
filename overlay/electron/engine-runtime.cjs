// Where the engine and data live. In development, use Python from the repository's .venv, running at the root.
// In the packaged app (installer), use the bundled engine (resources/engine, PyInstaller), running in the
// user's data folder (%APPDATA%\TrueDiv): the database, logs, and cache never go in the program folder.
const fs = require('node:fs');
const path = require('node:path');

const DATA_FOLDER = 'TrueDiv';
const LOG_MAX_BYTES = 2 * 1024 * 1024;
const LOG_LINE_MAX = 16 * 1024;

function defaultDataFolder(app) {
  const configured = process.env.TRUEDIV_USER_DATA_DIR;
  return configured && path.isAbsolute(configured) ? configured : path.join(app.getPath('appData'), DATA_FOLDER);
}

// Call before any use of userData. Only in the packaged app: development stays in its usual folder, and an explicit
// --user-data-dir (test, demo) still takes precedence.
function useDataFolder(app) {
  if (app.isPackaged && !app.commandLine.hasSwitch('user-data-dir')) {
    app.setPath('userData', defaultDataFolder(app));
  }
}

// Identity of the folder on disk regardless of how it is written (short name, junction, network path, trailing dot). A folder that does
// not yet exist uses the nearest existing ancestor's identity plus the remainder of the path.
function placeKey(folder) {
  let at = path.resolve(folder);
  // Windows ignores trailing dots and spaces in each name, but Node's `stat` does not.
  const { root } = path.parse(at);
  if (process.platform === 'win32') at = root + at.slice(root.length).replace(/[. ]+(?=\\|$)/g, '');
  for (let rest = ''; ; rest = path.sep + path.basename(at) + rest, at = path.dirname(at)) {
    const found = fs.statSync(at, { bigint: true, throwIfNoEntry: false });
    if (found) return `${found.dev}-${found.ino}${rest}`.toLowerCase();
    if (at === path.dirname(at)) return (at + rest).toLowerCase();
  }
}

// If the path cannot be checked (folder denied, network unavailable), treat it as the same folder and leave debugging disabled.
function samePlace(a, b) {
  try {
    return placeKey(a) === placeKey(b);
  } catch {
    return true;
  }
}

// The Chromium debugger would let another local program control the pages and access the player's data. In the installed app it only
// works with a separate data folder (the QA one), as Chrome has done since version 136: a --user-data-dir pointing to the player's
// folder does not count. The Node debuggers are controlled by fuses.
function ignoreRemoteDebugging(app) {
  if (!app.isPackaged) return;
  const given = app.commandLine.hasSwitch('user-data-dir') && app.commandLine.getSwitchValue('user-data-dir');
  if (given && !samePlace(given, defaultDataFolder(app))) return;
  for (const name of ['remote-debugging-port', 'remote-debugging-pipe', 'remote-debugging-address']) app.commandLine.removeSwitch(name);
}

// A junction or short name does not hide that it is the same folder; a folder that does not exist yet is kept as supplied.
function realPath(folder) {
  try {
    return fs.realpathSync.native(folder);
  } catch {
    return folder;
  }
}

// Folder where the engine runs and writes (`data`, including icons): in development, the repository root. Also in its resolved form:
// Python resolves the mapped drive (Z:) to the network share, and the icon comes with that path.
function dataFolders(app, root) {
  const folder = app.isPackaged ? app.getPath('userData') : root;
  return [...new Set([folder, realPath(folder)])].map((base) => path.join(base, 'data'));
}

// The protocol is the same in both cases (one JSON object per line on stdin/stdout); only the executable and folder differ.
function engineLaunch(app, { root, demo, clientLog }) {
  if (!app.isPackaged) {
    const args = demo ? ['-u', '-m', 'truediv.demo'] : ['-u', '-m', 'truediv.engine', clientLog, '--json'];
    return { command: path.join(root, '.venv', 'Scripts', 'python.exe'), args, cwd: root };
  }
  const cwd = app.getPath('userData');
  fs.mkdirSync(cwd, { recursive: true });
  const args = demo ? ['demo'] : ['engine', clientLog, '--json'];
  return { command: path.join(process.resourcesPath, 'engine', 'truediv-engine.exe'), args, cwd };
}

function recoveryLaunch(app, root, action) {
  const spec = engineLaunch(app, { root });
  const db = path.join(spec.cwd, 'data', 'truediv.db');
  const args = app.isPackaged ? [action, '--db', db] : ['-u', '-m', 'truediv.db_recovery', '--db', db, action === 'new-db' ? 'new' : 'restore'];
  return { ...spec, args };
}

// The packaged app has no console: engine stderr goes to logs\engine.log in the data folder
// (rotate to .1 before each write that would exceed 2 MB, F13). In development, it still goes to the console.
function engineLogger(app) {
  if (!app.isPackaged) return (line) => console.error('[engine]', line);
  const file = path.join(app.getPath('userData'), 'logs', 'engine.log');
  let size = null; // null: still unknown
  // Synchronous writes keep lines in the order they occurred (there are few: stderr and engine exits).
  return (line) => {
    const entry = `${new Date().toISOString()} ${clip(String(line))}\n`;
    const bytes = Buffer.byteLength(entry);
    try {
      if (size === null) {
        fs.mkdirSync(path.dirname(file), { recursive: true });
        size = fs.statSync(file, { throwIfNoEntry: false })?.size ?? 0;
      }
      if (size > 0 && size + bytes > LOG_MAX_BYTES) size = rotate(file);
      fs.appendFileSync(file, entry);
      size += bytes;
    } catch {
      size = null; // full disk or blocked folder: proceed without logging and recheck the size next time
    }
  };
}

// A single line (huge stack trace or binary data on stderr) cannot fill the file.
function clip(line) {
  return line.length <= LOG_LINE_MAX ? line : `${line.slice(0, LOG_LINE_MAX)}… (cortada: ${line.length} caracteres)`;
}

// If another program has `.1` open, the log must still be bounded: start the current log again from empty.
function rotate(file) {
  try {
    fs.renameSync(file, `${file}.1`);
  } catch {
    fs.truncateSync(file, 0);
  }
  return 0;
}

// Engine stdout line -> protocol message, or null. Log a line that fails to parse without its contents
// (just its size and whether it contained Infinity/NaN), at most once per minute and with a count: never drop it silently (QA C2).
function createLineParser(log, now = Date.now) {
  let refused = 0;
  let loggedAt = -Infinity;
  return (line) => {
    try {
      return JSON.parse(line);
    } catch {
      refused += 1;
      if (now() - loggedAt >= 60000) {
        loggedAt = now();
        const hint = /(?:Infinity|NaN)/.test(line) ? ', com Infinity ou NaN' : '';
        log(`Linha do motor fora do protocolo descartada (${line.length} caracteres${hint}; ${refused} desde o último aviso).`);
        refused = 0;
      }
      return null;
    }
  };
}

module.exports = {
  LOG_LINE_MAX,
  LOG_MAX_BYTES,
  createLineParser,
  engineLaunch,
  recoveryLaunch,
  dataFolders,
  engineLogger,
  ignoreRemoteDebugging,
  useDataFolder,
};
