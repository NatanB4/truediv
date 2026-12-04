// Checks the assembled package before it becomes an installer (electron-builder's `afterPack`): third-party licenses are present, and
// app.asar contains only app files. Anything missing or extra stops the build. Adds the file list to the package (resources/files.txt),
// so the installer knows which files it placed there before deleting a folder (folder.nsh).
const fs = require('node:fs');
const path = require('node:path');
const engineLicenses = require('./engine-licenses.json');
const { languageRegistry } = require('../src/i18n/languages.js');

const OVERLAY = path.join(__dirname, '..');
// Notices are grouped together with the relative paths of the third-party texts preserved.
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
// Electron and Chromium: electron-builder already places their notices at the root of the installed folder.
const ROOT_NOTICES = ['LICENSE.electron.txt', 'LICENSES.chromium.html'];
const ASAR_ROOT = ['dist', 'electron', 'package.json'];

// Files inside app.asar (the header is JSON after 16 bytes).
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
// Package file paths relative to its root.
const filesOf = (out) => walk(out).map((file) => path.relative(out, file).split(path.sep).join('/'));

// Names the installer accepts in each top-level folder (folder.nsh).
function knownNames(level) {
  const text = fs.readFileSync(path.join(__dirname, 'folder.nsh'), 'utf8').replace(/\r\n/g, '\n');
  const { productName } = require('../package.json').build;
  const from = text.indexOf(`If} $R1 == "${level}"\n`, text.indexOf('Function ${UN}truedivOurs'));
  const block = text.slice(from, text.indexOf('${ElseIf}', from));
  return [...block.matchAll(/TRUEDIV_KNOWN "([^"]+)"/g)].map(([, name]) => name.replace('${PRODUCT_FILENAME}', productName));
}

// Files the installer would treat as player files, preventing any future update or uninstall.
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

// One line per file in UTF-16 (what NSIS looks for in memory). The last is a `*`, which cannot appear in a Windows filename:
// without it, the installer knows the list was truncated.
function writeFilesList(out) {
  const lines = filesOf(out).map((file) => `${file.replaceAll('/', '\\')}\r\n`);
  fs.writeFileSync(path.join(out, 'resources', 'files.txt'), `\r\n${lines.join('')}*\r\n`, 'utf16le');
}

function requiredI18nFiles(languages = languageRegistry) {
  return ['src/i18n/core.js', 'src/i18n/index.js', 'src/i18n/languages.js', ...languages.map(({ code }) => `src/i18n/${code}.js`)];
}

function asarProblems(files, languages = languageRegistry) {
  const problems = [];
  const required = ['electron/main.cjs', 'electron/preload.cjs', 'electron/icon.png', 'dist/index.html', ...requiredI18nFiles(languages)];
  const localeDirectories = new Set(languages.map(({ code }) => code));
  const names = new Set(files.map(({ name }) => name));
  for (const { name, entry } of files) {
    const [root, folder, locale, ...rest] = name.split('/');
    const inLocaleDirectory = root === 'src' && folder === 'i18n' && localeDirectories.has(locale) && rest.length > 0 && name.endsWith('.js');
    if (!ASAR_ROOT.includes(root) && !required.includes(name) && !inLocaleDirectory) problems.push(`sobra no app.asar: ${name}`);
    if (entry.unpacked) problems.push(`fora da integridade do app.asar: ${name}`);
  }
  for (const name of required) {
    if (!names.has(name)) problems.push(`falta no app.asar: ${name}`);
  }
  return problems;
}

// Problems in the win-unpacked package. The overlay directory supplies the original licenses.
function packageProblems(out, overlay = OVERLAY) {
  const problems = [];
  for (const [name, source] of Object.entries(LICENSES)) {
    const packed = read(path.join(out, 'resources', 'licenses', name));
    const original = read(path.join(overlay, source));
    if (!packed?.length) problems.push(`falta a licença ${name}`);
    else if (!original || !packed.equals(original)) problems.push(`a licença ${name} difere do arquivo de origem`);
  }
  for (const name of ROOT_NOTICES) if (!read(path.join(out, name))?.length) problems.push(`falta ${name}`);
  problems.push(...asarProblems(asarFiles(path.join(out, 'resources', 'app.asar'))));
  for (const name of unknownFiles(out)) problems.push(`o instalador não conhece ${name} (folder.nsh)`);
  return problems;
}

module.exports = async ({ appOutDir }) => {
  const problems = packageProblems(appOutDir);
  if (problems.length) throw new Error(`Pacote recusado: ${problems.join('; ')}`);
  writeFilesList(appOutDir);
};
Object.assign(module.exports, { LICENSES, asarFiles, asarProblems, knownNames, packageProblems, requiredI18nFiles, writeFilesList });
