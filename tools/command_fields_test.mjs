// Everything the pages send to the main process and engine goes through a rule, and anything with no rule is rejected:
// commands (overlay/electron/engine-commands.cjs), channels (ipc-guard.cjs), and what happens to a command the engine does not
// receive (engine-mailbox.cjs). Run: node --test tools/command_fields_test.mjs
import assert from 'node:assert/strict';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { createRequire } from 'node:module';
import { join } from 'node:path';
import { test } from 'node:test';
import './command_contract_checks.mjs'; // command by command, field by field
import './engine_mailbox_checks.mjs'; // also tests what happens to a command the engine does not receive
import { pathToFileURL } from 'node:url';

const ROOT = new URL('..', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1');
const require = createRequire(import.meta.url);
const { COMMANDS, MAX_COMMAND_BYTES, NEVER_FROM_PAGE, tooBig, checkCommand } = require('../overlay/electron/engine-commands.cjs');
const { CHANNELS, createIpcGuard, createRefusalLog, isPage, pageUrl } = require('../overlay/electron/ipc-guard.cjs');

const read = (path) => readFileSync(join(ROOT, path), 'utf8');

function files(dir, ext) {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return files(path, ext);
    return ext.some((e) => name.endsWith(e)) ? [path] : [];
  });
}

