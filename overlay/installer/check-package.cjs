// Confere o pacote montado antes de virar instalador (`afterPack` do electron-builder): as licenças de terceiros estão lá, e no
// app.asar só entra o que é do app. O que faltar ou sobrar para o build. Põe no pacote a lista dos arquivos (resources/files.txt), com
// que o instalador sabe, antes de apagar uma pasta, o que foi ele que pôs (folder.nsh).
const fs = require('node:fs');
const path = require('node:path');
const engineLicenses = require('./engine-licenses.json');

const OVERLAY = path.join(__dirname, '..');
// Os avisos ficam juntos, com os caminhos relativos dos textos de terceiros preservados.
const LICENSES = {
  LICENSE: '../LICENSE',
  'LICENSE-EXCEPTION': '../LICENSE-EXCEPTION',
  'THIRD_PARTY.md': 'THIRD_PARTY.md',
  'src/assets/fonts/GEIST-OFL.txt': 'src/assets/fonts/GEIST-OFL.txt',
  'src/assets/icons/pixel/LICENSE.txt': 'src/assets/icons/pixel/LICENSE.txt',
  'ffmpeg/NOTICE.txt': 'licenses/ffmpeg/NOTICE.txt',
  'mobilenetv2/LICENSE': 'licenses/mobilenetv2/LICENSE',
  'mobilenetv2/NOTICE.txt': 'licenses/mobilenetv2/NOTICE.txt',
  ...Object.fromEntries(Object.keys(engineLicenses).map((name) => [`engine/${name}`, `../build/licenses/engine/${name}`])),
};
// O Electron e o Chromium: o electron-builder já põe os avisos deles na raiz da pasta instalada.
const ROOT_NOTICES = ['LICENSE.electron.txt', 'LICENSES.chromium.html'];
const ASAR_ROOT = ['dist', 'electron', 'package.json'];

// Arquivos de dentro do app.asar (o cabeçalho é um JSON depois de 16 bytes).
function asarFiles(file) {
  const fd = fs.openSync(file, 'r');
  try {
    const sizes = Buffer.alloc(16);
    fs.readSync(fd, sizes, 0, 16, 0);
    const text = Buffer.alloc(sizes.readUInt32LE(12));
    fs.readSync(fd, text, 0, text.length, 16);
    const walk = (node, prefix) =>
      Object.entries(node.files).flatMap(([name, entry]) => (entry.files ? walk(entry, `${prefix}${name}/`) : [{ name: prefix + name, entry }]));
    return walk(JSON.parse(text.toString('utf8')), '');
  } finally {
    fs.closeSync(fd);
  }
}

function read(file) {
  try {
    return fs.readFileSync(file);
  } catch {
    return null;
  }
}

const walk = (folder) =>
  fs.readdirSync(folder, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(folder, entry.name);
    return entry.isDirectory() ? walk(full) : [full];
  });
// Caminhos dos arquivos do pacote, a partir da raiz dele.
const filesOf = (out) => walk(out).map((file) => path.relative(out, file).split(path.sep).join('/'));

// Os nomes que o instalador aceita em cada pasta de cima (folder.nsh).
function knownNames(level) {
  const text = fs.readFileSync(path.join(__dirname, 'folder.nsh'), 'utf8').replace(/\r\n/g, '\n');
  const { productName } = require('../package.json').build;
  const from = text.indexOf(`If} $R1 == "${level}"\n`, text.indexOf('Function ${UN}truedivOurs'));
  const block = text.slice(from, text.indexOf('${ElseIf}', from));
  return [...block.matchAll(/TRUEDIV_KNOWN "([^"]+)"/g)].map(([, name]) => name.replace('${PRODUCT_FILENAME}', productName));
}

// O que o instalador tomaria por arquivo do jogador, e então nunca mais atualizaria nem desinstalaria.
function unknownFiles(out) {
  const known = Object.fromEntries(['root', 'resources', 'engine'].map((level) => [level, knownNames(level)]));
  const data = /(^truediv\.db|\.db|-wal|-shm|^window\.json|^client\.txt)$|^truediv\.db/i;
  return filesOf(out).filter((file) => {
    const parts = file.split('/');
    const name = parts.at(-1);
    if (parts.length === 1) return !/\.(dll|pak)$/.test(name) && !known.root.includes(name);
    if (parts[0] === 'locales') return parts.length > 2 || !name.endsWith('.pak');
    if (parts[0] !== 'resources') return true;
    if (parts.length === 2) return !known.resources.includes(name);
    if (parts[1] === 'engine' && parts.length === 3) return !known.engine.includes(name);
    return !(parts[1] === 'licenses' || (parts[1] === 'engine' && parts[2] === '_internal')) || data.test(name);
  });
}

// Uma linha por arquivo, em UTF-16 (o que o NSIS procura na memória). A última é um `*`, que nenhum arquivo do Windows pode ter no nome:
// sem ela, o instalador sabe que a lista ficou cortada.
function writeFilesList(out) {
  const lines = filesOf(out).map((file) => `${file.replaceAll('/', '\\')}\r\n`);
  fs.writeFileSync(path.join(out, 'resources', 'files.txt'), `\r\n${lines.join('')}*\r\n`, 'utf16le');
}

// Problemas do pacote em `out` (a pasta win-unpacked). `overlay`: de onde as licenças saíram.
function packageProblems(out, overlay = OVERLAY) {
  const problems = [];
  for (const [name, source] of Object.entries(LICENSES)) {
    const packed = read(path.join(out, 'resources', 'licenses', name));
    const original = read(path.join(overlay, source));
    if (!packed?.length) problems.push(`falta a licença ${name}`);
    else if (!original || !packed.equals(original)) problems.push(`a licença ${name} difere do arquivo de origem`);
  }
  for (const name of ROOT_NOTICES) if (!read(path.join(out, name))?.length) problems.push(`falta ${name}`);
  const files = asarFiles(path.join(out, 'resources', 'app.asar'));
  for (const { name, entry } of files) {
    if (!ASAR_ROOT.includes(name.split('/')[0]) && !path.posix.matchesGlob(name, 'src/i18n/**/*.js')) problems.push(`sobra no app.asar: ${name}`);
    if (entry.unpacked) problems.push(`fora da integridade do app.asar: ${name}`);
  }
  for (const name of [
    'electron/main.cjs',
    'electron/preload.cjs',
    'electron/icon.png',
    'dist/index.html',
    'src/i18n/core.js',
    'src/i18n/pt-BR.js',
    'src/i18n/en.js',
    'src/i18n/ja.js',
  ]) {
    if (!files.some((file) => file.name === name)) problems.push(`falta no app.asar: ${name}`);
  }
  for (const name of unknownFiles(out)) problems.push(`o instalador não conhece ${name} (folder.nsh)`);
  return problems;
}

module.exports = async ({ appOutDir }) => {
  const problems = packageProblems(appOutDir);
  if (problems.length) throw new Error(`Pacote recusado: ${problems.join('; ')}`);
  writeFilesList(appOutDir);
};
Object.assign(module.exports, { LICENSES, asarFiles, knownNames, packageProblems, writeFilesList });
