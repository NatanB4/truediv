// window.json: overlay position and mode, dashboard zoom, and the Client.txt path. Read once and written
// atomically (atomic-file.cjs). A full disk or blocked folder does not crash the app: the in-memory value applies until close.
// `file` is a function: the data folder is only known once Electron sets it.
const realFs = require('node:fs');
const path = require('node:path');
const { writeFileAtomic } = require('./atomic-file.cjs');

function writeSettings(file, text) {
  realFs.mkdirSync(path.dirname(file), { recursive: true });
  writeFileAtomic(file, text);
}

const isObject = (value) => value !== null && typeof value === 'object' && !Array.isArray(value);

function createSettingsStore({ file, log = () => {}, fs = realFs, now = () => new Date(), write = writeSettings }) {
  let cache = null;
  let unread = null; // what changed in memory while the file could not be read
  let weak = {}; // the same for what the app found automatically: yields to what is on disk

  // { status: 'ok' | 'missing' | 'corrupt' | 'blocked', value }
  function read() {
    let text;
    try {
      text = fs.readFileSync(file(), 'utf-8');
    } catch (error) {
      // Currently blocked (antivirus, OneDrive) differs from missing: overwriting would lose what is already there.
      return { status: error.code === 'ENOENT' ? 'missing' : 'blocked', code: error.code };
    }
    try {
      const value = JSON.parse(text.charCodeAt(0) === 0xfeff ? text.slice(1) : text);
      if (isObject(value)) return { status: 'ok', value };
    } catch {
      // truncated or corrupt
    }
    return { status: 'corrupt' };
  }

  // The corrupt file is set aside with a date, never deleted or overwritten.
  function setAside() {
    const stamp = now()
      .toISOString()
      .replace(/[-:]/g, '')
      .replace(/\.\d+Z$/, 'Z');
    try {
      fs.renameSync(file(), `${file()}.corrupt-${stamp}`);
      log('window.json não abre: foi guardado de lado e o app começa com os ajustes padrão.');
      return true;
    } catch (error) {
      log(`window.json não abre e não pôde ser guardado de lado: ${error.code}`);
      return false;
    }
  }

  function load() {
    if (cache) return cache;
    const found = read();
    if (found.status === 'blocked' && !unread) log(`window.json não pôde ser lido agora: ${found.code}`);
    if (found.status === 'blocked' || (found.status === 'corrupt' && !setAside())) return { ...weak, ...(unread = unread ?? {}) };
    // Accept everything the app found or none of it: the source of what it found cannot be assigned to the player's choice.
    const known = found.value ?? {};
    cache = { ...(Object.keys(weak).some((key) => key in known) ? {} : weak), ...known, ...unread };
    [unread, weak] = [null, {}];
    return cache;
  }

  return {
    load: () => ({ ...load() }),
    // Return whether it was written to disk. `weak`: found by the app; if the file is still unread, its contents take precedence.
    save(patch, { weak: yields = false } = {}) {
      load();
      if (!cache) {
        Object.assign(yields ? weak : unread, patch);
        return false; // the file is still unread: writing now would wipe the rest of it
      }
      Object.assign(cache, patch);
      try {
        write(file(), JSON.stringify(cache, null, 2));
        return true;
      } catch (error) {
        log(`window.json não foi gravado: ${error.code ?? error.message}`);
        return false;
      }
    },
  };
}

module.exports = { createSettingsStore };