// Literal UI commands: api.command('x'), send('x'), emit('command' | 'session' | 'backup', 'x'), { cmd: 'x' }.
function sentByInterface() {
  const found = new Map();
  const patterns = [/\bcommand\(\s*'(\w+)'/g, /\bsend\(\s*'(\w+)'/g, /emit\('(?:command|session|backup)',\s*'(\w+)'/g, /\bcmd: '(\w+)'/g];
  for (const path of files(join(ROOT, 'overlay/src'), ['.vue', '.js'])) {
    const text = readFileSync(path, 'utf8');
    for (const pattern of patterns) for (const [, cmd] of text.matchAll(pattern)) found.set(cmd, path);
  }
  return found;
}

// Undo command that the engine includes ready to use in the notice ({"cmd": ...}) and the dashboard resends.
function undoFromEngine() {
  const found = new Map();
  for (const path of files(join(ROOT, 'truediv'), ['.py'])) {
    for (const [, cmd] of readFileSync(path, 'utf8').matchAll(/"cmd": "(\w+)"/g)) if (cmd !== 'quit') found.set(cmd, path);
  }
  return found;
}

// Every command that the engine handles: the lists `*COMMANDS = {...}`, `COMMAND = "x"`, and `command == "x"` comparisons.
function knownByEngine() {
  const found = new Set();
  for (const path of files(join(ROOT, 'truediv'), ['.py'])) {
    const text = readFileSync(path, 'utf8');
    for (const [, body] of text.matchAll(/^(?:[A-Z]+_)?COMMANDS = \{([^}]*)\}/gm)) for (const [, cmd] of body.matchAll(/"(\w+)"/g)) found.add(cmd);
    for (const [, cmd] of text.matchAll(/^COMMAND = "(\w+)"/gm)) found.add(cmd);
    if (path.includes('engine')) for (const [, cmd] of text.matchAll(/\bcommand == "(\w+)"/g)) found.add(cmd);
  }
  return found;
}

// ---------- Engine commands ----------

test('todo comando que a interface manda tem regra', () => {
  const missing = [...sentByInterface()].filter(([cmd]) => !(cmd in COMMANDS)).map(([cmd, path]) => `${cmd} (${path})`);
  assert.deepEqual(missing, []);
});

test('todo desfazer que o motor manda pronto tem regra', () => {
  const missing = [...undoFromEngine()].filter(([cmd]) => !(cmd in COMMANDS)).map(([cmd, path]) => `${cmd} (${path})`);
  assert.deepEqual(missing, []);
});

test('TODO comando que o motor atende tem regra ou está na lista dos que nunca vêm de uma página (F18)', () => {
  const known = [...knownByEngine()];
  assert.ok(known.length > 40, `a busca no motor achou só ${known.length}`);
  for (const must of ['session_delete', 'captures_clear', 'map_drops', 'refresh_prices', 'quit', 'reset', 'state']) assert.ok(known.includes(must), must);
  assert.deepEqual(
    known.filter((cmd) => !(cmd in COMMANDS) && !NEVER_FROM_PAGE.includes(cmd)),
    [],
  );
  assert.deepEqual(
    Object.keys(COMMANDS).filter((cmd) => !known.includes(cmd)),
    [],
    'regra de comando que o motor não atende',
  );
});

test('cada regra diz as janelas, os campos e se muda dado; o que muda ou apaga só sai da dashboard (F18)', () => {
  for (const [cmd, rule] of Object.entries(COMMANDS)) {
    assert.ok(rule.from.length && rule.from.every((name) => ['overlay', 'dashboard'].includes(name)), cmd);
    assert.ok(Array.isArray(rule.fields), cmd);
    assert.equal(typeof rule.changes, 'boolean', cmd);
    if (rule.changes) assert.deepEqual(rule.from, ['dashboard'], cmd);
    assert.equal(checkCommand('dashboard', cmd, {}).ok, true, cmd);
    for (const name of [null, undefined, 'outra', 'constructor']) assert.equal(checkCommand(name, cmd, {}).ok, false, `${cmd} de ${name}`);
  }
  const overlay = Object.keys(COMMANDS).filter((cmd) => checkCommand('overlay', cmd, {}).ok);
  assert.deepEqual(overlay, ['state'], 'o overlay só pede o estado');
});

test('o que apaga ou restaura está marcado como mudança: um "read" por engano abriria a porta', () => {
  const reads = Object.keys(COMMANDS).filter((cmd) => !COMMANDS[cmd].changes);
  assert.deepEqual(
    reads.filter((cmd) => /delete|clear|restore|_set$|_new$|rename|activate|exclude|dismiss|save|choice|reset|identify|label|forget$/.test(cmd)),
    [],
  );
  for (const cmd of ['session_delete', 'captures_clear', 'backup_restore', 'session_new', 'profile_delete', 'data_retention_set']) {
    assert.equal(COMMANDS[cmd].changes, true, cmd);
  }
});

test('o reset antigo, o quit e o support_bundle não passam de janela nenhuma (F17)', () => {
  for (const cmd of NEVER_FROM_PAGE) for (const from of ['overlay', 'dashboard']) assert.equal(checkCommand(from, cmd, { path: 'x' }).ok, false, cmd);
  assert.ok(NEVER_FROM_PAGE.includes('reset'));
  assert.ok(!sentByInterface().has('reset'));
});

test('nome de comando que não é texto, ou que é herdado do Object, é recusado sem lançar', () => {
  for (const cmd of ['constructor', '__proto__', 'toString', 'hasOwnProperty', ['state'], { toString: () => 'state' }, 1, null, undefined, '']) {
    assert.equal(checkCommand('dashboard', cmd, {}).ok, false, String(cmd?.constructor?.name));
  }
});

test('campos: só os da regra, e dados que não são objeto não derrubam o processo principal', () => {
  assert.deepEqual(checkCommand('dashboard', 'session_delete', { id: 3, confirm: true, protected: true, mark: 'm', path: 'C:/x' }).message, {
    cmd: 'session_delete',
    id: 3,
    confirm: true,
    protected: true,
    mark: 'm',
  });
  for (const extra of ['texto', 5, true, null, undefined, Symbol('x'), () => {}]) {
    assert.deepEqual(checkCommand('dashboard', 'session_activate', extra).message, { cmd: 'session_activate' });
  }
  assert.equal('cmd' in { ...checkCommand('dashboard', 'session_new', { cmd: 'quit', name: 'x' }).message }, true);
  assert.equal(checkCommand('dashboard', 'session_new', { cmd: 'quit', name: 'x' }).message.cmd, 'session_new');
  assert.equal(checkCommand('dashboard', 'session_rename', Object.create({ name: 'herdado' })).message.name, undefined);
});

test('valores de escopo: fora do conhecido, o campo some ou vira o padrão', () => {
  const sent = (cmd, extra) => checkCommand('dashboard', cmd, extra).message;
  assert.deepEqual(sent('history', { range: 'ano', session: 'x' }), { cmd: 'history', range: 'today' });
  assert.deepEqual(sent('history', { range: 'week', session: 'all' }), { cmd: 'history', range: 'week', session: 'all' });
  assert.deepEqual(sent('map_drops', { session: 2.5, league: '  ' }), { cmd: 'map_drops', range: 'all' });
  assert.deepEqual(sent('catalog', { scope: 'tudo' }), { cmd: 'catalog' });
  assert.deepEqual(sent('catalog', { scope: 'label' }), { cmd: 'catalog', scope: 'label' });
  assert.deepEqual(sent('league_set', { league: 'L'.repeat(101), include_session: 'sim' }), { cmd: 'league_set' });
  assert.deepEqual(sent('league_set', { league: 'Runes', include_session: true }), { cmd: 'league_set', league: 'Runes', include_session: true });
});

test('tamanho: o comando acima do limite não chega ao motor e quem mandou recebe o erro; o limite cabe no do motor', () => {
  const [, shift] = read('truediv/engine_loop.py').match(/^MAX_LINE_BYTES = 1 << (\d+)/m);
  assert.ok(MAX_COMMAND_BYTES < 2 ** Number(shift), 'o motor descartaria calado uma linha que passou daqui');
  const room = MAX_COMMAND_BYTES - Buffer.byteLength('{"cmd":"session_new","name":""}\n');
  assert.equal(checkCommand('dashboard', 'session_new', { name: 'a'.repeat(room) }).ok, true, 'no limite');
  assert.deepEqual(checkCommand('dashboard', 'session_new', { name: 'a'.repeat(room + 1) }), { ok: false, reason: 'session_new grande demais', error: tooBig() });
  assert.equal(checkCommand('dashboard', 'session_new', { name: 'é'.repeat(room / 2 + 1) }).ok, false, 'conta bytes, não letras');
  // Too deeply nested or not JSON: reject without throwing.
  const loop = {};
  loop.self = loop;
  for (const profile of [10n, loop]) assert.equal(checkCommand('dashboard', 'profile_save', { profile }).ok, false);
});

test('excluir estratégia: a confirmação da tela chega ao motor como veio, e a falta dela também (quem decide é o motor)', () => {
  const sent = (extra) => checkCommand('dashboard', 'profile_delete', extra).message;
  assert.deepEqual(sent({ id: 3, confirm: true, outro: 1 }), { cmd: 'profile_delete', id: 3, confirm: true });
  assert.deepEqual(sent({ id: 3, confirm: false }), { cmd: 'profile_delete', id: 3, confirm: false });
  assert.deepEqual(sent({ id: 3 }), { cmd: 'profile_delete', id: 3 }, 'nunca inventada aqui');
  assert.equal(checkCommand('overlay', 'profile_delete', { id: 3, confirm: true }).ok, false);
});

test('nome do único a confirmar: os campos que o motor lê passam', () => {
  assert.deepEqual(COMMANDS.unique_identify.fields, ['started_at', 'seed', 'id', 'item_id']);
  assert.deepEqual(COMMANDS.unique_unidentify.fields, ['id']);
});

// ---------- Main process channels ----------

test('TODO canal que o preload usa tem regra, e nenhuma regra sobra', () => {
  const used = [...read('overlay/electron/preload.cjs').matchAll(/ipcRenderer\.(?:send|invoke)\('([\w-]+)'/g)].map(([, name]) => name);
  assert.deepEqual([...new Set(used)].sort(), Object.keys(CHANNELS).sort());
});

test('nenhum canal é registrado por fora da guarda', () => {
  for (const path of files(join(ROOT, 'overlay/electron'), ['.cjs'])) {
    if (path.endsWith('ipc-guard.cjs')) continue;
    const text = readFileSync(path, 'utf8');
    const direct = [...text.matchAll(/ipcMain\.(?:on|once|handle|handleOnce)\(/g)].length;
    // client-log-setup receives its own guard in place of ipcMain.
    assert.equal(direct, path.endsWith('client-log-setup.cjs') ? 3 : 0, path);
  }
  assert.match(read('overlay/electron/main.cjs'), /createClientLogSetup\(\{\s*ipcMain: ipc,/);
});

const PAGE = join(ROOT, 'overlay/dist/index.html');
const PAGE_URL = pathToFileURL(PAGE).href;
const contents = () => ({ received: [], send: (...args) => {}, isDestroyed: () => false });
const windowOf = (webContents, destroyed = false) => ({ webContents, isDestroyed: () => destroyed });

function guard({ overlayGone = false } = {}) {
  const handlers = {};
  const refused = [];
  const overlay = contents();
  const dashboard = contents();
  const ipc = createIpcGuard({
    ipcMain: { on: (name, fn) => (handlers[name] = fn), handle: (name, fn) => (handlers[name] = fn) },
    getOverlay: () => windowOf(overlay, overlayGone),
    getDashboard: () => windowOf(dashboard),
    page: PAGE,
    refused: (text) => refused.push(text),
  });
  const event = (sender, frame = {}) => ({ sender, senderFrame: { url: PAGE_URL, parent: null, ...frame } });
  return { ipc, handlers, refused, overlay, dashboard, event };
}

test('cada canal só atende a janela da regra dele; o resto é descartado e registrado', () => {
  const g = guard();
  const calls = [];
  for (const name of Object.keys(CHANNELS)) g.ipc.on(name, () => calls.push(name));
  for (const [name, allowed] of Object.entries(CHANNELS)) {
    for (const [who, sender] of [
      ['overlay', g.overlay],
      ['dashboard', g.dashboard],
      ['outra', contents()],
    ]) {
      calls.length = 0;
      g.refused.length = 0;
      g.handlers[name](g.event(sender));
      assert.deepEqual(calls, allowed.includes(who) ? [name] : [], `${name} de ${who}`);
      assert.equal(g.refused.length, allowed.includes(who) ? 0 : 1, `${name} de ${who}`);
    }
  }
});

test('canal sem regra não é registrado: negar por padrão', () => {
  const g = guard();
  for (const name of ['novo-canal', 'constructor']) {
    assert.throws(() => g.ipc.on(name, () => {}), /sem regra/);
    assert.throws(() => g.ipc.handle(name, () => {}), /sem regra/);
  }
});

test('iframe, outra página na mesma janela, frame que já saiu e janela destruída não passam', async () => {
  const g = guard();
  g.ipc.handle('save-csv', () => 'feito');
  const from = (frame) => g.handlers['save-csv'](g.event(g.dashboard, frame));
  assert.equal(from({}), 'feito');
  assert.equal(from({ url: `${PAGE_URL}#dashboard` }), 'feito');
  assert.equal(from({ parent: {} }), null, 'iframe');
  for (const url of ['about:blank', 'https://example.com/index.html', 'data:text/html,x', `${PAGE_URL}.bak`, '', undefined, 'file:///C:/outro/index.html']) {
    assert.equal(from({ url }), null, String(url));
  }
  assert.equal(g.handlers['save-csv']({ sender: g.dashboard, senderFrame: null }), null);
  assert.equal(g.handlers['save-csv']({ sender: g.dashboard }), null);
  const asked = (sender, frame) => g.ipc.fromDashboard(g.event(sender, frame));
  assert.deepEqual([asked(g.dashboard), asked(g.overlay), asked(g.dashboard, { url: 'about:blank' }), asked(g.dashboard, { parent: {} })], [true, false, false, false]);
  const gone = guard({ overlayGone: true });
  assert.equal(gone.ipc.from(gone.event(gone.overlay)), null);
});

test('a página é reconhecida em qualquer pasta: espaço, acento, %, #, colchete, nome curto e rede; nada parecido passa', () => {
  // What `loadFile` would do with each one: with a `%` in the folder, the URL does not round-trip to the path, and EVERY page request
  // would be rejected. Windows open using the same URL the guard compares.
  const folders = ['Jogos do João', 'Jogos 100%', 'a#b', '50%25 x', 'c?d'.replace('?', ''), 'João [1] {2} ^ `', 'a;b,c&d=e+f@g!', 'JOOSIL~1', '日本 😀', 'Joa\u0303o'];
  for (const name of folders) {
    const page = join(ROOT, name, 'app.asar', 'dist', 'index.html');
    const url = pageUrl(page);
    for (const good of [url, `${url}#dashboard`, `${url}?x#dashboard`]) assert.equal(isPage(good, page), true, good);
    for (const bad of [`${url}.bak`, url.replace('index.html', 'outro.html'), url.replace('dist', 'dist2'), `${url}/x`, url.replace('file:', 'http:')]) {
      assert.equal(isPage(bad, page), false, bad);
    }
    assert.equal(isPage(url, join(ROOT, 'outra pasta', 'dist', 'index.html')), false);
  }
  assert.equal(new Set(folders.map((name) => pageUrl(join(ROOT, name, 'index.html')))).size, folders.length, 'uma pasta não passa por outra');
  if (process.platform !== 'win32') return;
  const share = '\\\\servidor\\pasta 100%\\dist\\index.html';
  assert.equal(isPage(`${pageUrl(share)}#dashboard`, share), true);
  assert.equal(isPage('file://servidor/outra/dist/index.html', share), false);
  assert.equal(isPage(pageUrl('C:\\JOGOS\\dist\\INDEX.html'), 'c:\\jogos\\dist\\index.html'), true);
});

test('as janelas abrem pelo endereço, nunca pelo loadFile (que não escapa o % da pasta)', () => {
  for (const path of files(join(ROOT, 'overlay/electron'), ['.cjs'])) assert.doesNotMatch(readFileSync(path, 'utf8').replace(/\/\/.*$/gm, ''), /loadFile\(/, path);
});

test('o registro do que foi recusado não repete o mesmo texto por um minuto', () => {
  const lines = [];
  let clock = 0;
  const refuse = createRefusalLog(
    (line) => lines.push(line),
    () => clock,
  );
  for (let i = 0; i < 1000; i += 1) refuse('a');
  refuse('b');
  assert.deepEqual(lines, ['a', 'b']);
  clock = 60_000;
  refuse('a');
  assert.deepEqual(lines, ['a', 'b', 'a']);
});

test('o registro do que foi recusado não cresce sem fim', () => {
  let lines = 0;
  const refuse = createRefusalLog(
    () => (lines += 1),
    () => 0,
  );
  for (let i = 0; i < 1000; i += 1) refuse(`motivo ${i}`);
  assert.equal(lines, 1000);
  refuse('motivo 999');
  assert.equal(lines, 1000, 'o mais novo ainda é lembrado');
  refuse('motivo 0');
  assert.equal(lines, 1001, 'o mais velho já foi esquecido');
});
