// Onde ficam o motor e os dados. No desenvolvimento, o Python da .venv do repositório, rodando na raiz.
// No app empacotado (instalador), o motor de dentro do pacote (resources/engine, PyInstaller), rodando na
// pasta de dados do usuário (%APPDATA%\TrueDiv): banco, logs e cache nunca ficam na pasta do programa.
const fs = require('node:fs');
const path = require('node:path');

const DATA_FOLDER = 'TrueDiv';
const LOG_MAX_BYTES = 2 * 1024 * 1024;
const LOG_LINE_MAX = 16 * 1024;

// Chamar antes de qualquer uso do userData. Só no app empacotado: o desenvolvimento continua na pasta de
// sempre, e um --user-data-dir explícito (teste, demo) continua valendo.
function useDataFolder(app) {
  if (app.isPackaged && !app.commandLine.hasSwitch('user-data-dir')) {
    app.setPath('userData', path.join(app.getPath('appData'), DATA_FOLDER));
  }
}

// Identidade da pasta no disco, escrita de qualquer jeito (curta, junção, rede, ponto no fim). A que ainda não existe leva a da pasta
// de cima mais próxima que existe, e o resto do caminho.
function placeKey(folder) {
  let at = path.resolve(folder);
  // O Windows ignora o ponto e o espaço no fim de cada nome; o `stat` do Node, não.
  const { root } = path.parse(at);
  if (process.platform === 'win32') at = root + at.slice(root.length).replace(/[. ]+(?=\\|$)/g, '');
  for (let rest = ''; ; rest = path.sep + path.basename(at) + rest, at = path.dirname(at)) {
    const found = fs.statSync(at, { bigint: true, throwIfNoEntry: false });
    if (found) return `${found.dev}-${found.ino}${rest}`.toLowerCase();
    if (at === path.dirname(at)) return (at + rest).toLowerCase();
  }
}

// Sem poder conferir (pasta negada, rede fora), conta como a mesma: o depurador fica fechado.
function samePlace(a, b) {
  try {
    return placeKey(a) === placeKey(b);
  } catch {
    return true;
  }
}

// O depurador do Chromium daria a outro programa local o controle das páginas, com os dados do jogador. No app instalado
// ele só vale com outra pasta de dados (a QA), como o Chrome faz desde a versão 136: um --user-data-dir que aponta para a
// pasta do jogador não conta. Os do Node são fuses.
function ignoreRemoteDebugging(app) {
  if (!app.isPackaged) return;
  const given = app.commandLine.hasSwitch('user-data-dir') && app.commandLine.getSwitchValue('user-data-dir');
  if (given && !samePlace(given, path.join(app.getPath('appData'), DATA_FOLDER))) return;
  for (const name of ['remote-debugging-port', 'remote-debugging-pipe', 'remote-debugging-address']) app.commandLine.removeSwitch(name);
}

// Junção ou nome curto não escondem que é a mesma pasta; a que ainda não existe fica como veio.
function realPath(folder) {
  try {
    return fs.realpathSync.native(folder);
  } catch {
    return folder;
  }
}

// Pasta onde o motor roda e grava (`data`, com os ícones): no desenvolvimento, a raiz do repositório. Também na forma real:
// o Python resolve a unidade mapeada (Z:) para o compartilhamento, e o ícone chega com esse caminho.
function dataFolders(app, root) {
  const folder = app.isPackaged ? app.getPath('userData') : root;
  return [...new Set([folder, realPath(folder)])].map((base) => path.join(base, 'data'));
}

// Mesmo protocolo nos dois casos (JSON por linha no stdin/stdout); só muda o executável e a pasta.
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

// O app empacotado não tem console: o stderr do motor vai para logs\engine.log na pasta de dados
// (rotação em .1 a cada escrita que passaria de 2 MB, F13). No desenvolvimento, continua no console.
function engineLogger(app) {
  if (!app.isPackaged) return (line) => console.error('[engine]', line);
  const file = path.join(app.getPath('userData'), 'logs', 'engine.log');
  let size = null; // null: ainda não se sabe
  // Escrita síncrona: as linhas ficam na ordem em que aconteceram (são poucas: stderr e saídas do motor).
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
      size = null; // disco cheio ou pasta bloqueada: segue sem o log e confere o tamanho de novo na próxima
    }
  };
}

// Uma linha sozinha (pilha enorme, binário no stderr) não enche o arquivo.
function clip(line) {
  return line.length <= LOG_LINE_MAX ? line : `${line.slice(0, LOG_LINE_MAX)}… (cortada: ${line.length} caracteres)`;
}

// O `.1` em uso por outro programa não pode deixar o log crescer sem fim: aí o atual recomeça vazio.
function rotate(file) {
  try {
    fs.renameSync(file, `${file}.1`);
  } catch {
    fs.truncateSync(file, 0);
  }
  return 0;
}

// Linha do stdout do motor -> mensagem do protocolo, ou null. Linha que não faz parse vai para o log sem o conteúdo
// (só o tamanho e se tinha Infinity/NaN), no máximo uma vez por minuto e com a contagem: nunca some calada (C2 do QA).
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

module.exports = { LOG_LINE_MAX, LOG_MAX_BYTES, createLineParser, engineLaunch, dataFolders, engineLogger, ignoreRemoteDebugging, useDataFolder };
