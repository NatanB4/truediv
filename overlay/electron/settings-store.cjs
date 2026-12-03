// window.json: posição e modo do overlay, zoom da dashboard e o caminho do Client.txt. Lido uma vez e gravado de forma
// atômica (atomic-file.cjs). Disco cheio ou pasta bloqueada não derrubam o app: o valor vale na memória até fechar.
// `file` é uma função: a pasta de dados só é conhecida depois que o Electron a define.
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
  let unread = null; // o que mudou na memória enquanto o arquivo não podia ser lido
  let weak = {}; // o mesmo, do que o app achou sozinho: cede ao que está no disco

  // { status: 'ok' | 'missing' | 'corrupt' | 'blocked', value }
  function read() {
    let text;
    try {
      text = fs.readFileSync(file(), 'utf-8');
    } catch (error) {
      // Bloqueado agora (antivírus, OneDrive) não é ausente: gravar por cima perderia o que está lá.
      return { status: error.code === 'ENOENT' ? 'missing' : 'blocked', code: error.code };
    }
    try {
      const value = JSON.parse(text.charCodeAt(0) === 0xfeff ? text.slice(1) : text);
      if (isObject(value)) return { status: 'ok', value };
    } catch {
      // cortado no meio ou estragado
    }
    return { status: 'corrupt' };
  }

  // O arquivo estragado fica de lado, com a data: nunca é apagado nem sobrescrito.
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
    // O achado pelo app entra inteiro ou não entra: a origem dele não pode ir parar no que o jogador escolheu.
    const known = found.value ?? {};
    cache = { ...(Object.keys(weak).some((key) => key in known) ? {} : weak), ...known, ...unread };
    [unread, weak] = [null, {}];
    return cache;
  }

  return {
    load: () => ({ ...load() }),
    // Devolve se ficou gravado no disco. `weak`: achado pelo app; com o arquivo ainda sem ler, não vence o que está nele.
    save(patch, { weak: yields = false } = {}) {
      load();
      if (!cache) {
        Object.assign(yields ? weak : unread, patch);
        return false; // ainda sem ler o arquivo: gravar agora apagaria o resto dele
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
